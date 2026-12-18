"""Phase 3 (P3) property-based & negative tests for entity, deadline, and money engines."""

from __future__ import annotations

from datetime import date

from app.services.extractors.citations import extract_traffic_and_citations
from app.services.extractors.dates import extract_dates_and_deadlines
from app.services.extractors.iban_bank import validate_iban_mod97, validate_luhn
from app.services.extractors.identifiers import extract_identifiers, validate_steuer_id
from app.services.extractors.money import extract_money_and_audit
from app.services.ocr.base import OcrLine
from hypothesis import given
from hypothesis import strategies as st


def _make_valid_de_iban(bban_18: str) -> str:
    rearranged = f"{bban_18}DE00"
    expanded = "".join(str(ord(c) - 55) if c.isalpha() else c for c in rearranged)
    check = 98 - (int(expanded) % 97)
    return f"DE{check:02d}{bban_18}"


@given(st.text(alphabet="0123456789", min_size=18, max_size=18))
def test_property_iban_mod97_valid_and_single_digit_corruption(bban: str) -> None:
    """Any constructed 22-char DE IBAN passes mod-97, and mutating 1 digit fails."""
    valid_iban = _make_valid_de_iban(bban)
    assert validate_iban_mod97(valid_iban) is True

    # Mutate digit at index 8 by +1 mod 10 (mod-97 mathematical guarantee)
    d_old = int(valid_iban[8])
    d_new = (d_old + 1) % 10
    bad_iban = valid_iban[:8] + str(d_new) + valid_iban[9:]
    assert validate_iban_mod97(bad_iban) is False


@given(st.text(alphabet="0123456789", min_size=15, max_size=15))
def test_property_luhn_credit_card_and_corruption(body15: str) -> None:
    """Luhn check passes when valid check digit is appended and fails on single-digit flip."""
    digits = [int(c) for c in body15]
    total = 0
    for idx, d in enumerate(reversed(digits), start=1):
        if idx % 2 == 1:
            dbl = d * 2
            total += dbl - 9 if dbl > 9 else dbl
        else:
            total += d
    check = (10 - (total % 10)) % 10
    card = f"{body15}{check}"
    assert validate_luhn(card) is True
    bad = f"{body15}{(check + 1) % 10}"
    assert validate_luhn(bad) is False


@given(
    st.dates(min_value=date(1990, 1, 1), max_value=date(2040, 12, 31)),
)
def test_property_valid_german_date_roundtrip(d_obj: date) -> None:
    """Valid calendar dates always parse to exact ISO dates without rejection."""
    de_str = d_obj.strftime("%d.%m.%Y")
    facts, warns = extract_dates_and_deadlines(
        [OcrLine(line_id="L001", text=f"Datum: {de_str}", confidence=0.98)],
        reference_today=date(2026, 12, 16),
    )
    assert warns == []
    assert any(
        isinstance(f.value, dict) and f.value.get("iso_date") == d_obj.isoformat() for f in facts
    )


def test_deadlines_negative_and_relative_rules() -> None:
    """Reject impossible dates, ref-embedded dates & ranges; compute postal assumption."""
    lines = [
        OcrLine(line_id="L001", text="Datum: 01.10.2026"),
        OcrLine(line_id="L002", text="Aktenzeichen: 12.03.2026-99 | KontrollNr. 30.02.2026"),
        OcrLine(line_id="L003", text="Abrechnung vom 01.03.2026 bis 31.03.2026"),
        OcrLine(
            line_id="L004",
            text="Bitte senden Sie die Antwort binnen vierzehn Tagen ab Zugang.",
        ),
        OcrLine(line_id="L005", text="Termin am 17.10.2026 um 10:00 Uhr."),
    ]
    facts, warns = extract_dates_and_deadlines(
        lines, reference_today=date(2026, 12, 16), postal_days=4, holiday_region="BW"
    )
    assert any("Rejected impossible calendar date" in w for w in warns)

    # Negative check: date range & Az-embedded date must NEVER be marked deadlines
    deadlines = [
        f.value for f in facts if isinstance(f.value, dict) and f.value.get("is_deadline")
    ]
    deadline_raws = {str(d.get("raw_text")) for d in deadlines}
    assert "01.03.2026" not in deadline_raws
    assert "12.03.2026" not in deadline_raws

    # Anchor (2026-10-01) + postal (4) + 14 days = 2026-10-19
    rel = next(d for d in deadlines if d.get("is_relative"))
    assert rel["iso_date"] == "2026-10-19"
    assert "4d postal assumption" in str(rel.get("estimation_formula"))

    # Saturday appointment (2026-10-17) includes shift note
    appt = next(d for d in deadlines if d.get("raw_text") == "17.10.2026")
    assert appt["role"] == "appointment"
    assert "Saturday" in str(appt.get("shift_note"))


@given(
    st.integers(min_value=1, max_value=9999),
    st.integers(min_value=0, max_value=99),
)
def test_property_german_currency_parsing_roundtrip(euros: int, cents: int) -> None:
    """Generated EUR sums parse cleanly to matching float within 0.01."""
    formatted = f"{euros},{cents:02d} EUR"
    res = extract_money_and_audit([OcrLine(line_id="L001", text=f"Gesamtbetrag: {formatted}")])
    assert res.total_amount == round(euros + cents / 100.0, 2)
    assert res.net_direction == "pay"


def test_refund_direction_never_treated_as_amount_due() -> None:
    """Refund/Guthaben/Erstattung lines yield receive direction and total_amount=None."""
    res = extract_money_and_audit(
        [
            OcrLine(line_id="L001", text="Ihre Jahresabrechnung ergibt ein Guthaben."),
            OcrLine(line_id="L002", text="Erstattung zu Ihren Gunsten: 184,50 Euro"),
        ]
    )
    assert res.net_direction == "receive"
    assert res.refund_amount == 184.50
    assert res.total_amount is None


def test_identifiers_steuer_id_and_statutes_registry() -> None:
    """Validate Steuer-ID checksum (valid vs corrupted), extra IDs & statute verification."""
    # Construct valid 11-digit Steuer-ID via ELStAM check digit calculation
    body10 = "1234567891"
    product = 10
    for dch in body10:
        s = (int(dch) + product) % 10
        if s == 0:
            s = 10
        product = (s * 2) % 11
    chk = (11 - product) % 10
    valid_sid = f"{body10}{chk}"
    bad_sid = f"{body10}{(chk + 1) % 10}"
    assert validate_steuer_id(valid_sid) is True
    assert validate_steuer_id(bad_sid) is False

    bundle = extract_identifiers(
        [
            OcrLine(line_id="L001", text=f"Steuer-ID: {valid_sid}"),
            OcrLine(line_id="L002", text="Rechnungsnummer: INV-2026-901 | eVB-Nummer: X7K9M2P"),
            OcrLine(line_id="L003", text="Vorgangsnummer-Spezial: ABC-7788"),
        ]
    )
    assert bundle.steuer_id is not None
    assert bundle.steuer_id.status == "verified"
    assert bundle.invoice_number is not None and bundle.invoice_number.value == "INV-2026-901"
    assert bundle.evb_number is not None and bundle.evb_number.value == "X7K9M2P"
    assert any(
        isinstance(r.value, dict) and r.value.get("value") == "ABC-7788"
        for r in bundle.other_references
    )

    tc = extract_traffic_and_citations(
        [OcrLine(line_id="L001", text="Rechtsgrundlage: § 163 b StPO und § 240 AO")]
    )
    assert len(tc.citations) == 2
    assert any("statutes_registry_verified" in c.validators_passed for c in tc.citations)
