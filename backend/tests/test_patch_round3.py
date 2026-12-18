"""Patch Round 3 tests: geometry KV, phones, hours, IoU merge, evidence, offline retry."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest
from app.main import create_app
from app.services.classifier import classify_document
from app.services.extractors import run_deterministic_extractors
from app.services.extractors.common import FieldValue
from app.services.glossary import GlossaryEntry, filter_and_dedupe_keywords
from app.services.ocr.base import OcrLine
from app.services.ocr.layout import reconstruct_layout
from app.services.ocr.paddle_ocr import merge_ocr_lines_by_iou
from app.services.ocr.text_cleaner import repair_german_ocr_lines_with_log
from app.services.translator import translate_german_to_simple_english
from app.services.urgency import compute_urgency
from app.services.validator import (
    run_stage10_validation,
    verify_extraction_evidence_invariant,
)
from fastapi.testclient import TestClient

REGRESSION_DIR = Path(__file__).resolve().parent / "regression"


def test_geometric_info_block_fuzzy_kv_and_unresolved_routing() -> None:
    """Right-hand DIN 5008 block with fuzzy slash labels & extra value routes cleanly."""
    raw_boxes = [
        OcrLine(
            line_id="B01",
            text="Musterbehörde Stadtverwaltung",
            polygon=[[40, 40], [320, 40], [320, 62], [40, 62]],
            confidence=0.95,
        ),
        OcrLine(
            line_id="B02",
            text="Aktenzeichen",
            polygon=[[520, 90], [640, 90], [640, 110], [520, 110]],
            confidence=0.95,
        ),
        OcrLine(
            line_id="B03",
            text="AZ-9910-X",
            polygon=[[710, 92], [840, 92], [840, 112], [710, 112]],
            confidence=0.95,
        ),
        OcrLine(
            line_id="B04",
            text="Bearbeiter/lin",
            polygon=[[520, 125], [640, 125], [640, 145], [520, 145]],
            confidence=0.91,
        ),
        OcrLine(
            line_id="B05",
            text="Frau Weber",
            polygon=[[710, 125], [840, 125], [840, 145], [710, 145]],
            confidence=0.95,
        ),
        OcrLine(
            line_id="B06",
            text="Telefon",
            polygon=[[520, 155], [640, 155], [640, 175], [520, 175]],
            confidence=0.95,
        ),
        OcrLine(
            line_id="B07",
            text="030 9012-4411",
            polygon=[[710, 155], [850, 155], [850, 175], [710, 175]],
            confidence=0.95,
        ),
        OcrLine(
            line_id="B08",
            text="Fax",
            polygon=[[520, 185], [640, 185], [640, 205], [520, 205]],
            confidence=0.95,
        ),
        OcrLine(
            line_id="B09",
            text="030 9012-4499",
            polygon=[[710, 185], [850, 185], [850, 205], [710, 205]],
            confidence=0.95,
        ),
        OcrLine(
            line_id="B10",
            text="E-Mail",
            polygon=[[520, 215], [640, 215], [640, 235], [520, 235]],
            confidence=0.95,
        ),
        OcrLine(
            line_id="B11",
            text="buergeramt@example.de",
            polygon=[[710, 215], [910, 215], [910, 235], [710, 235]],
            confidence=0.95,
        ),
        OcrLine(
            line_id="B12",
            text="Öffnungszeiten",
            polygon=[[520, 245], [650, 245], [650, 265], [520, 265]],
            confidence=0.92,
        ),
        OcrLine(
            line_id="B13",
            text="Mo, DI, MI, Do, Fr 08:00 - 12:00",
            polygon=[[710, 245], [960, 245], [960, 265], [710, 265]],
            confidence=0.93,
        ),
        OcrLine(
            line_id="B14",
            text="Datum",
            polygon=[[520, 275], [640, 275], [640, 295], [520, 295]],
            confidence=0.96,
        ),
        OcrLine(
            line_id="B15",
            text="12.11.2026",
            polygon=[[710, 275], [830, 275], [830, 295], [710, 295]],
            confidence=0.96,
        ),
        OcrLine(
            line_id="B16",
            text="KASS-778899",
            polygon=[[710, 310], [860, 310], [860, 330], [710, 330]],
            confidence=0.94,
        ),
    ]
    layout = reconstruct_layout(raw_lines=raw_boxes)
    assert layout.key_values.get("Aktenzeichen") == "AZ-9910-X"
    assert layout.key_values.get("Bearbeiter/in") == "Frau Weber"
    assert layout.key_values.get("Telefon") == "030 9012-4411"
    assert layout.key_values.get("Fax") == "030 9012-4499"
    assert layout.key_values.get("E-Mail") == "buergeramt@example.de"
    assert layout.key_values.get("Datum") == "12.11.2026"
    assert any(u["value"] == "KASS-778899" for u in layout.unresolved_kv_values)

    ext = run_deterministic_extractors(layout.lines, key_values=layout.key_values)
    assert ext.parties.contact_person and ext.parties.contact_person.value == "Frau Weber"
    assert ext.parties.opening_hours_incomplete is False


def test_phone_roles_contact_validation_and_incomplete_hours() -> None:
    """Phone roles rank body cues first, reject unknown from contacts, validate names, flag gaps."""
    lines = [
        OcrLine(line_id="L001", text="Stadtbauamt Musterstadt", confidence=0.95),
        OcrLine(line_id="L002", text="Bearbeiter/in: /lin", confidence=0.80),
        OcrLine(line_id="L003", text="Auskunft erteilt: Herr Klein", confidence=0.95),
        OcrLine(line_id="L004", text="Telefon: 089 1111-220", confidence=0.95),
        OcrLine(line_id="L005", text="Telefon: 089 1111-229", confidence=0.95),
        OcrLine(line_id="L006", text="089 9999-000", confidence=0.95),
        OcrLine(
            line_id="L007", text="Öffnungszeiten: Mo, DI, Do, Fr 08:00 - 12:00 Uhr", confidence=0.95
        ),
        OcrLine(
            line_id="L008",
            text="Bitte erreichen Sie uns unter 089 1111-220 bis zum 20.11.2026 nachweisen.",
            confidence=0.95,
        ),
    ]
    ext = run_deterministic_extractors(lines, reference_today=date(2026, 12, 16))
    # Contact person rejected '/lin' and picked valid 'Herr Klein'
    assert ext.parties.contact_person and ext.parties.contact_person.value == "Herr Klein"
    # Opening hours detected missing 'Mi'
    assert ext.parties.opening_hours_incomplete is True
    assert ext.parties.opening_hours_notice and "Mi" in ext.parties.opening_hours_notice
    assert "(possibly incomplete)" in str(ext.parties.opening_hours.value)  # type: ignore[union-attr]
    # Body number gets contact_phone; unknown never enters phones; no duplicate roles
    roles = [lp.role for lp in ext.traffic_and_citations.labeled_phones]
    assert len(roles) == len(set(roles))
    assert "contact_phone" in roles
    assert "+49 89 9999-000" not in ext.traffic_and_citations.phones


def test_iou_merge_dropped_lines_and_glossary_compound_repair() -> None:
    """IoU merge keeps higher confidence, dropped audit protects text, repair splits."""
    v1 = [
        OcrLine(
            line_id="A1",
            text="Mustertext falsch",
            polygon=[[10, 10], [200, 10], [200, 30], [10, 30]],
            confidence=0.61,
        ),
    ]
    v2 = [
        OcrLine(
            line_id="B1",
            text="Mustertext richtig",
            polygon=[[15, 15], [300, 15], [300, 45], [15, 45]],
            confidence=0.94,
        ),
    ]
    merged = merge_ocr_lines_by_iou(v1, v2, scale_b_x=1.5, scale_b_y=1.5)
    assert len(merged) == 1
    assert merged[0].text == "Mustertext richtig"
    assert merged[0].confidence == 0.94

    noise_and_text = [
        OcrLine(line_id="R1", text="---", confidence=0.95),
        OcrLine(line_id="R2", text="xy", confidence=0.20),
        OcrLine(
            line_id="R3", text="Bitte legen Sie neueVersicherungsbestätigung vor.", confidence=0.88
        ),
        OcrLine(line_id="R4", text="Versicherungsbestätigun", confidence=0.82),
    ]
    layout = reconstruct_layout(raw_lines=noise_and_text)
    assert any(r.filter_name == "single_punctuation" for r in layout.dropped_line_records)
    assert any(r.filter_name == "low_conf_short_noise" for r in layout.dropped_line_records)
    # Hard safety invariant: readable >=4 alnum & conf > 0.5 never dropped unless junk filter
    for ln in layout.lines:
        assert sum(1 for c in ln.text if c.isalnum()) >= 4

    repaired, _warns, corrs = repair_german_ocr_lines_with_log(layout.lines)
    joined = "\n".join(ln.text for ln in repaired)
    assert "neue Versicherungsbestätigung" in joined
    assert "Versicherungsbestätigung" in joined
    assert len(corrs) >= 2


def test_evidence_invariant_all_samples_and_failure_case() -> None:
    """Every extracted field in all 3 regression samples has real OCR line evidence."""
    for name in ("finanzamt_mahnung.txt", "rhein_neckar_anhoerung.txt", "image45.txt"):
        txt = (REGRESSION_DIR / name).read_text(encoding="utf-8")
        layout = reconstruct_layout(raw_text=txt)
        repaired, _, _ = repair_german_ocr_lines_with_log(layout.lines)
        ext = run_deterministic_extractors(
            repaired, margin_metadata=layout.margin_metadata, key_values=layout.key_values
        )
        ok, viols = verify_extraction_evidence_invariant(ext, repaired)
        assert ok, f"{name} evidence violations: {viols}"

    # Synthetic ungrounded field must fail invariant
    sample_lines = [OcrLine(line_id="L001", text="Musterbehörde Mitteilung", confidence=0.95)]
    ext_bad = run_deterministic_extractors(sample_lines)
    ext_bad.parties.contact_person = FieldValue(value="Herr Phantom", line_id="L001")
    ok_bad, viols_bad = verify_extraction_evidence_invariant(ext_bad, sample_lines)
    assert ok_bad is False and viols_bad


def test_urgency_matched_phrase_only_keyword_stoplist_and_grouped_notices() -> None:
    """Urgency avoids example lists; keyword stoplist & containment apply; notices group cleanly."""
    lines = [
        OcrLine(line_id="L001", text="Sehr geehrte Damen und Herren", confidence=0.60),
        OcrLine(
            line_id="L002",
            text="Bitte erledigen Sie dies sofort wegen Vollstreckung.",
            confidence=0.55,
        ),
        OcrLine(line_id="L003", text="Mit freundlichen Grüßen", confidence=0.95),
    ]
    ext = run_deterministic_extractors(lines)
    cls_res = classify_document("\n".join(ln.text for ln in lines), ext)
    urg = compute_urgency(
        clean_german="\n".join(ln.text for ln in lines), extracted=ext, classification=cls_res
    )
    assert not any("e.g." in r for r in urg.reasons)
    assert any("'sofort'" in r for r in urg.reasons)

    dedup = filter_and_dedupe_keywords(
        [
            GlossaryEntry(term_de="Sehr geehrte", term_en="Dear", category="general"),
            GlossaryEntry(
                term_de="Mit freundlichen Grüßen", term_en="Kind regards", category="general"
            ),
            GlossaryEntry(
                term_de="Anhörung im Bußgeldverfahren",
                term_en="hearing in fine proceedings",
                category="legal",
            ),
            GlossaryEntry(term_de="Anhörung", term_en="hearing", category="legal"),
        ]
    )
    terms = [d.term_de for d in dedup]
    assert "Sehr geehrte" not in terms and "Mit freundlichen Grüßen" not in terms
    assert "Anhörung" in terms and "Anhörung im Bußgeldverfahren" not in terms

    # Grouped low-confidence notices collapse non-displayed lines
    val = run_stage10_validation(
        german_text="\n".join(ln.text for ln in lines),
        extracted=ext,
        classification=cls_res,
        translation=type(
            "TR", (), {"simple_english_text": "Please handle immediately.", "notices": []}
        )(),  # type: ignore[arg-type]
        analysis=type("AR", (), {"notices": []})(),  # type: ignore[arg-type]
        cleaner_notices=[
            "Low OCR confidence (0.60) on [L001]: verify names/IDs.",
            "Low OCR confidence (0.55) on [L002]: verify names/IDs.",
        ],
        lines=lines,
    )
    assert val.low_confidence_summary and "2 line(s)" in val.low_confidence_summary
    assert val.low_confidence_line_ids == ["L001", "L002"]


@pytest.mark.asyncio
async def test_offline_opus_mt_with_placeholder_guards_and_retry_endpoint(tmp_path: Path) -> None:
    """Offline opus-mt preserves `⟦E#⟧` placeholders; /ready exposes llm_online; retry works."""
    de_text = "Bitte zahlen Sie 125,00 EUR bis zum 20.11.2026 auf DE89 3704 0044 0532 0130 00."

    def _fake_opus(prompt_txt: str, model_name: str = "Helsinki-NLP/opus-mt-de-en") -> str:
        import re

        toks = " ".join(re.findall(r"⟦E\d+⟧", prompt_txt))
        return f"Please pay {toks}."

    with patch("app.services.translator.try_opus_mt_translate", side_effect=_fake_opus):
        res = await translate_german_to_simple_english(
            german_text=de_text,
            provider=None,
            redact_pii=False,
            use_cache=False,
        )
    assert res.translation_available is True
    assert res.model_used == "offline:opus-mt-de-en"
    assert "125,00 EUR" in res.simple_english_text
    assert "by 20.11.2026" in res.simple_english_text
    assert "⟦" not in res.simple_english_text

    # Test /api/v1/ready llm_online=false + upload + offline process + retry-translation
    from app.config import Settings, get_settings

    app = create_app()
    local_only_s = Settings(
        _env_file=None,
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'p3_offline.db').as_posix()}",
        storage_local_dir=tmp_path / "storage",
        llm_provider="ollama",
        llm_mode="local_only",
        cloud_enabled=False,
        llm_api_key=None,
    )
    app.dependency_overrides[get_settings] = lambda: local_only_s
    client = TestClient(app)
    with patch("app.services.llm.ollama_provider.OllamaProvider.is_reachable", return_value=False):
        r_ready = client.get("/api/v1/ready")
        assert r_ready.status_code == 200
        assert r_ready.json()["runtime"]["llm_online"] is False

        # Valid tiny PNG for upload + mock OCR
        import io

        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (120, 60), color=(255, 255, 255)).save(buf, format="PNG")
        up_png = client.post(
            "/api/v1/documents",
            files={"file": ("notice.png", buf.getvalue(), "image/png")},
        )
        assert up_png.status_code == 201
        doc_id = up_png.json()["id"]

        with patch("app.services.translator.try_opus_mt_translate", return_value=None):
            proc = client.post(
                f"/api/v1/documents/{doc_id}/process",
                json={"ocr_engine": "mock"},
            )
            assert proc.status_code == 200
            assert proc.json()["extraction"]["intelligence"]["translation_pending"] is True

        with patch("app.services.translator.try_opus_mt_translate", side_effect=_fake_opus):
            retried = client.post(f"/api/v1/documents/{doc_id}/retry-translation")
            assert retried.status_code == 200
            body = retried.json()
            assert body["extraction"]["intelligence"]["translation_pending"] is False
            assert "Please pay" in body["extraction"]["simple_english_text"]


@pytest.mark.asyncio
async def test_chunk_cap_subsplit_recovery_and_retry_l2_upgrade() -> None:
    """Bounded chunking splits dense paragraphs; sub-split & L2 retry upgrade work cleanly."""
    import io
    import json
    import re

    from app.services.llm.base import LLMCompletion
    from app.services.translator import (
        _count_entity_hits,
        _passes_chunk_checks,
        chunk_german_paragraphs,
    )
    from PIL import Image

    # Address/header translations that retain German proper nouns must pass language check
    addr_ok, _ = _passes_chunk_checks(
        "Herrn Max Mustermann Musterweg 5\nSteuernummer ⟦E1⟧\nSchuldgrund Zeitraum Fälligkeitstag",
        "Mr. Max Mustermann Musterweg 5\nTax number ⟦E1⟧\nTax Liability Period Due Date",
        ["⟦E1⟧"],
    )
    assert addr_ok is True
    # Pure un-translated German prose must still be rejected as raw German echo
    raw_ok, raw_reason = _passes_chunk_checks(
        "Sehr geehrte Damen und Herren, die nebenstehenden Beträge sind noch nicht eingegangen.",
        "Sehr geehrte Damen und Herren, die nebenstehenden Beträge sind noch nicht eingegangen.",
        [],
    )
    assert raw_ok is False and raw_reason is not None

    dense_para = " ".join(
        [
            f"Satz {i} betrifft Betrag {100 + i},50 EUR bis zum 1{i % 9}.11.2026."
            for i in range(1, 18)
        ]
    )
    chunks = chunk_german_paragraphs(dense_para)
    assert len(chunks) >= 3
    for ch in chunks:
        assert len(ch.split()) <= 115
        assert _count_entity_hits(ch) <= 8

    # Mock LLM that drops a placeholder on the combined chunk but succeeds per sentence sub-unit
    class _SubsplitMockProvider:
        provider_name = "ollama"

        async def generate(
            self,
            messages: list[dict[str, str]],
            schema: dict[str, object] | None = None,
            **opts: object,
        ) -> LLMCompletion:
            if schema is not None:
                return LLMCompletion(
                    content=json.dumps(
                        {
                            "plain_summary": "Official tax reminder from {{sender}}.",
                            "action_points": [
                                {
                                    "text": "Submit documents promptly.",
                                    "priority": "high",
                                    "line_ids": ["L001"],
                                }
                            ],
                            "risks": [],
                            "term_explanations": [],
                        }
                    ),
                    model_used="ollama:qwen2.5:7b-instruct",
                    provider_used="ollama",
                )
            u = messages[-1]["content"]
            inner = u.split("<german_text>\n", 1)[-1].rsplit("\n</german_text>", 1)[0]
            toks = re.findall(r"⟦E\d+⟧", inner)
            if len(toks) >= 2:
                return LLMCompletion(
                    content="Bad output missing second token.",
                    model_used="ollama:qwen2.5:7b-instruct",
                    provider_used="ollama",
                )
            return LLMCompletion(
                content=f"Please comply with {' '.join(toks)}.",
                model_used="ollama:qwen2.5:7b-instruct",
                provider_used="ollama",
            )

        async def complete(
            self, *, system_prompt: str, user_prompt: str, json_mode: bool = False
        ) -> LLMCompletion:
            return await self.generate([{"role": "user", "content": user_prompt}])

    res = await translate_german_to_simple_english(
        german_text=("Zahlen Sie 100,00 EUR sofort.\nBitte antworten Sie bis zum 20.11.2026."),
        provider=_SubsplitMockProvider(),
        redact_pii=False,
        use_cache=False,
    )
    assert res.translation_available is True
    assert "100,00 EUR" in res.simple_english_text
    assert "by 20.11.2026" in res.simple_english_text

    # Verify /retry-translation clears stale LLM unavailable notice and upgrades to L2_LLM
    from app.config import Settings, get_settings

    app = create_app()
    local_only_s = Settings(
        _env_file=None,
        llm_provider="ollama",
        llm_mode="local_only",
        cloud_enabled=False,
        llm_api_key=None,
    )
    app.dependency_overrides[get_settings] = lambda: local_only_s
    client = TestClient(app)
    buf = io.BytesIO()
    Image.new("RGB", (120, 60), color=(255, 255, 255)).save(buf, format="PNG")
    up = client.post(
        "/api/v1/documents",
        files={"file": ("retry_l2.png", buf.getvalue(), "image/png")},
    )
    assert up.status_code == 201
    doc_id = up.json()["id"]

    with (
        patch("app.services.llm.ollama_provider.OllamaProvider.is_reachable", return_value=False),
        patch("app.services.translator.try_opus_mt_translate", return_value=None),
    ):
        r_l1 = client.post(f"/api/v1/documents/{doc_id}/process", json={"ocr_engine": "mock"})
        assert r_l1.status_code == 200
        assert any(
            "llm unavailable" in w.lower()
            for w in r_l1.json()["extraction"]["intelligence"]["validation_warnings"]
        )

    async def _ok_provider(*_a: object, **_kw: object) -> tuple[_SubsplitMockProvider, bool]:
        return _SubsplitMockProvider(), False

    with patch("app.services.pipeline.resolve_llm_provider", side_effect=_ok_provider):
        r_l2 = client.post(f"/api/v1/documents/{doc_id}/retry-translation")
        assert r_l2.status_code == 200
        intel = r_l2.json()["extraction"]["intelligence"]
        assert intel["translation_pending"] is False
        assert intel["parties"]["pipeline_level"] == "L2_LLM"
        assert not any("llm unavailable" in w.lower() for w in intel["validation_warnings"])
