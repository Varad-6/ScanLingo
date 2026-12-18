"""Final Phase P6 tests: new doc types (>=2 positive + >=1 negative each) & closure polarity."""

from __future__ import annotations

import pytest
from app.services.analyzer import build_deterministic_fallback_summary
from app.services.classifier import classify_document
from app.services.extractors import run_deterministic_extractors
from app.services.ocr.base import OcrLine
from app.services.urgency import compute_urgency

_DOC_TYPE_CASES: list[tuple[str, str, str, str]] = [
    (
        "warning_fine_payment",
        "Verwarnung mit Verwarnungsgeld: Zahlung von 55,00 EUR mit Ihrem Einverständnis "
        "ohne Zahlungserleichterung.",
        "Warning fine offer 55.00 EUR, no installment relief, pay by reference Ref-123.",
        "Bußgeldbescheid: Hiermit wird gegen Sie eine Geldbuße festgesetzt.",
    ),
    (
        "fine_hearing",
        "Anhörung im Bußgeldverfahren: Zentrale Bußgeldstelle bittet um Rücksendung "
        "des Anhörungsbogen.",
        "Central Fine Office: Hearing in fine proceedings, Online-Anhörung available.",
        "Verfahren wird eingestellt gemäß § 46 OWiG.",
    ),
    (
        "fine_reminder",
        "Erinnerung: Ihr unbezahltes Verwarnungsgeld ist nicht eingegangen, sonst weitere Kosten.",
        "Reminder of a warning fine: unpaid balance, Bußgeldverfahren wird eingeleitet.",
        "Verfahren wird eingestellt — keine Zahlung erforderlich.",
    ),
    (
        "fine_closure",
        "Einstellung des Verfahrens: Das Bußgeldverfahren wird gemäß § 46 OWiG eingestellt.",
        "Proceeding discontinued: no payment or further response is required.",
        "Zahlungsaufforderung über 55,00 EUR Verwarnungsgeld binnen 7 Tagen.",
    ),
    (
        "vehicle_defect_notice",
        "Mängelmeldung: Nachweis der Mängelbeseitigung bei Prüfstelle oder Fachwerkstatt.",
        "Vehicle defects notice: rectify defects and submit confirmation to inspection office.",
        "Fehlender Versicherungsschutz: Haftpflichtversicherung nachweisen.",
    ),
    (
        "debt_collection",
        "Inkassobüro: Letzte außergerichtliche Zahlungsaufforderung und Inkassokosten.",
        "Collection agency final payment request including default interest and principal.",
        "Finanzamt Steuerbescheid zur Einkommensteuer 2025.",
    ),
    (
        "social_insurance_account_info",
        "Krankenkasse Kontoinformationen: Übersicht über Ihr Beitragskonto der Sozialversicherung.",
        "Health insurer account information overview showing current contribution balance.",
        "Mahnung: Beitragsrückstand mit Vollstreckungsankündigung.",
    ),
    (
        "social_insurance_account_opening",
        "Krankenkasse: Eröffnung eines Beitragskontos unter Ihrer Betriebsnummer bestätigt.",
        "Confirmation: opening of contribution account completed by health insurer.",
        "Mahnung über offenen Beitragsrückstand.",
    ),
    (
        "social_insurance_reminder",
        "Krankenkasse Mahnung: Beitragsrückstand nach Verwaltungsvollstreckungsgesetz.",
        "Health insurer payment reminder referencing administrative enforcement law.",
        "Finanzamt Mahnung Umsatzsteuer Säumniszuschlag.",
    ),
    (
        "minijob_payment_order",
        "Minijob-Zentrale Zahlungsaufforderung für Pauschalbeiträge gemäß Abgabenordnung.",
        "Minijob Center payment order for contribution demand and net remaining balance.",
        "Finanzamt Steuerbescheid Grundsteuer.",
    ),
    (
        "residence_confirmation_form",
        "Wohnungsgeberbestätigung nach § 19 Bundesmeldegesetz: Eigentümer bestätigt Einzugsdatum.",
        "Landlord residence confirmation form (§ 19 BMG) with move-in date.",
        "Mahnung Zahlungsaufforderung 150,00 EUR binnen 7 Tagen.",
    ),
    (
        "form",
        "Antragsformular: Zutreffendes ankreuzen und mit Unterschrift einreichen. [x] Ja [ ] Nein",
        "Official Formular: [x] confirmed [ ] declined. Unterschrift required below.",
        "Mahnung über offene Forderung.",
    ),
]


@pytest.mark.parametrize("doc_id,pos1,pos2,neg", _DOC_TYPE_CASES)
def test_p6_doc_types_two_positive_one_negative(
    doc_id: str, pos1: str, pos2: str, neg: str
) -> None:
    """Verify each P6 doc type matches >=2 positive cases and rejects a negative control."""
    ext1 = run_deterministic_extractors([OcrLine(line_id="L001", text=pos1)])
    cls1 = classify_document(pos1, ext1)
    assert cls1.doc_type == doc_id, f"pos1 expected {doc_id}, got {cls1.doc_type}"

    ext2 = run_deterministic_extractors([OcrLine(line_id="L001", text=pos2)])
    cls2 = classify_document(pos2, ext2)
    assert cls2.doc_type == doc_id, f"pos2 expected {doc_id}, got {cls2.doc_type}"

    ext_neg = run_deterministic_extractors([OcrLine(line_id="L001", text=neg)])
    cls_neg = classify_document(neg, ext_neg)
    assert cls_neg.doc_type != doc_id, f"negative control falsely classified as {doc_id}"


def test_p6_closure_notice_urgency_is_none_and_no_action_required() -> None:
    """Discontinued/closure notices yield urgency 'none' and deterministic closure guidance."""
    txt = "Zentrale Bußgeldstelle: Das Verfahren wird eingestellt (§ 46 OWiG i.V.m. § 170 StPO)."
    lines = [OcrLine(line_id="L001", text=txt)]
    ext = run_deterministic_extractors(lines)
    cls = classify_document(txt, ext)
    assert cls.doc_type == "fine_closure"
    urg = compute_urgency(clean_german=txt, extracted=ext, classification=cls)
    assert urg.level == "none"

    fb = build_deterministic_fallback_summary(extracted=ext, classification=cls, lines=lines)
    assert fb.no_action_required is True
    assert fb.action_points == []
