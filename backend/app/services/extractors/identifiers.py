"""Deterministic extractor for Steuernummer, Aktenzeichen, Gläubiger-ID & Verwendungszweck."""

from __future__ import annotations

import re

from pydantic import BaseModel, Field

from app.services.extractors.common import FieldValue, status_from_confidence
from app.services.ocr.base import OcrLine

_STEUER_RE = re.compile(r"\bSteuernummer\s*[:#]?\s*(\d{2,5}/\d{3,6})\b", re.IGNORECASE)
_STEUER_ID_RE = re.compile(
    r"\b(?:Steuer-?ID|Identifikationsnummer|IdNr\.?)\s*[:#]?\s*([1-9]\d{10}|\d{2}(?:\s*\d{3}){3})\b",
    re.IGNORECASE,
)
_AZ_RE = re.compile(
    r"(?:Aktenzeichen|Az\.?|Geschäftszeichen|Ihr\s+Zeichen|Unser\s+Zeichen|"
    r"(?:Our|Your)?\s*(?:file|case)\s*(?:number|no\.?|ref(?:erence)?))"
    r"[ \t]*[:#]?(?:\s*\|\s*)?[ \t]*"
    r"([A-Za-z0-9\-/\.]{2,24}(?:[ \t][A-Za-z0-9\-/\.]{1,16})?)",
    re.IGNORECASE,
)
_AZ_HEADER_RE = re.compile(
    r"^\s*(?:Aktenzeichen|Az\.?|Geschäftszeichen|Unser\s+Zeichen|"
    r"(?:Our|Your)?\s*(?:file|case)\s*(?:number|no\.?|ref(?:erence)?))\s*[:#]?\s*$",
    re.IGNORECASE,
)
_STREET_SUFFIX_RE = re.compile(r"(?:strasse|straße|str\.|weg|platz|allee|gasse|ring)\b", re.I)
_GLAUBIGER_RE = re.compile(
    r"Gläubiger-ID\s*[:#]?\s*(DE\d{2}[A-Z0-9]{10,28})",
    re.IGNORECASE,
)
_KUNDEN_RE = re.compile(
    r"(?:Kundennummer|Kunden-?Nr\.?|Kundenreferenznummer|Vertragsnummer|Vertrags-?Nr\.?)"
    r"\s*[:#]?\s*([A-Za-z0-9\-/\.]{4,32})",
    re.IGNORECASE,
)
_VERS_RE = re.compile(
    r"(?:Versicherungsnummer|Vers\.?-?Nr\.?|Mitgliedsnummer|Rentenversicherungsnummer)"
    r"\s*[:#]?\s*([A-Za-z0-9\-/\.]{4,32})",
    re.IGNORECASE,
)
_RECHNUNG_RE = re.compile(
    r"(?:Rechnungsnummer|Rechnungs-?Nr\.?|Rg\.?-?Nr\.?|Belegnummer)"
    r"\s*[:#]?\s*([A-Za-z0-9\-/\.]{3,32})",
    re.IGNORECASE,
)
_KASSEN_RE = re.compile(
    r"(?:Kassenzeichen|Buchungszeichen)\s*[:#]?\s*([A-Za-z0-9\-/\.]{4,32})", re.I
)
_MANDAT_RE = re.compile(r"Mandats(?:referenz|-?Nr\.?)\s*[:#]?\s*([A-Za-z0-9\-/\.]{4,35})", re.I)
_ZAEHLER_RE = re.compile(
    r"(?:Zählernummer|Zähler-?Nr\.?|Messlokation)\s*[:#]?\s*([A-Za-z0-9\-/\.]{4,34})", re.I
)
_BG_RE = re.compile(r"\bBG-?Nummer\s*[:#]?\s*([A-Za-z0-9\-/\.]{4,32})", re.I)
_AZR_RE = re.compile(r"\bAZR-?Nummer\s*[:#]?\s*(\d{6,14})", re.I)
_FIN_RE = re.compile(r"\b(?:FIN|Fahrgestellnummer|VIN)\s*[:#]?\s*([A-HJ-NPR-Z0-9]{17})\b", re.I)
_EVB_RE = re.compile(r"\beVB(?:-?Nummer)?\s*[:#]?\s*([A-Z0-9]{7})\b", re.I)
_KONTROLL_RE = re.compile(
    r"KontrollNr\.?\s*[:#]?\s*([A-Za-z0-9*\-/]{4,32})",
    re.IGNORECASE,
)
_GENERIC_REF_RE = re.compile(
    r"\b([A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-]{1,20}"
    r"(?:-?Nr\.?|nummer|zeichen|referenz|code)[A-Za-zÄÖÜäöüß\-]*)"
    r"\s*[:#]\s*([A-Za-z0-9\-/\.]{3,32})\b"
)
_PAY_REF_INLINE_RE = re.compile(
    r"(?:Verwendungszweck(?:\s+bei\s+Zahlung)?|(?:with\s+the\s+)?payment\s+reference)"
    r"\s*[:#]\s*([A-Za-z0-9\-/\.]{4,40})",
    re.IGNORECASE,
)
_PAY_REF_HEADER_RE = re.compile(
    r"(?:Verwendungszweck(?:\s+bei\s+Zahlung)?|(?:with\s+the\s+)?payment\s+reference)\s*[:#]?\s*$",
    re.IGNORECASE,
)


def validate_steuer_id(raw_id: str) -> bool:
    """Validate 11-digit German Steuerliche Identifikationsnummer (ELStAM mod 10/11 rule)."""
    digits = re.sub(r"\s+", "", raw_id)
    if not re.fullmatch(r"[1-9]\d{10}", digits):
        return False
    body = [int(d) for d in digits[:10]]
    counts = {d: body.count(d) for d in set(body)}
    freq_vals = sorted(counts.values())
    if not (
        (len(freq_vals) == 9 and freq_vals[-1] == 2)
        or (len(freq_vals) == 8 and freq_vals[-1] == 3)
    ):
        return False
    product = 10
    for digit in body:
        s = (digit + product) % 10
        if s == 0:
            s = 10
        product = (s * 2) % 11
    check = 11 - product
    if check == 10:
        check = 0
    return check == int(digits[10])


class IdentifiersBundle(BaseModel):
    """Structured deterministic official letter identifiers."""

    steuernummer: FieldValue | None = None
    steuer_id: FieldValue | None = None
    aktenzeichen: list[FieldValue] = Field(default_factory=list)
    creditor_id: FieldValue | None = None
    payment_reference: FieldValue | None = None
    customer_numbers: list[FieldValue] = Field(default_factory=list)
    control_numbers: list[FieldValue] = Field(default_factory=list)
    invoice_number: FieldValue | None = None
    kassenzeichen: FieldValue | None = None
    mandatsreferenz: FieldValue | None = None
    insurance_number: FieldValue | None = None
    meter_number: FieldValue | None = None
    bg_number: FieldValue | None = None
    azr_number: FieldValue | None = None
    vin_fin: FieldValue | None = None
    evb_number: FieldValue | None = None
    other_references: list[FieldValue] = Field(default_factory=list)


def extract_identifiers(
    lines: list[OcrLine],
    margin_metadata: list[str] | None = None,
) -> IdentifiersBundle:
    """Extract tax numbers, case IDs, creditor IDs, payment references, and control numbers."""
    bundle = IdentifiersBundle()
    seen_az: set[str] = set()
    seen_cust: set[str] = set()
    seen_ctrl: set[str] = set()

    for idx, line in enumerate(lines):
        if bundle.steuernummer is None:
            sm = _STEUER_RE.search(line.text)
            if sm:
                bundle.steuernummer = FieldValue(
                    value=sm.group(1).strip(),
                    line_id=line.line_id,
                    confidence=line.confidence,
                    status=status_from_confidence(line.confidence),
                    validators_passed=["steuernummer_pattern"],
                )

        for am in _AZ_RE.finditer(line.text):
            val = am.group(1).strip()
            if (
                val not in seen_az
                and val.lower() not in ("bei", "zahlung", "number", "reference")
                and not _STREET_SUFFIX_RE.search(line.text[: am.start(1) + 4])
                and not _STREET_SUFFIX_RE.search(val)
            ):
                seen_az.add(val)
                bundle.aktenzeichen.append(
                    FieldValue(
                        value=val,
                        line_id=line.line_id,
                        confidence=line.confidence,
                        status=status_from_confidence(line.confidence),
                        validators_passed=["aktenzeichen_label"],
                    )
                )
        if _AZ_HEADER_RE.search(line.text) and idx + 1 < len(lines):
            nxt_az = lines[idx + 1]
            tok_az = re.match(r"^\s*([A-Za-z0-9][A-Za-z0-9\-/\.]{2,28})\b", nxt_az.text)
            if tok_az:
                val = tok_az.group(1).strip()
                if val not in seen_az and not _STREET_SUFFIX_RE.search(nxt_az.text):
                    seen_az.add(val)
                    bundle.aktenzeichen.append(
                        FieldValue(
                            value=val,
                            line_id=nxt_az.line_id,
                            confidence=nxt_az.confidence,
                            status=status_from_confidence(nxt_az.confidence),
                            validators_passed=["aktenzeichen_next_line"],
                        )
                    )

        if bundle.creditor_id is None:
            gm = _GLAUBIGER_RE.search(line.text)
            if gm:
                bundle.creditor_id = FieldValue(
                    value=gm.group(1).strip().upper(),
                    line_id=line.line_id,
                    confidence=line.confidence,
                    status=status_from_confidence(line.confidence),
                    validators_passed=["creditor_id_de_pattern"],
                )

        if bundle.payment_reference is None:
            pm = _PAY_REF_INLINE_RE.search(line.text)
            if pm:
                bundle.payment_reference = FieldValue(
                    value=pm.group(1).strip(),
                    line_id=line.line_id,
                    confidence=line.confidence,
                    status=status_from_confidence(line.confidence),
                    validators_passed=["verwendungszweck_inline"],
                )
            elif _PAY_REF_HEADER_RE.search(line.text) and idx + 1 < len(lines):
                nxt = lines[idx + 1]
                tok_m = re.match(r"^\s*([A-Za-z0-9\-/\.]{4,40})\b", nxt.text)
                if tok_m:
                    bundle.payment_reference = FieldValue(
                        value=tok_m.group(1).strip(),
                        line_id=nxt.line_id,
                        confidence=nxt.confidence,
                        status=status_from_confidence(nxt.confidence),
                        validators_passed=["verwendungszweck_next_line"],
                    )

        for cm in _KUNDEN_RE.finditer(line.text):
            cval = cm.group(1).strip()
            if cval not in seen_cust:
                seen_cust.add(cval)
                bundle.customer_numbers.append(
                    FieldValue(
                        value=cval,
                        line_id=line.line_id,
                        confidence=line.confidence,
                        status=status_from_confidence(line.confidence),
                        validators_passed=["customer_number_label"],
                    )
                )

        for km in _KONTROLL_RE.finditer(line.text):
            kval = km.group(1).strip()
            if kval not in seen_ctrl:
                seen_ctrl.add(kval)
                bundle.control_numbers.append(
                    FieldValue(
                        value=kval,
                        line_id=line.line_id,
                        confidence=line.confidence,
                        status=status_from_confidence(line.confidence),
                        validators_passed=["control_number_label"],
                    )
                )

        if bundle.steuer_id is None:
            sid_m = _STEUER_ID_RE.search(line.text)
            if sid_m:
                raw_sid = re.sub(r"\s+", "", sid_m.group(1))
                sid_ok = validate_steuer_id(raw_sid)
                bundle.steuer_id = FieldValue(
                    value=raw_sid,
                    line_id=line.line_id,
                    confidence=line.confidence,
                    status=status_from_confidence(line.confidence, passed=sid_ok),
                    sensitivity="identifier",
                    validators_passed=["steuer_id_checksum"] if sid_ok else ["steuer_id_regex"],
                    notes=None if sid_ok else "Steuer-ID failed ELStAM 11-digit checksum.",
                )

        single_specs: tuple[tuple[str, re.Pattern[str], str, str], ...] = (
            ("invoice_number", _RECHNUNG_RE, "invoice_label", "public"),
            ("kassenzeichen", _KASSEN_RE, "kassenzeichen_label", "public"),
            ("mandatsreferenz", _MANDAT_RE, "mandatsreferenz_label", "identifier"),
            ("insurance_number", _VERS_RE, "insurance_number_label", "identifier"),
            ("meter_number", _ZAEHLER_RE, "meter_number_label", "identifier"),
            ("bg_number", _BG_RE, "bg_number_label", "identifier"),
            ("azr_number", _AZR_RE, "azr_number_label", "identifier"),
            ("vin_fin", _FIN_RE, "fin_vin_17", "identifier"),
            ("evb_number", _EVB_RE, "evb_7char", "public"),
        )
        for attr, pat, vtag, sens in single_specs:
            if getattr(bundle, attr) is None:
                m_spec = pat.search(line.text)
                if m_spec:
                    setattr(
                        bundle,
                        attr,
                        FieldValue(
                            value=m_spec.group(1).strip(),
                            line_id=line.line_id,
                            confidence=line.confidence,
                            status=status_from_confidence(line.confidence),
                            sensitivity=sens,
                            validators_passed=[vtag],
                        ),
                    )

        for gm in _GENERIC_REF_RE.finditer(line.text):
            lbl, rval = gm.group(1).strip(), gm.group(2).strip()
            known_vals = {
                str(bundle.steuernummer.value) if bundle.steuernummer else "",
                *(str(x.value) for x in bundle.aktenzeichen),
                *(str(x.value) for x in bundle.customer_numbers),
                *(str(x.value) for x in bundle.control_numbers),
            }
            if rval not in known_vals and len(rval) >= 3:
                bundle.other_references.append(
                    FieldValue(
                        value={"label": lbl, "value": rval},
                        line_id=line.line_id,
                        confidence=line.confidence,
                        status=status_from_confidence(line.confidence),
                        validators_passed=["generic_label_reference"],
                    )
                )

    for meta_line in margin_metadata or []:
        for km in _KONTROLL_RE.finditer(meta_line):
            kval = km.group(1).strip()
            if kval not in seen_ctrl:
                seen_ctrl.add(kval)
                bundle.control_numbers.append(
                    FieldValue(
                        value=kval,
                        line_id="MARGIN",
                        confidence=0.9,
                        status="verified",
                        validators_passed=["control_number_margin"],
                    )
                )
    return bundle
