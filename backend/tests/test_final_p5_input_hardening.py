"""Final Phase P5 tests: EN grammars, EPC QR cross-check, overlays, glare/photo/forms & dHash."""

from __future__ import annotations

import io
from datetime import date

import cv2
import numpy as np
import pytest
from app.services.extractors import run_deterministic_extractors
from app.services.extractors.dates import extract_dates_and_deadlines
from app.services.ocr.base import OcrLine
from app.services.ocr.layout import reconstruct_layout
from app.services.ocr.overlay_filter import (
    compute_dhash_hex,
    detect_form_fields,
    dhash_hamming_distance,
    filter_overlay_lines,
)
from app.services.preprocessor import preprocess_image_bytes, rotate_image_quadrant
from app.services.qr_epc import parse_and_cross_validate_qrs, parse_epc_girocode
from app.services.translator import translate_german_to_simple_english
from PIL import Image


def test_p5_epc_girocode_decoder_and_cross_validator() -> None:
    """Decode EPC069-12 GiroCode QR, flag OCR conflicts, isolate portal links & skip PZN."""
    bcd = "\n".join(
        [
            "BCD",
            "002",
            "1",
            "SCT",
            "COBADEFFXXX",
            "City Treasury Office",
            "DE89370400440532013000",
            "EUR55.00",
            "",
            "",
            "REF-2026-0091",
        ]
    )
    item, raw_iban = parse_epc_girocode(bcd)
    assert item is not None and raw_iban == "DE89370400440532013000"
    assert item.amount_eur == 55.0
    assert item.reference == "REF-2026-0091"

    # Match case
    qrs, notes, rec = parse_and_cross_validate_qrs(
        [bcd, "https://portal.example.org/hearing", "PZN01234567"],
        ocr_valid_ibans=["DE89370400440532013000"],
        ocr_total_amount=55.0,
    )
    assert len(qrs) == 2  # PZN ignored
    assert qrs[0].matches_ocr_iban is True
    assert qrs[0].matches_ocr_amount is True
    assert qrs[1].qr_type == "url" and qrs[1].unverified_link is True
    assert any("matches OCR IBAN" in n for n in notes)
    assert len(rec) == 1

    # Conflict case
    qrs_bad, notes_bad, _ = parse_and_cross_validate_qrs(
        [bcd],
        ocr_valid_ibans=["DE02120300000000202051"],
        ocr_total_amount=75.0,
    )
    assert qrs_bad[0].matches_ocr_iban is False
    assert any("CONFLICT: QR IBAN" in n for n in notes_bad)
    assert any("CONFLICT: Payment QR amount" in n for n in notes_bad)


def test_p5_english_dates_roles_and_slash_disambiguation() -> None:
    """English dates (`October 16, 2026`, `16 October 2026`, `10/16/2026`) & relative parse."""
    lines = [
        OcrLine(line_id="L001", text="Notice Dated: October 16, 2026"),
        OcrLine(line_id="L002", text="Payment due by 23 October 2026"),
        OcrLine(line_id="L003", text="Final payment due date: 10/30/2026"),
        OcrLine(line_id="L004", text="Please pay within 1 week from receipt."),
        OcrLine(line_id="L005", text="Invalid check: February 30, 2026"),
    ]
    facts, warns = extract_dates_and_deadlines(lines, reference_today=date(2026, 11, 5))
    vals = [f.value for f in facts if isinstance(f.value, dict)]
    by_raw = {v["raw_text"]: v for v in vals}
    assert by_raw["October 16, 2026"]["iso_date"] == "2026-10-16"
    assert by_raw["October 16, 2026"]["role"] == "letter_date"
    assert by_raw["23 October 2026"]["iso_date"] == "2026-10-23"
    assert by_raw["23 October 2026"]["is_deadline"] is True
    assert by_raw["23 October 2026"]["is_overdue"] is True
    assert by_raw["10/30/2026"]["iso_date"] == "2026-10-30"
    assert any("within 1 week from receipt" in str(v["raw_text"]).lower() for v in vals)
    assert any("February 30, 2026" in w for w in warns)


@pytest.mark.asyncio
async def test_p5_english_source_skips_translation_with_reduced_confidence_notice() -> None:
    """Already machine-translated EN letters skip DE->EN MT and emit required warning."""
    res = await translate_german_to_simple_english(
        german_text="Payment reminder: Please transfer 45.00 EUR by October 25, 2026.",
        provider=None,
        redact_pii=False,
        target_language="en",
        source_language="en",
    )
    assert "45.00 EUR" in res.simple_english_text
    assert any("already machine-translated" in n for n in res.notices)


def test_p5_overlay_filter_form_fields_and_layout() -> None:
    """UI chrome / translator overlays are dropped cleanly while form checkboxes are captured."""
    raw_lines = [
        OcrLine(line_id="L001", text="Translated with Google"),
        OcrLine(line_id="L002", text="9:41 5G"),
        OcrLine(line_id="L003", text="100%"),
        OcrLine(line_id="L004", text="Try it yourself!"),
        OcrLine(line_id="L005", text="[x] Eigennutzung durch Eigentümer"),
        OcrLine(line_id="L006", text="[ ] Untermieter"),
        OcrLine(line_id="L007", text="Name: [handwritten - not reliably read]"),
    ]
    kept, dropped = filter_overlay_lines(raw_lines)
    assert len(dropped) == 4
    assert len(kept) == 3
    forms = detect_form_fields(kept)
    assert len(forms) == 3
    assert forms[0].checked is True
    assert forms[1].checked is False
    assert forms[2].handwritten is True

    layout = reconstruct_layout(raw_lines=raw_lines)
    assert "Translated with" not in layout.clean_german_text
    assert any(rec.filter_name == "overlay_ui_chrome" for rec in layout.dropped_line_records)


def test_p5_preprocessor_rotation_cutoff_photo_exclusion_and_dhash() -> None:
    """Check lossless rotation, right-edge cut-off signal, embedded photo exclusion & dHash."""
    # Wide rectangular synthetic letter rotated -> check rotate_image_quadrant & dHash stability
    img = np.full((300, 500, 3), 245, dtype=np.uint8)
    # Draw sharp right-edge border strokes simulating page cut off at right edge
    for y in range(60, 240, 20):
        cv2.line(img, (460, y), (499, y + 4), (20, 20, 20), 3)
    # Draw colorful textured rectangle simulating an embedded driver camera photo
    rng = np.random.default_rng(42)
    photo_patch = rng.integers(40, 180, size=(100, 120, 3), dtype=np.uint8)
    img[40:140, 40:160] = photo_patch

    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
    assert ok
    raw_bytes = buf.tobytes()

    prep = preprocess_image_bytes(raw_bytes)
    assert "right" in prep.cutoff_edges
    assert prep.evidence_photo_present is True
    assert len(prep.photo_boxes) >= 1

    # Re-encode at lower JPEG quality -> perceptual dHash Hamming distance stays tiny
    with Image.open(io.BytesIO(raw_bytes)) as im:
        b2 = io.BytesIO()
        im.save(b2, format="JPEG", quality=50)
        recompressed = b2.getvalue()
    h1 = compute_dhash_hex(raw_bytes)
    h2 = compute_dhash_hex(recompressed)
    assert dhash_hamming_distance(h1, h2) <= 4

    rot = rotate_image_quadrant(raw_bytes, 90)
    with Image.open(io.BytesIO(rot)) as rotated_im:
        assert rotated_im.size == (300, 500)


def test_p5_english_money_stacked_refs_corporate_sender_and_bank_bic() -> None:
    """Verify EN currency, dateline, stacked refs, corporate sender, bare BIC, and phones."""
    lines = [
        OcrLine(line_id="L001", text="Muster Forderungsmanagement GmbH", confidence=0.95),
        OcrLine(line_id="L002", text="Max-Bruder-Strasse 3, 80331 Musterstadt", confidence=0.95),
        OcrLine(line_id="L003", text="+49 89 123 456 78", confidence=0.95),
        OcrLine(line_id="L004", text="service@muster-inkasso.example", confidence=0.95),
        OcrLine(line_id="L005", text="Musterstadt, October 16, 2026", confidence=0.95),
        OcrLine(line_id="L006", text="Our file number", confidence=0.95),
        OcrLine(line_id="L007", text="M99-12345", confidence=0.95),
        OcrLine(line_id="L008", text="Creditor: Beispiel Handels AG", confidence=0.95),
        OcrLine(
            line_id="L009",
            text="With reference to our payment request dated October 1. 2026.",
            confidence=0.95,
        ),
        OcrLine(line_id="L010", text="Total claim: EUR 1,381.51.", confidence=0.95),
        OcrLine(
            line_id="L011",
            text="Please remit by October 26, 2026 citing the payment reference",
            confidence=0.95,
        ),
        OcrLine(line_id="L012", text="PAY-9988", confidence=0.95),
        OcrLine(
            line_id="L013",
            text="Bank details: DE89 3704 0044 0532 0130 00 COBADEFFXXX",
            confidence=0.95,
        ),
        OcrLine(line_id="L014", text="030 7777-888", confidence=0.95),
    ]
    ext = run_deterministic_extractors(lines, reference_today=date(2026, 10, 20))

    assert ext.parties.sender is not None
    assert ext.parties.sender.value == "Muster Forderungsmanagement GmbH"

    assert ext.money.total_amount == pytest.approx(1381.51)

    date_vals = [f.value for f in ext.dates if isinstance(f.value, dict)]
    by_raw = {d["raw_text"]: d for d in date_vals}
    assert by_raw["October 16, 2026"]["role"] == "letter_date"
    assert by_raw["October 1. 2026"]["iso_date"] == "2026-10-01"
    assert by_raw["October 1. 2026"]["role"] != "letter_date"

    az_vals = [str(f.value) for f in ext.identifiers.aktenzeichen]
    assert "M99-12345" in az_vals
    assert not any("Strasse" in v for v in az_vals)
    assert ext.identifiers.payment_reference is not None
    assert ext.identifiers.payment_reference.value == "PAY-9988"

    iban_bics = [
        f.value.get("bic") for f in ext.ibans if isinstance(f.value, dict) and f.value.get("bic")
    ]
    assert "COBADEFFXXX" in iban_bics
    assert "+49 89 123 456 78" in ext.traffic_and_citations.phones
    # Negative check: bare domestic unlabelled number stays out of phones
    assert "+49 30 7777-888" not in ext.traffic_and_citations.phones

