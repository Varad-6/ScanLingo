"""Phase 2 tests: preprocessing cap, dual LLM routing, PII redaction, and English downloads."""

from __future__ import annotations

import io
import json
from unittest.mock import AsyncMock, patch

import pytest
from app.config import Settings
from app.services.llm.base import LLMCompletion, redact_german_pii
from app.services.llm.factory import LLMUnavailableError, resolve_llm_provider
from app.services.preprocessor import preprocess_image_bytes
from docx import Document as DocxDocument
from fastapi.testclient import TestClient
from tests.conftest import make_png_bytes


class _FakeLLMProvider:
    provider_name = "mock"

    async def complete(
        self, *, system_prompt: str, user_prompt: str, json_mode: bool = False
    ) -> LLMCompletion:
        if json_mode:
            payload = {
                "summary_context": "Reminder from Finanzamt Berlin regarding 2025 VAT return.",
                "business_problems": [
                    {
                        "issue": "Potential 250 EUR late-filing surcharge if receipts are missing.",
                        "severity": "high",
                        "source_quote_de": "Verspätungszuschlag von 250,00 EUR",
                    }
                ],
                "action_points": [
                    {
                        "action": "Submit missing VAT receipts before 31.12.2026.",
                        "owner_hint": "accounting",
                        "priority": "high",
                        "source_quote_de": (
                            "Bitte reichen Sie die fehlenden Belege bis zum 31.12.2026 ein."
                        ),
                    }
                ],
                "deadlines": [
                    {
                        "description": "Submit missing receipts",
                        "iso_date": "2026-12-31",
                        "raw_german_date": "31.12.2026",
                        "is_urgent": True,
                    }
                ],
                "keywords": [
                    {"term_de": "Umsatzsteuererklärung", "term_en": "VAT return", "category": "tax"}
                ],
                "parties": {
                    "sender": "Finanzamt Berlin",
                    "recipient": None,
                    "letter_date_iso": "2026-12-15",
                    "reference_numbers": ["12/345/67890"],
                    "monetary_amounts": ["250,00 EUR"],
                    "iban_masked": [],
                },
            }
            return LLMCompletion(
                content=json.dumps(payload, ensure_ascii=False),
                model_used="mock:test",
                provider_used="mock",
            )
        import re

        toks = list(dict.fromkeys(re.findall(r"⟦E\d+⟧", user_prompt)))
        tok_str = " ".join(toks)
        return LLMCompletion(
            content=(
                f"Tax Office Berlin (Finanzamt Berlin) {tok_str}\n"
                "Please submit the missing VAT receipts by December 31, 2026. "
                "Otherwise a late surcharge applies."
            ),
            model_used="mock:test",
            provider_used="mock",
        )


def test_preprocess_enforces_max_edge_cap() -> None:
    oversized_png = make_png_bytes(width=3200, height=2400)
    prep = preprocess_image_bytes(oversized_png, max_edge_px=2048)
    assert max(prep.width, prep.height) <= 2048


def test_pii_redaction_masks_iban_email_and_tax_id() -> None:
    sample = "IBAN DE89 3704 0044 0532 0130 00, Mail: info@firma.de, ID: 12 345 678 901"
    redacted = redact_german_pii(sample)
    assert "3704" not in redacted
    assert "info@firma.de" not in redacted
    assert "12 345 678 901" not in redacted
    assert "[REDACTED_IBAN]" in redacted
    assert "[REDACTED_EMAIL]" in redacted


@pytest.mark.asyncio
async def test_llm_factory_raises_when_unavailable() -> None:
    settings = Settings(llm_provider="api", llm_api_key=None)
    with pytest.raises(LLMUnavailableError):
        await resolve_llm_provider(settings)


def test_process_and_download_english_formats(client: TestClient) -> None:
    upload = client.post(
        "/api/v1/documents",
        files={"file": ("finanzamt_brief.png", make_png_bytes(), "image/png")},
    )
    assert upload.status_code == 201
    doc_id = upload.json()["id"]

    with patch(
        "app.services.pipeline.resolve_llm_provider",
        new=AsyncMock(return_value=(_FakeLLMProvider(), False)),
    ):
        proc = client.post(f"/api/v1/documents/{doc_id}/process")

    assert proc.status_code == 200
    body = proc.json()
    assert body["status"] == "READY"
    assert "Umsatzsteuererklärung" in body["extraction"]["raw_german_text"]
    assert "December 31, 2026" in body["extraction"]["simple_english_text"]

    txt_dl = client.get(f"/api/v1/documents/{doc_id}/download?format=english_txt")
    assert txt_dl.status_code == 200
    assert "attachment;" in txt_dl.headers["content-disposition"]
    assert "December 31, 2026" in txt_dl.content.decode("utf-8")

    md_dl = client.get(f"/api/v1/documents/{doc_id}/download?format=english_md")
    assert md_dl.status_code == 200
    assert "# finanzamt_brief.png" in md_dl.content.decode("utf-8")

    docx_dl = client.get(f"/api/v1/documents/{doc_id}/download?format=english_docx")
    assert docx_dl.status_code == 200
    parsed_docx = DocxDocument(io.BytesIO(docx_dl.content))
    full_docx_text = "\n".join(p.text for p in parsed_docx.paragraphs)
    assert "December 31, 2026" in full_docx_text


@pytest.mark.asyncio
async def test_vlm_and_ollama_enforce_token_caps_and_clear_timeout_errors() -> None:
    import httpx
    from app.services.llm.ollama_provider import OllamaProvider
    from app.services.ocr.german_ocr_vlm import GermanOCRVLMEngine

    captured_payloads: list[dict[str, object]] = []

    class _MockClient:
        async def __aenter__(self) -> _MockClient:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def post(self, _url: str, json: dict[str, object]) -> object:
            captured_payloads.append(json)
            raise httpx.ReadTimeout("timed out")

    with patch("httpx.AsyncClient", return_value=_MockClient()):
        vlm = GermanOCRVLMEngine(base_url="http://127.0.0.1:11434", model="Keyvan/german-ocr-3.1")
        with pytest.raises(RuntimeError, match="VLM OCR timed out"):
            await vlm.extract_text(make_png_bytes(), "image/png")

        ollama = OllamaProvider(base_url="http://127.0.0.1:11434", model="qwen2.5:3b")
        with pytest.raises(RuntimeError, match=r"Ollama LLM .*timed out"):
            await ollama.complete(system_prompt="sys", user_prompt="usr")

    vlm_opts = captured_payloads[0]["options"]
    assert isinstance(vlm_opts, dict)
    assert vlm_opts["num_predict"] == 700
    assert vlm_opts["repeat_penalty"] == 1.1
    llm_opts = captured_payloads[1]["options"]
    assert isinstance(llm_opts, dict)
    assert llm_opts["num_predict"] == 2048


@pytest.mark.asyncio
async def test_row_sorter_german_cleaner_and_literal_translator_glossary() -> None:
    from app.services.glossary import format_relevant_glossary_prompt, load_versioned_prompt
    from app.services.ocr.text_cleaner import clean_german_ocr, sort_ocr_boxes_by_rows
    from app.services.translator import translate_german_to_simple_english

    prompt_loaded = load_versioned_prompt("translate_literal_v1.md")
    assert "Do not summarize" in prompt_loaded.body
    glossary_snip = format_relevant_glossary_prompt("Anhörungsbogen nach § 55 OWiG")
    assert "Anhörungsbogen" in glossary_snip
    assert "OWiG" in glossary_snip

    # Out-of-order boxes on same horizontal band (table columns separated by wide gap)
    raw_boxes = [
        ([[600, 100], [660, 100], [660, 120], [600, 120]], "940", 0.95),
        ([[740, 102], [780, 102], [780, 122], [740, 122]], "50", 0.94),
        ([[40, 101], [220, 101], [220, 121], [40, 121]], "Umsatzsteuer", 0.98),
        ([[40, 150], [320, 150], [320, 170], [40, 170]], "Kraftfahrzeug-", 0.96),
        ([[40, 180], [260, 180], [260, 200], [40, 200]], "versicherung HD-RP 1423", 0.96),
    ]
    sorted_txt = sort_ocr_boxes_by_rows(raw_boxes)
    first_row = sorted_txt.splitlines()[0]
    assert first_row == "Umsatzsteuer | 940 | 50"

    cleaned = clean_german_ocr(f"{sorted_txt}\nMaaBstr. 32\nAuBerbetriebsetzung\nGmbH")
    assert "Kraftfahrzeugversicherung HD-RP 1423" in cleaned
    assert "Maaßstr. 32" in cleaned
    assert "Außerbetriebsetzung" in cleaned
    assert "GmbH" in cleaned

    captured_user_prompts: list[str] = []

    class _CaptureTranslator:
        provider_name = "mock"

        async def complete(
            self, *, system_prompt: str, user_prompt: str, json_mode: bool = False
        ) -> LLMCompletion:
            captured_user_prompts.append(user_prompt)
            return LLMCompletion(
                content="Hearing form notice in plain English.",
                model_used="mock",
                provider_used="mock",
            )

    res = await translate_german_to_simple_english(
        german_text="Dies ist Ihr Anhörungsbogen im Bußgeldverfahren.",
        provider=_CaptureTranslator(),
        redact_pii=False,
        use_cache=False,
    )
    assert res.simple_english_text == "Hearing form notice in plain English."
    assert "Anhörungsbogen" in captured_user_prompts[0]
    assert "Glossary" in captured_user_prompts[0]
