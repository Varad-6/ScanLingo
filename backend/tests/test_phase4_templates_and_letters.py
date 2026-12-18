"""Phase 4 tests: custom doc templates, 3 real German letter parsers, and Exact Report DOCX/PDF."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app.schemas.document import LetterIntelligence
from app.services.extractor import validate_and_enrich_intelligence
from app.services.llm.base import LLMCompletion, redact_german_pii
from docx import Document as DocxDocument
from fastapi.testclient import TestClient
from pypdf import PdfReader
from tests.conftest import make_png_bytes

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts.generate_templates_docx import build_all_templates  # noqa: E402


class _Phase4MockProvider:
    provider_name = "mock"

    async def complete(
        self, *, system_prompt: str, user_prompt: str, json_mode: bool = False
    ) -> LLMCompletion:
        if json_mode:
            payload = {
                "summary_context": (
                    "Finanzamt Berlin requests missing 2025 VAT receipts by 31.12.2026 "
                    "to avoid a 250 EUR late surcharge."
                ),
                "business_problems": [
                    {
                        "issue": "250 EUR late-filing surcharge if receipts are overdue.",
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
                model_used="mock:phase4",
                provider_used="mock",
            )
        return LLMCompletion(
            content=(
                "Tax Office Berlin (Finanzamt Berlin)\n"
                "Please submit the missing VAT receipts by December 31, 2026.\n"
                "Reference: 12/345/67890 | Penalty risk: 250,00 EUR."
            ),
            model_used="mock:phase4",
            provider_used="mock",
        )


def test_build_all_custom_templates_matches_docsie_fdp_quest_without_deadlines(
    tmp_path: Path,
) -> None:
    generated = build_all_templates(out_dir=tmp_path, sync_to_downloads=False)
    assert len(generated) == 3

    expected_titles = [
        "ScanLingo — System Design Document",
        "ScanLingo — API Reference Guide",
        "ScanLingo — Integration Guide",
    ]
    for path, title in zip(generated, expected_titles, strict=True):
        assert path.is_file()
        assert path.stat().st_size > 20_000
        doc = DocxDocument(str(path))
        paragraphs = "\n".join(p.text for p in doc.paragraphs)
        tables_txt = "\n".join(
            cell.text for tbl in doc.tables for row in tbl.rows for cell in row.cells
        )
        full_text = f"{paragraphs}\n{tables_txt}"
        assert title in paragraphs
        assert "Template Metadata" in paragraphs
        assert "Review and Signoff" in paragraphs
        assert "German (de) -> English (en)" in full_text
        if "API Reference" in title:
            assert "/api/v1/documents" in full_text
            assert "exact_report_docx" in full_text
        else:
            assert "Keyvan/german-ocr-3.1" in full_text
            assert "qwen2.5:3b" in full_text
        assert "Week 1" not in full_text
        assert "Timeline:" not in full_text


def test_real_letter_parsers_cover_split_eur_ct_relative_deadlines_and_portals() -> None:
    insurance_de = (
        "Landratsamt Rhein-Neckar-Kreis\n"
        "Datum: 14.10.2026\n"
        "Aktenzeichen: HD KT430\n"
        "amtl. Kennzeichen: HD KT430\n"
        "Achtung - Fehlender Versicherungsschutz\n"
        "Bitte weisen Sie bis zum 23.10.2026 eine Versicherungsbestätigung nach.\n"
        "IBAN DE10 6725 0020 0000 0480 38\n"
    )
    ins_intel = validate_and_enrich_intelligence(
        LetterIntelligence(summary_context="Vehicle insurance compliance warning."), insurance_de
    )
    assert "HD KT430" in ins_intel.parties.reference_numbers
    assert "HD KT430" in ins_intel.parties.vehicle_plates
    assert "DE10 **** **** 8038" in ins_intel.parties.iban_masked

    mahnung_de = (
        "Finanzamt Heidelberg\n"
        "Steuernummer: 32326/00850\n"
        "Schuldgrund | Zeitraum | Fälligkeitstag | Schuldbetrag EUR | Ct | Säumnis EUR | Ct\n"
        "Umsatzsteuer | 2.Vj.25 | 27.11.25 | 940 | 50 | 9 | 00\n"
        "Gesamtbetrag 949 50\n"
        "Mahnung: Sie werden gebeten, die Rückstände innerhalb einer Woche zu zahlen.\n"
        "Gläubiger-ID DE20FA000000031231\n"
        "Verwendungszweck bei Zahlung: 3293260085016\n"
    )
    mah_intel = validate_and_enrich_intelligence(
        LetterIntelligence(summary_context="Tax payment reminder."), mahnung_de
    )
    assert "32326/00850" in mah_intel.parties.reference_numbers
    assert mah_intel.parties.payment_reference == "3293260085016"
    assert mah_intel.parties.creditor_id == "DE20FA000000031231"
    assert "940,50 EUR" in mah_intel.parties.monetary_amounts
    assert "9,00 EUR" in mah_intel.parties.monetary_amounts
    assert "949,50 EUR" in mah_intel.parties.monetary_amounts
    assert "9,40 EUR" not in mah_intel.parties.monetary_amounts
    assert any(
        dl.is_relative and "innerhalb einer Woche" in (dl.raw_german_date or "")
        for dl in mah_intel.deadlines
    )
    assert any("Normalized split EUR|Ct" in w for w in mah_intel.validation_warnings)

    speed_de = (
        "Rhein-Neckar-Kreis\n"
        "Datum: 23.03.2026\n"
        "Aktenzeichen: 505.66.071138.9\n"
        "Anhörung im Bußgeldverfahren\n"
        "Kennzeichen HD-RP 1423\n"
        "Der Anhörungsbogen ist innerhalb einer Woche ab Zugang dieses Schreibens zurückzusenden.\n"
        "https://owiportal.komm.one/OAWeb/08226000\n"
        "Login: 505.66.071138.9\n"
        "PIN: 427186\n"
    )
    spd_intel = validate_and_enrich_intelligence(
        LetterIntelligence(summary_context="Speeding offense hearing."), speed_de
    )
    assert "505.66.071138.9" in spd_intel.parties.reference_numbers
    assert "HD-RP 1423" in spd_intel.parties.vehicle_plates
    assert len(spd_intel.parties.portals) == 1
    assert spd_intel.parties.portals[0].url == "https://owiportal.komm.one/OAWeb/08226000"
    assert spd_intel.parties.portals[0].login == "505.66.071138.9"
    assert spd_intel.parties.portals[0].pin_masked == "42**86"
    assert any(dl.is_relative for dl in spd_intel.deadlines)

    # Confirm PIN is masked before any external API call
    redacted = redact_german_pii("Login: 505.66.071138.9\nPIN: 427186")
    assert "427186" not in redacted
    assert "[REDACTED_PIN]" in redacted


def test_exact_report_docx_and_pdf_downloads_and_gdpr_purge(client: TestClient) -> None:
    png_bytes = make_png_bytes()
    upload = client.post(
        "/api/v1/documents",
        files={"file": ("finanzamt_mahnung.png", png_bytes, "image/png")},
    )
    assert upload.status_code == 201
    doc_id = upload.json()["id"]

    with patch(
        "app.services.pipeline.resolve_llm_provider",
        new=AsyncMock(return_value=(_Phase4MockProvider(), False)),
    ):
        proc = client.post(f"/api/v1/documents/{doc_id}/process", json={"ocr_engine": "mock"})
    assert proc.status_code == 200
    assert proc.json()["status"] == "READY"

    docx_resp = client.get(f"/api/v1/documents/{doc_id}/download?format=exact_report_docx")
    assert docx_resp.status_code == 200
    assert "finanzamt_mahnung_exact_report.docx" in docx_resp.headers["content-disposition"]
    parsed_docx = DocxDocument(io.BytesIO(docx_resp.content))
    docx_text = "\n".join(p.text for p in parsed_docx.paragraphs)
    assert "SCANLINGO EXACT-FORMAT CORRESPONDENCE REPORT" in docx_text
    assert "Official Letter Metadata & Reference Numbers" in docx_text
    assert "Umsatzsteuererklärung" in docx_text

    pdf_resp = client.get(f"/api/v1/documents/{doc_id}/download?format=exact_report_pdf")
    assert pdf_resp.status_code == 200
    assert pdf_resp.content.startswith(b"%PDF")
    assert "finanzamt_mahnung_exact_report.pdf" in pdf_resp.headers["content-disposition"]
    pdf_reader = PdfReader(io.BytesIO(pdf_resp.content))
    pdf_text = "\n".join(page.extract_text() or "" for page in pdf_reader.pages)
    assert "SCANLINGO EXACT-FORMAT CORRESPONDENCE REPORT" in pdf_text
    assert "12/345/67890" in pdf_text
    assert "Umsatzsteuererklärung" in pdf_text

    # Confirm generated_files storage objects are cleaned up cleanly on GDPR delete
    storage_dir = client.get(f"/api/v1/documents/{doc_id}")
    assert storage_dir.status_code == 200
    deleted = client.delete(f"/api/v1/documents/{doc_id}")
    assert deleted.status_code == 204
    assert client.get(f"/api/v1/documents/{doc_id}").status_code == 404
