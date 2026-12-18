"""Deterministic German IBAN (ISO 13616 Mod-97), BIC, and bank name extractor."""

from __future__ import annotations

import re

from pydantic import BaseModel

from app.services.extractors.common import FieldValue, status_from_confidence
from app.services.ocr.base import OcrLine

_IBAN_RAW_RE = re.compile(
    r"\b([A-Z]{2}[\s_]*\d{2}(?:[\s_]*[A-Z0-9]{4}){2,7}(?:[\s_]*[A-Z0-9]{1,4})?)\b",
    re.IGNORECASE,
)
_CARD_RAW_RE = re.compile(r"\b(\d{4}[\s\-]\d{4}[\s\-]\d{4}[\s\-]\d{3,4})\b")
_IBAN_COUNTRY_LENGTHS: dict[str, int] = {
    "DE": 22,
    "AT": 20,
    "CH": 21,
    "FR": 27,
    "NL": 18,
    "BE": 16,
    "ES": 24,
    "IT": 27,
    "PL": 28,
}
_BIC_RE = re.compile(r"\bBIC\s*[:#]?\s*([A-Z]{6}[A-Z0-9]{2}(?:[A-Z0-9]{3})?)\b")
_BANK_CUES = (
    "Dt. Bundesbank",
    "Bundesbank",
    "LBBW",
    "BW-Bank",
    "Sparkasse",
    "Volksbank",
    "Commerzbank",
    "Deutsche Bank",
    "Postbank",
)


class BankAccountFact(BaseModel):
    """Extracted bank account with normalized/masked IBAN, BIC, bank label & mod-97 audit."""

    iban: str
    iban_masked: str
    bic: str | None = None
    bank_name: str | None = None
    checksum_valid: bool
    line_id: str | None = None
    confidence: float = 1.0


def mask_iban(iban: str) -> str:
    """Mask middle digits of a normalized or spaced IBAN."""
    compact = re.sub(r"[\s_]+", "", iban).upper()
    if len(compact) <= 8:
        return compact
    return f"{compact[:4]} **** **** {compact[-4:]}"


def validate_iban_mod97(iban: str) -> bool:
    """Verify country length (where known) and ISO 13616 mod-97 == 1 for any SEPA IBAN."""
    compact = re.sub(r"[\s_]+", "", iban).upper()
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", compact):
        return False
    expected_len = _IBAN_COUNTRY_LENGTHS.get(compact[:2])
    if expected_len is not None and len(compact) != expected_len:
        return False
    rearranged = f"{compact[4:]}{compact[:4]}"
    expanded = "".join(str(ord(ch) - 55) if ch.isalpha() else ch for ch in rearranged)
    remainder = 0
    for ch in expanded:
        remainder = (remainder * 10 + int(ch)) % 97
    return remainder == 1


def validate_de_iban_mod97(iban: str) -> bool:
    """Verify length=22 and ISO 13616 mod-97 checksum == 1 for German IBANs."""
    compact = re.sub(r"[\s_]+", "", iban).upper()
    return compact.startswith("DE") and validate_iban_mod97(compact)


def validate_luhn(number_str: str) -> bool:
    """Return True if a digit string passes standard ISO/IEC 7812 Luhn checksum."""
    digits = [int(ch) for ch in re.sub(r"\D", "", number_str)]
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    for idx, d in enumerate(reversed(digits)):
        if idx % 2 == 1:
            dbl = d * 2
            total += dbl - 9 if dbl > 9 else dbl
        else:
            total += d
    return total % 10 == 0


def mask_card_number(card_str: str) -> str:
    """Mask all but the last 4 digits of a payment card number."""
    digits = re.sub(r"\D", "", card_str)
    return f"**** **** **** {digits[-4:]}" if len(digits) >= 4 else "****"


def _clean_bank_line(text: str) -> str | None:
    cleaned = _IBAN_RAW_RE.sub("", text)
    cleaned = re.sub(r"\bBIC\s*[:#]?\s*[A-Z0-9]{8,11}\b", "", cleaned)
    cleaned = re.sub(r"\(\s*\)", "", cleaned)
    cleaned = re.sub(r"\bBankverbindung\b", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bBank\b", "", cleaned)
    cleaned = re.sub(r"\bIBAN\b", "", cleaned, flags=re.IGNORECASE).strip(" :|-()")
    # Strip Kontoinhaber / non-bank pipe prefix if bank name appears on same footer row
    if "|" in cleaned:
        parts = [
            p.strip() for p in cleaned.split("|") if any(c.lower() in p.lower() for c in _BANK_CUES)
        ]
        if parts:
            cleaned = parts[-1]
    if len(cleaned) >= 3 and any(cue.lower() in cleaned.lower() for cue in _BANK_CUES):
        return cleaned.strip(" :|-()")
    return None


def extract_ibans_and_banks(lines: list[OcrLine]) -> list[FieldValue]:
    """Extract all DE IBANs alongside nearby BICs, bank names, and mod-97 status."""
    seen: set[str] = set()
    results: list[FieldValue] = []

    for idx, line in enumerate(lines):
        for cm in _CARD_RAW_RE.finditer(line.text):
            raw_card = cm.group(1)
            if validate_luhn(raw_card):
                masked_c = mask_card_number(raw_card)
                if masked_c not in seen:
                    seen.add(masked_c)
                    results.append(
                        FieldValue(
                            value={
                                "card_masked": masked_c,
                                "checksum_valid": True,
                            },
                            line_id=line.line_id,
                            confidence=line.confidence,
                            status=status_from_confidence(line.confidence),
                            sensitivity="financial",
                            validators_passed=["luhn_checksum"],
                        )
                    )
        for m in _IBAN_RAW_RE.finditer(line.text):
            compact = re.sub(r"[\s_]+", "", m.group(1)).upper()
            if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", compact):
                continue
            if compact[:2] not in _IBAN_COUNTRY_LENGTHS and len(compact) < 18:
                continue
            if re.match(r"^DE\d{2}(?:ZZZ|FA)", compact) and "gläubiger" in line.text.lower():
                continue
            if compact in seen:
                continue
            seen.add(compact)
            valid = validate_iban_mod97(compact)

            # Inspect immediate surrounding lines [idx-1 .. idx+1] for matching BIC & bank name
            bic: str | None = None
            bank_name: str | None = None
            window_indices = [j for j in (idx, idx + 1, idx - 1) if 0 <= j < len(lines)]
            for j in window_indices:
                if bic is None:
                    bm = _BIC_RE.search(lines[j].text)
                    if bm:
                        bic = bm.group(1)
                    else:
                        bm_raw = re.search(
                            r"\b([A-Z]{4}DE[A-Z0-9]{2}(?:[A-Z0-9]{3})?)\b", lines[j].text
                        )
                        if bm_raw:
                            bic = bm_raw.group(1)
                if bank_name is None:
                    bank_name = _clean_bank_line(lines[j].text)

            account = BankAccountFact(
                iban=compact,
                iban_masked=mask_iban(compact),
                bic=bic,
                bank_name=bank_name,
                checksum_valid=valid,
                line_id=line.line_id,
                confidence=line.confidence,
            )
            validators = ["regex_iban", f"country_{compact[:2]}"]
            if valid:
                validators.append("iso13616_mod97")
            results.append(
                FieldValue(
                    value=account.model_dump(),
                    line_id=line.line_id,
                    confidence=line.confidence,
                    status=status_from_confidence(line.confidence, passed=valid),
                    sensitivity="financial",
                    validators_passed=validators,
                    notes=None if valid else "IBAN failed ISO 13616 mod-97 checksum verification.",
                )
            )
    return results
