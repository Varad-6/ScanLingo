"""Phase 4 (P4) tests: 40+ doc types, 1,500+ glossary terms, multi-label & registry classifier."""

from __future__ import annotations

from app.services.classifier import classify_document
from app.services.config_registry import load_config_registry
from app.services.extractors import run_deterministic_extractors
from app.services.glossary import load_glossary_entries
from app.services.ocr.base import OcrLine


def test_registry_has_40plus_doc_types_and_1500plus_glossary_entries() -> None:
    """Ensure Phase 4 knowledge files meet breadth & zero-code-extensibility gates."""
    load_config_registry.cache_clear()
    reg = load_config_registry()
    assert len(reg.doc_types) >= 40
    expected_domains = {
        "tax_reminder",
        "tax_assessment",
        "tax_enforcement",
        "fine_hearing",
        "fine_notice",
        "vehicle_registration",
        "immigration_authority",
        "fiktionsbescheinigung",
        "residence_registration",
        "health_contribution",
        "employment_termination",
        "jobcenter_notice",
        "rent_increase",
        "utility_settlement_nebenkosten",
        "broadcasting_fee",
        "collection_letter",
        "court_dunning_order",
        "customs_notice",
        "marketing_spam",
        "other",
    }
    assert expected_domains <= set(reg.doc_types.keys())
    for doc_id, cfg in reg.doc_types.items():
        if doc_id != "other":
            assert cfg.action_template in reg.action_templates, (
                f"{doc_id} missing template {cfg.action_template}"
            )
    entries = load_glossary_entries()
    assert len(entries) >= 1500


def test_classifier_classifies_diverse_letters_and_multi_label() -> None:
    """Test multi-domain classification + multi-label (tax reminder + enforcement)."""
    cases: list[tuple[str, str]] = [
        (
            "Bescheid über Bürgergeld\nJobcenter Musterstadt\nBG-Nummer: 123BG4567\nSGB II",
            "jobcenter_notice",
        ),
        (
            "Anhörung im Verfahren\nAusländerbehörde\n"
            "Fiktionsbescheinigung nach § 81 Abs. 4 AufenthG",
            "fiktionsbescheinigung",
        ),
        (
            "Kündigung des Arbeitsverhältnisses\nHiermit kündigen wir das Arbeitsverhältnis "
            "fristgerecht. Bitte Arbeitssuchendmeldung beachten.",
            "employment_termination",
        ),
        (
            "Nebenkostenabrechnung 2025\nHeizkostenabrechnung und Vorauszahlungen\n"
            "Nachzahlung 120 EUR",
            "utility_settlement_nebenkosten",
        ),
        (
            "Mahnbescheid des Mahngericht Coburg\nWiderspruch innerhalb von zwei Wochen nach ZPO",
            "court_dunning_order",
        ),
        (
            "Exklusives Sonderangebot nur heute! Rabattcode SPARE20 — unverbindliches Angebot.",
            "marketing_spam",
        ),
    ]
    for sample_txt, expected_type in cases:
        lines = [
            OcrLine(line_id=f"L{i:03d}", text=t)
            for i, t in enumerate(sample_txt.splitlines(), 1)
        ]
        ext = run_deterministic_extractors(lines)
        cls = classify_document(sample_txt, ext)
        assert cls.doc_type == expected_type, f"Expected {expected_type}, got {cls.doc_type}"

    # Multi-label test: payment reminder containing enforcement escalation warnings
    dual_txt = (
        "Finanzamt Musterstadt\nSteuernummer: 12/345/67890\n"
        "Mahnung und Vollstreckungsankündigung!\n"
        "Zwangsvollstreckung über Finanzkasse droht bei Rückstände + Säumniszuschlag."
    )
    dual_lines = [
        OcrLine(line_id=f"L{i:03d}", text=t)
        for i, t in enumerate(dual_txt.splitlines(), 1)
    ]
    dual_cls = classify_document(dual_txt, run_deterministic_extractors(dual_lines))
    assert dual_cls.doc_type in ("tax_enforcement", "tax_reminder")
    assert len(dual_cls.secondary_types) >= 1

    # Negative / fallback test: unknown unrelated text -> `other`
    unknown_txt = "Dies ist eine völlig allgemeine private Notiz ohne amtliche Schlagwörter."
    unk_cls = classify_document(
        unknown_txt, run_deterministic_extractors([OcrLine(line_id="L001", text=unknown_txt)])
    )
    assert unk_cls.doc_type == "other"
