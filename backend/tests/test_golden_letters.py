"""Golden sample suites, Stage 5 extractor unit tests, and Stage 7-10 guard tests."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from app.schemas.document import DocumentResponse, ExtractionResponse
from app.services.analyzer import (
    analyze_translated_letter,
    build_deterministic_fallback_summary,
)
from app.services.classifier import classify_document
from app.services.exporter import export_english_document
from app.services.extractors import run_deterministic_extractors
from app.services.extractors.dates import extract_dates_and_deadlines
from app.services.extractors.iban_bank import validate_de_iban_mod97
from app.services.extractors.money import extract_money_and_audit
from app.services.llm.base import LLMCompletion, ReversiblePiiMasker
from app.services.ocr.base import OcrLine
from app.services.ocr.layout import reconstruct_layout
from app.services.ocr.text_cleaner import repair_german_ocr_lines, repair_german_ocr_lines_with_log
from app.services.translator import (
    enforce_english_date_prepositions,
    protect_entities,
    restore_entities,
    translate_german_to_simple_english,
)
from app.services.validator import run_stage10_validation

SAMPLES_DIR = Path(__file__).resolve().parent / "regression"


class _MockLocalQwen:
    provider_name = "ollama"

    async def generate(
        self,
        messages: list[dict[str, str]],
        schema: dict[str, object] | None = None,
        **opts: object,
    ) -> LLMCompletion:
        user_txt = messages[-1]["content"]
        if schema is not None:
            return LLMCompletion(
                content=json.dumps(
                    {
                        "plain_summary": (
                            "Official tax reminder from {{sender}} requesting {{total_amount}} "
                            "via {{payment_reference}}."
                        ),
                        "term_explanations": [
                            {
                                "term_de": "Mahnung",
                                "explanation": "Formal overdue tax payment reminder",
                            }
                        ],
                        "action_points": [
                            {
                                "text": (
                                    "Pay {{total_amount}} using reference {{payment_reference}}."
                                ),
                                "priority": "high",
                                "owner": "Recipient",
                                "related_field": "total_amount",
                                "line_ids": ["L024"],
                            }
                        ],
                        "risks": [
                            {
                                "text": "Compulsory enforcement (Vollstreckung) if overdue.",
                                "severity": "high",
                                "consequence": "Collection action",
                                "line_ids": ["L025"],
                            }
                        ],
                        "questions_to_ask": [],
                        "next_steps": ["Verify payment status before wiring."],
                    }
                ),
                model_used="ollama:qwen2.5:7b-instruct",
                provider_used="ollama",
            )

        # Literal translation preserving placeholders verbatim
        import re

        inner = user_txt.split("<german_text>\n", 1)[-1].rsplit("\n</german_text>", 1)[0]
        tokens = list(dict.fromkeys(re.findall(r"⟦E\d+⟧", inner)))
        tok_str = " ".join(tokens)
        return LLMCompletion(
            content=(
                f"Official notice {tok_str}. You are invited to comment on the allegation "
                "and must not fail to provide personal details; do not ignore the deadline."
            ),
            model_used="ollama:qwen2.5:7b-instruct",
            provider_used="ollama",
        )

    async def complete(
        self, *, system_prompt: str, user_prompt: str, json_mode: bool = False
    ) -> LLMCompletion:
        return await self.generate(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            json_mode=json_mode,
        )


class _BadGermanEchoLLM(_MockLocalQwen):
    async def generate(
        self,
        messages: list[dict[str, str]],
        schema: dict[str, object] | None = None,
        **opts: object,
    ) -> LLMCompletion:
        return LLMCompletion(
            content=(
                "Sehr geehrte Steuerzahlerin, die nebenstehend bezeichneten Beträge sind "
                "noch nicht eingegangen und müssen gezahlt werden."
            ),
            model_used="ollama:bad-echo",
            provider_used="ollama",
        )


def test_golden_finanzamt_mahnung_deterministic_accuracy() -> None:
    raw_txt = (SAMPLES_DIR / "finanzamt_mahnung.txt").read_text(encoding="utf-8")
    expected = json.loads((SAMPLES_DIR / "finanzamt_mahnung.json").read_text(encoding="utf-8"))

    layout = reconstruct_layout(raw_text=raw_txt)
    assert not any("file:///" in ln.text for ln in layout.lines)
    assert not any("Blatt 00001" in ln.text for ln in layout.lines)
    assert any("Blatt 00001" in m for m in layout.margin_metadata)

    repaired, _ = repair_german_ocr_lines(layout.lines)
    extracted = run_deterministic_extractors(
        repaired,
        margin_metadata=layout.margin_metadata,
        reference_today=date(2025, 12, 10),
    )
    cls_res = classify_document(layout.clean_german_text, extracted)

    assert cls_res.doc_type == expected["doc_type"]
    assert expected["sender"] in str(extracted.parties.sender.value)  # type: ignore[union-attr]
    assert expected["recipient"] in str(extracted.parties.recipient.value)  # type: ignore[union-attr]
    assert extracted.identifiers.steuernummer.value == expected["steuernummer"]  # type: ignore[union-attr]
    assert extracted.identifiers.payment_reference.value == expected["payment_reference"]  # type: ignore[union-attr]
    assert extracted.identifiers.creditor_id.value == expected["creditor_id"]  # type: ignore[union-attr]
    assert extracted.money.tax_amount == expected["tax_amount_eur"]
    assert extracted.money.late_fee == expected["late_fee_eur"]
    assert extracted.money.total_amount == expected["total_amount_eur"]
    assert extracted.money.totals_reconciled is True
    assert extracted.money.late_fee_check_passed is True

    ibans_found = {fv.value["iban"]: fv.value for fv in extracted.ibans}
    for exp_bank in expected["ibans"]:
        assert exp_bank["iban"] in ibans_found
        assert ibans_found[exp_bank["iban"]]["checksum_valid"] is True
        assert ibans_found[exp_bank["iban"]]["bic"] == exp_bank["bic"]

    # Statement date 2025-12-08 MUST NOT be labelled a deadline
    date_items = [d.value for d in extracted.dates if isinstance(d.value, dict)]
    stmt_dates = [d for d in date_items if d.get("iso_date") == expected["statement_date_iso"]]
    assert stmt_dates and all(
        d["role"] == "statement_date" and not d["is_deadline"] for d in stmt_dates
    )
    due_dates = [d for d in date_items if d.get("iso_date") == expected["due_date_iso"]]
    assert due_dates and due_dates[0]["role"] == "payment_due"
    assert any(d.get("period_label") == "Q2 2025" for d in date_items)


def test_golden_rhein_neckar_anhoerung_deterministic_accuracy() -> None:
    raw_txt = (SAMPLES_DIR / "rhein_neckar_anhoerung.txt").read_text(encoding="utf-8")
    expected = json.loads((SAMPLES_DIR / "rhein_neckar_anhoerung.json").read_text(encoding="utf-8"))

    layout = reconstruct_layout(raw_text=raw_txt)
    assert not any("file:///" in ln.text for ln in layout.lines)
    repaired, _ = repair_german_ocr_lines(layout.lines)
    extracted = run_deterministic_extractors(repaired, reference_today=date(2026, 4, 15))
    cls_res = classify_document(layout.clean_german_text, extracted)

    assert cls_res.doc_type == expected["doc_type"]
    assert expected["sender"] in str(extracted.parties.sender.value)  # type: ignore[union-attr]
    assert extracted.identifiers.aktenzeichen[0].value == expected["aktenzeichen"]
    assert "Ekici" in str(extracted.parties.contact_person.value)  # type: ignore[union-attr]

    tc = extracted.traffic_and_citations
    assert tc.vehicle_plates[0].value == expected["vehicle_plate"]
    assert tc.speed_limit_kmh.value == expected["speed_limit_kmh"]  # type: ignore[union-attr]
    assert tc.speed_measured_kmh.value == expected["speed_measured_kmh"]  # type: ignore[union-attr]
    assert tc.speed_over_kmh.value == expected["speed_over_kmh"]  # type: ignore[union-attr]
    assert expected["evidence"] in str(tc.evidence.value)  # type: ignore[union-attr]
    assert expected["witness"] in str(tc.witness.value)  # type: ignore[union-attr]
    assert tc.portals[0].url == expected["portal_url"]
    assert tc.portals[0].login == expected["portal_login"]
    assert tc.portals[0].pin_masked == "42**86"

    # Department code 30.02.01 must NOT appear as a parsed calendar date
    parsed_raws = [d.value.get("raw_text") for d in extracted.dates if isinstance(d.value, dict)]
    assert "30.02.01" not in parsed_raws
    # Relative deadline + 3 days postal estimate from 2026-03-23 = 2026-04-02
    rel_dls = [
        d.value for d in extracted.dates if isinstance(d.value, dict) and d.value.get("is_relative")
    ]
    assert rel_dls and rel_dls[0]["iso_date"] == "2026-04-02"
    assert rel_dls[0]["is_estimated"] is True
    assert rel_dls[0]["is_overdue"] is True


def test_unit_iban_checksum_date_rejection_and_money_reconcile() -> None:
    assert validate_de_iban_mod97("DE50 6600 0000 0067 0015 10") is True
    assert validate_de_iban_mod97("DE50 6600 0000 0067 0015 11") is False

    dates, warns = extract_dates_and_deadlines(
        [
            OcrLine(
                line_id="L001", text="Rechtsamt 30.02.01 und Ungültig 30.02.2025", confidence=0.95
            )
        ]
    )
    assert dates == []
    assert any("Rejected impossible calendar date '30.02.2025'" in w for w in warns)

    money = extract_money_and_audit(
        [
            OcrLine(line_id="L001", text="Schuldbetrag EUR | Ct", confidence=0.95),
            OcrLine(line_id="L002", text="Umsatzsteuer | 940 | 50 | 9 | 00", confidence=0.95),
            OcrLine(line_id="L003", text="Gesamtbetrag | 950 | 00", confidence=0.95),
        ]
    )
    assert money.totals_reconciled is False
    assert any("Amount mismatch" in n for n in money.notices)


@pytest.mark.asyncio
async def test_translation_entity_protection_german_echo_guard_and_stage9_fallback() -> None:
    text = "Bitte zahlen Sie 949,50 EUR bis 27.11.2025 auf DE50 6600 0000 0067 0015 10."
    protected, mapping = protect_entities(text)
    assert "⟦E1⟧" in protected
    assert "949,50 EUR" not in protected
    restored, lost = restore_entities(protected, mapping)
    assert restored == text and lost == []

    # Echo guard refuses to label raw German as English
    bad_res = await translate_german_to_simple_english(
        german_text="Sehr geehrte Steuerzahlerin, zahlen Sie den Betrag an das Finanzamt.",
        provider=_BadGermanEchoLLM(),
        redact_pii=False,
        use_cache=False,
    )
    assert "[translation unavailable]" in bad_res.simple_english_text

    # Stage 9 deterministic fallback & PII masker verification
    masker = ReversiblePiiMasker(extra_secrets=["Balaram Prasad Pattanaik"])
    masked = masker.mask(
        "Herrn Balaram Prasad Pattanaik IBAN DE50 6600 0000 0067 0015 10 PIN: 427186"
    )
    assert "427186" not in masked and "Balaram" not in masked
    assert "427186" in masker.unmask(masked)

    # Full Stage 8 analysis + Stage 10 numeric audit + cleaned German DOCX export
    raw_txt = (SAMPLES_DIR / "finanzamt_mahnung.txt").read_text(encoding="utf-8")
    layout = reconstruct_layout(raw_text=raw_txt)
    extracted = run_deterministic_extractors(layout.lines, margin_metadata=layout.margin_metadata)
    cls_res = classify_document(layout.clean_german_text, extracted)
    fallback = build_deterministic_fallback_summary(
        extracted=extracted, classification=cls_res, lines=layout.lines
    )
    assert "940.50 EUR" in fallback.plain_summary and "949.50 EUR" in fallback.plain_summary

    analyzed = await analyze_translated_letter(
        english_text=(
            "Pay 949.50 EUR and see tax 940.50 EUR and surcharge 9.00 EUR plus invented 88888 EUR."
        ),
        extracted=extracted,
        classification=cls_res,
        lines=layout.lines,
        provider=_MockLocalQwen(),
        redact_pii=False,
    )
    assert "949.50 EUR" in analyzed.plain_summary

    from app.services.translator import TranslationResult

    val = run_stage10_validation(
        german_text=layout.clean_german_text,
        extracted=extracted,
        classification=cls_res,
        translation=TranslationResult(
            simple_english_text="Pay 949.50 EUR plus invented 88888.",
            model_used="mock",
        ),
        analysis=analyzed,
    )
    assert val.numeric_audit_passed is False
    assert "88888" in val.invented_numbers_in_english

    # Export cleaned_german_docx & verify "German text (OCR, cleaned)" heading
    from app.schemas.document import LetterIntelligence

    doc_resp = DocumentResponse(
        id="golden-test",
        original_filename="mahnung.jpg",
        mime_type="image/jpeg",
        sha256_hash="0" * 64,
        file_size_bytes=100,
        status="READY",
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
        extraction=ExtractionResponse(
            raw_german_text=layout.clean_german_text,
            simple_english_text="Translation with ⟦E99⟧ check",
            intelligence=LetterIntelligence(
                summary_context=fallback.plain_summary,
                german_numbered_appendix=layout.numbered_german_text,
            ),
            ocr_engine_used="paddleocr",
            ocr_confidence=0.95,
            model_used="mock",
            updated_at=datetime.now(UTC),
        ),
    )
    de_art = export_english_document(doc_resp, "cleaned_german_docx")
    assert de_art.filename == "mahnung_german_clean.docx"
    assert len(de_art.content) > 10_000
    en_art = export_english_document(doc_resp, "english_txt")
    # P0-1 gate ensures no ⟦ or ⟧ escapes into txt/docx/json output
    assert "⟦" not in en_art.content.decode("utf-8")


def test_golden_image45_vehicle_registration_overdue_and_actions() -> None:
    raw_txt = (SAMPLES_DIR / "image45.txt").read_text(encoding="utf-8")
    expected = json.loads((SAMPLES_DIR / "image45.json").read_text(encoding="utf-8"))
    frozen_today = date.fromisoformat(expected["frozen_today_iso"])

    layout = reconstruct_layout(raw_text=raw_txt)
    repaired, _, _ = repair_german_ocr_lines_with_log(layout.lines)
    ext = run_deterministic_extractors(
        repaired,
        margin_metadata=layout.margin_metadata,
        key_values=layout.key_values,
        reference_today=frozen_today,
    )
    cls_res = classify_document(layout.clean_german_text, ext)

    assert cls_res.doc_type == "vehicle_registration"
    assert expected["sender"] in str(ext.parties.sender.value)  # type: ignore[union-attr]
    assert expected["recipient"] in str(ext.parties.recipient.value)  # type: ignore[union-attr]
    assert ext.identifiers.aktenzeichen[0].value == expected["aktenzeichen"]
    assert ext.vehicle.make.value == expected["vehicle_make"]  # type: ignore[union-attr]
    assert ext.vehicle.vehicle_type.value == expected["vehicle_type"]  # type: ignore[union-attr]
    assert ext.vehicle.vehicle_class.value == expected["vehicle_class"]  # type: ignore[union-attr]
    assert ext.traffic_and_citations.vehicle_plates[0].value == expected["vehicle_plate"]
    assert "Herr Schreiber" in str(ext.parties.contact_person.value)  # type: ignore[union-attr]

    phone_roles = {lp.role: lp.normalized for lp in ext.traffic_and_citations.labeled_phones}
    assert (
        phone_roles.get("contact_phone", phone_roles.get("case_officer"))
        == expected["phone_case_officer"]
    )
    assert phone_roles["fax_case_officer"] == expected["fax_case_officer"]
    assert phone_roles["switchboard"] == expected["phone_switchboard"]
    assert phone_roles["fax_central"] == expected["fax_central"]
    assert len(phone_roles) == len(ext.traffic_and_citations.labeled_phones)
    assert expected["email_case_officer"] in ext.traffic_and_citations.emails
    assert expected["email_central"] in ext.traffic_and_citations.emails
    assert ext.parties.opening_hours is not None
    assert "07:30-12:00" in str(ext.parties.opening_hours.value)
    assert "07:30-17:00" in str(ext.parties.opening_hours.value)
    assert not any("receipts" in d.lower() for d in ext.parties.requested_documents)
    assert "Option A" in ext.parties.requested_documents_by_option
    assert "Option B" in ext.parties.requested_documents_by_option
    assert "debt" not in cls_res.consult_hint.lower()
    assert "sending authority" in cls_res.consult_hint.lower()

    date_items = [d.value for d in ext.dates if isinstance(d.value, dict)]
    assert any(
        d.get("iso_date") == expected["letter_date_iso"] and d.get("role") == "letter_date"
        for d in date_items
    )
    dls = [
        d
        for d in date_items
        if d.get("iso_date") == expected["deadline_iso"] and d.get("is_deadline")
    ]
    assert dls and dls[0]["role"] == "compliance_deadline"
    assert dls[0]["inclusive"] is True
    assert dls[0]["is_overdue"] is True
    assert dls[0]["days_overdue"] == 54

    assert ext.directives.action_points
    opt_action = ext.directives.action_points[0]
    assert opt_action.provenance == "from_letter"
    assert len(opt_action.alternatives) == 2
    assert any("Bankeinzugsbelege" in c for c in opt_action.constraints)
    assert opt_action.priority == "high"
    suggested = [a for a in ext.directives.action_points if a.provenance == "suggested"]
    assert suggested and suggested[0].deadline_ref is None
    assert "as soon as possible" in (suggested[0].title or "")
    assert "(suggested, not in the letter)" in (suggested[0].title or "")
    assert ext.directives.risks and ext.directives.risks[0].severity == "high"
    assert ext.money.total_amount is None

    from app.services.validator import verify_extraction_evidence_invariant

    ev_ok, ev_viols = verify_extraction_evidence_invariant(ext, repaired)
    assert ev_ok, ev_viols


def test_placeholder_global_restore_no_org_and_p1_ocr_repairs() -> None:
    # Org names must NEVER become placeholders; duplicate factual refs must restore everywhere
    de_sample = (
        "Landratsamt Rhein-Neckar-Kreis Aktenzeichen HD KT430. "
        "Bitte geben Sie HD KT430 bis zum 23.10.2026 an."
    )
    protected, mapping = protect_entities(
        de_sample, extra_entities=["Landratsamt Rhein-Neckar-Kreis", "HD KT430"]
    )
    assert "Landratsamt Rhein-Neckar-Kreis" in protected
    assert len(mapping) == 2  # HD KT430 (once mapped) + date phrase
    assert protected.count("⟦E1⟧") == 2
    dup_en = "District Office (Landratsamt) Rhein-Neckar-Kreis ref ⟦E1⟧, confirm ⟦E1⟧ ⟦E2⟧."
    restored, lost = restore_entities(dup_en, mapping)
    assert lost == []
    assert "⟦" not in restored and "⟧" not in restored
    assert restored.count("HD KT430") == 2
    assert "by 23.10.2026" in restored

    fixed_prep, notes = enforce_english_date_prepositions(
        "bis zum 23.10.2026 nachweisen", "Please prove coverage before 23.10.2026."
    )
    assert "by 23.10.2026" in fixed_prep and notes

    # Fused KV header + orphan AAU + low-confidence opening hours + typo & email domain repair
    noisy_lines = [
        OcrLine(
            line_id="R001",
            text="Telefon-Zentrale E-Mail Bearbeterinollugsdienst@Rhein-Neckar-Kreis.de",
            confidence=0.80,
        ),
        OcrLine(line_id="R002", text="fnszeiten:oDDoFr.-1: Mi: 07:30 - 17:00 Uhr", confidence=0.60),
        OcrLine(line_id="R003", text="AAU", confidence=0.90),
        OcrLine(line_id="R004", text="Fahrzeugtyp: | amtl. Kennzeichen: HD KT430", confidence=0.90),
        OcrLine(
            line_id="R005",
            text=(
                "Miteilung Adelsförsterpfad7 durch eine . neue "
                "www.rhein-neckar-kreis.de post@mhein-neckar-kreis.de"
            ),
            confidence=0.90,
        ),
    ]
    lay = reconstruct_layout(raw_lines=noisy_lines)
    rep, _, corrs = repair_german_ocr_lines_with_log(lay.lines)
    ext = run_deterministic_extractors(rep, key_values=lay.key_values)
    joined_rep = "\n".join(ln.text for ln in rep)

    assert "Mitteilung" in joined_rep
    assert "Adelsförsterpfad 7" in joined_rep
    assert "durch eine neue" in joined_rep
    assert "[opening hours unclear in scan]" in joined_rep
    assert ext.vehicle.vehicle_type and ext.vehicle.vehicle_type.value == "AAU"
    assert "Vollzugsdienst@Rhein-Neckar-Kreis.de" in ext.traffic_and_citations.emails
    assert "post@rhein-neckar-kreis.de" in ext.traffic_and_citations.emails
    assert corrs

    # Ensure scanlingo.eval runs cleanly >=95%
    from scanlingo.eval import run_eval

    ev = run_eval()
    assert ev["overall_field_accuracy"] >= 0.95
    assert ev["leaked_placeholders"] == 0
    assert ev["invented_numbers_in_english"] == 0
