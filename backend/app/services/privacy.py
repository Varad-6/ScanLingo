"""Unified sensitive-value masking and PII leakage auditing across all exports and logs."""

from __future__ import annotations

import re

_IBAN_ANY_RE = re.compile(
    r"\b([A-Z]{2})[\s_]*(\d{2})(?:[\s_]*([A-Z0-9]{4})){1,6}[\s_]*([A-Z0-9]{2,4})\b"
)
_PIN_LABELED_RE = re.compile(r"(\bPIN\s*[:#]\s*)([A-Za-z0-9]{4,16})\b", re.IGNORECASE)
_STEUER_ID_LABELED_RE = re.compile(
    r"(\b(?:Steuer-?ID|Identifikationsnummer|IdNr\.?)\s*[:#]\s*)([1-9]\d{10})\b",
    re.IGNORECASE,
)
_DOB_LABELED_RE = re.compile(
    r"(\b(?:Geboren\s+am|Geburtsdatum|geb\.)\s*[:#]?\s*)(\d{1,2}\.\d{1,2}\.(\d{4}))\b",
    re.IGNORECASE,
)


def mask_iban_inline(raw_iban: str) -> str:
    """Mask middle characters of any IBAN consistently."""
    compact = re.sub(r"[\s_]+", "", raw_iban).upper()
    if len(compact) <= 8:
        return compact
    return f"{compact[:4]} **** **** {compact[-4:]}"


def mask_sensitive_text(text: str, *, include_sensitive: bool = False) -> str:
    """Mask IBANs, labeled PINs, 11-digit Steuer-IDs, and DOBs consistently across outputs."""
    if include_sensitive or not text:
        return text

    out = _IBAN_ANY_RE.sub(
        lambda m: (
            m.group(0)
            if (
                len(re.sub(r"[\s_]+", "", m.group(0))) < 15
                or re.match(r"^DE\d{2}(?:ZZZ|FA)", re.sub(r"[\s_]+", "", m.group(0)).upper())
            )
            else mask_iban_inline(m.group(0))
        ),
        text,
    )
    out = _PIN_LABELED_RE.sub(
        lambda m: f"{m.group(1)}{'*' * max(2, len(m.group(2)) - 2)}{m.group(2)[-2:]}",
        out,
    )
    out = _STEUER_ID_LABELED_RE.sub(
        lambda m: f"{m.group(1)}{'*' * 7}{m.group(2)[-4:]}",
        out,
    )
    out = _DOB_LABELED_RE.sub(
        lambda m: f"{m.group(1)}**.**.{m.group(3)}",
        out,
    )
    return out


def scan_pii_leakage(text: str) -> list[str]:
    """Return list of unmasked sensitive patterns detected inside rendered output/logs."""
    leaks: list[str] = []
    if not text:
        return leaks

    for m in _IBAN_ANY_RE.finditer(text):
        compact = re.sub(r"[\s_]+", "", m.group(0)).upper()
        if (
            "*" not in m.group(0)
            and len(compact) >= 18
            and not re.match(r"^DE\d{2}(?:ZZZ|FA)", compact)
        ):
            leaks.append(f"unmasked_iban:{compact[:4]}...")
    for m in _PIN_LABELED_RE.finditer(text):
        if "*" not in m.group(2):
            leaks.append("unmasked_pin")
    for m in _STEUER_ID_LABELED_RE.finditer(text):
        if "*" not in m.group(2):
            leaks.append("unmasked_steuer_id")
    return leaks
