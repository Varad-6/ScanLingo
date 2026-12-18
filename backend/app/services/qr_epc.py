"""P5 GiroCode / EPC069-12 BCD QR decoder, portal QR isolator & OCR cross-validator."""

from __future__ import annotations

import re

from app.schemas.document import QRPaymentItem
from app.services.extractors.iban_bank import validate_iban_mod97
from app.services.privacy import mask_iban_inline

_URL_RE = re.compile(r"^https?://[^\s<>]+$", re.IGNORECASE)
_DATAMATRIX_PZN_RE = re.compile(r"^(?:PZN\s*\d{6,10}|\d{8,36}|\*\d+\*)$", re.IGNORECASE)


def _normalize_iban(raw: str) -> str:
    return re.sub(r"[\s_]+", "", raw).upper()


def parse_epc_girocode(payload: str) -> tuple[QRPaymentItem | None, str | None]:
    """Parse EPC069-12 (`BCD` GiroCode) multiline payload -> `(QRPaymentItem, raw_valid_iban)`."""
    lines = [ln.rstrip("\r") for ln in payload.splitlines()]
    if len(lines) < 7 or lines[0].strip().upper() != "BCD":
        return None, None

    # EPC069-12 lines: 0:BCD, 1:ver, 2:cs, 3:SCT, 4:BIC, 5:Name, 6:IBAN, 7:EUR12.34, 9/10:ref
    bic = lines[4].strip().upper() if len(lines) > 4 else None
    creditor = lines[5].strip() if len(lines) > 5 else None
    raw_iban = _normalize_iban(lines[6]) if len(lines) > 6 else ""
    amt_str = lines[7].strip() if len(lines) > 7 else ""
    amount_eur: float | None = None
    m_amt = re.match(r"^(?:EUR)?\s*(\d+(?:[.,]\d{1,2})?)$", amt_str, re.IGNORECASE)
    if m_amt:
        amount_eur = round(float(m_amt.group(1).replace(",", ".")), 2)

    ref_parts = [lines[i].strip() for i in (9, 10) if i < len(lines) and lines[i].strip()]
    ref = " ".join(ref_parts) or None
    iban_valid = validate_iban_mod97(raw_iban) if raw_iban else False

    item = QRPaymentItem(
        qr_type="epc_girocode",
        raw_payload="[EPC_GIROCODE_PARSED]",
        creditor_name=creditor or None,
        iban_masked=mask_iban_inline(raw_iban) if raw_iban else None,
        bic=bic or None,
        amount_eur=amount_eur,
        reference=ref,
    )
    return item, (raw_iban if iban_valid else None)


def parse_and_cross_validate_qrs(
    payloads: list[str],
    *,
    ocr_valid_ibans: list[str] | None = None,
    ocr_total_amount: float | None = None,
) -> tuple[list[QRPaymentItem], list[str], list[dict[str, str]]]:
    """Decode EPC/URL QR codes, ignore DataMatrix/PZN, cross-check IBAN & amount vs OCR."""
    items: list[QRPaymentItem] = []
    notices: list[str] = []
    qr_verified_ibans: list[dict[str, str]] = []
    norm_ocr_ibans = {_normalize_iban(i) for i in (ocr_valid_ibans or []) if i}

    for raw in payloads:
        txt = raw.strip()
        if not txt or _DATAMATRIX_PZN_RE.match(txt):
            continue

        epc_item, raw_iban = parse_epc_girocode(txt)
        if epc_item is not None:
            matches_iban: bool | None = None
            if raw_iban:
                if raw_iban in norm_ocr_ibans:
                    matches_iban = True
                    notices.append(
                        f"Payment QR (EPC GiroCode) matches OCR IBAN {epc_item.iban_masked}."
                    )
                elif norm_ocr_ibans:
                    matches_iban = False
                    notices.append(
                        f"CONFLICT: QR IBAN ({epc_item.iban_masked}) differs from OCR IBAN; "
                        "mod-97 validated QR IBAN takes precedence."
                    )
                else:
                    notices.append(
                        f"Payment QR recovered mod-97 validated IBAN {epc_item.iban_masked}."
                    )
                qr_verified_ibans.append(
                    {
                        "iban": raw_iban,
                        "bic": epc_item.bic or "",
                        "bank_name": epc_item.creditor_name or "",
                        "reference": epc_item.reference or "",
                    }
                )
            else:
                notices.append("Payment QR decoded, but embedded IBAN failed mod-97 checksum.")

            matches_amt: bool | None = None
            if epc_item.amount_eur is not None and ocr_total_amount is not None:
                matches_amt = abs(epc_item.amount_eur - ocr_total_amount) <= 0.02
                if not matches_amt:
                    notices.append(
                        f"CONFLICT: Payment QR amount ({epc_item.amount_eur:.2f} EUR) differs "
                        f"from OCR total ({ocr_total_amount:.2f} EUR)."
                    )

            items.append(
                epc_item.model_copy(
                    update={"matches_ocr_iban": matches_iban, "matches_ocr_amount": matches_amt}
                )
            )
            continue

        if _URL_RE.match(txt):
            items.append(
                QRPaymentItem(
                    qr_type="url",
                    raw_payload=txt,
                    url=txt,
                    unverified_link=True,
                )
            )
            notices.append("QR code contains an external portal URL (flagged: unverified link).")
            continue

    return items, notices, qr_verified_ibans
