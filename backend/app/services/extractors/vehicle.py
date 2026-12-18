"""Deterministic extractor for vehicle registration fields (Fabrikat, Typ, Art, Kennzeichen)."""

from __future__ import annotations

import re

from pydantic import BaseModel

from app.services.extractors.common import FieldValue, status_from_confidence
from app.services.ocr.base import OcrLine

_MAKE_RE = re.compile(
    r"\bFabrikat\s*[:#]?(?:\s*\|\s*)?\s*([A-ZÄÖÜ0-9][A-Za-zÄÖÜäöüß0-9\-\s]{1,30}?)(?=\s*\||$|\s+Fahrzeugtyp)",
    re.I,
)
_TYPE_RE = re.compile(
    r"\bFahrzeugtyp\s*[:#]?(?:\s*\|\s*)?\s*([A-Z0-9][A-Za-z0-9\-/]{1,20})(?=\s*\||$|\s+amtl\.|\s+Kennzeichen)",
    re.I,
)
_CLASS_RE = re.compile(
    r"\bFahrzeugart\s*[:#]?(?:\s*\|\s*)?\s*([^\n|]{3,60}?)(?=\s*\||$|\s+amtl\.|\s+Kennzeichen)",
    re.I,
)
_PLATE_LABEL_RE = re.compile(
    r"(?:amtl\.\s*|Kfz-)?Kennzeichen\s*[:#]?(?:\s*\|\s*)?\s*([A-ZÄÖÜ]{1,3}[\-\s][A-Z]{1,2}\s*\d{1,4})\b",
    re.I,
)


class VehicleBundle(BaseModel):
    """Structured deterministic vehicle registration attributes."""

    make: FieldValue | None = None
    vehicle_type: FieldValue | None = None
    vehicle_class: FieldValue | None = None
    plate: FieldValue | None = None


def extract_vehicle_details(
    lines: list[OcrLine],
    *,
    key_values: dict[str, str] | None = None,
) -> VehicleBundle:
    """Extract Fabrikat, Fahrzeugtyp, Fahrzeugart, and Kennzeichen safely across column splits."""
    bundle = VehicleBundle()
    kv = {k.lower(): v for k, v in (key_values or {}).items()}

    def _find_lid(needle: str) -> str | None:
        low_n = needle.lower()
        return next(
            (ln.line_id for ln in lines if low_n in ln.text.lower()),
            lines[0].line_id if lines else None,
        )

    if "fabrikat" in kv and kv["fabrikat"].strip():
        mv = kv["fabrikat"].strip()
        bundle.make = FieldValue(
            value=mv, line_id=_find_lid(mv), validators_passed=["kv_box_fabrikat"]
        )
    if (
        "fahrzeugtyp" in kv
        and kv["fahrzeugtyp"].strip()
        and not re.fullmatch(r"[A-ZÄÖÜ]{1,3}[\-\s][A-Z]{1,2}\s*\d{1,4}", kv["fahrzeugtyp"].strip())
    ):
        tv = kv["fahrzeugtyp"].strip()
        bundle.vehicle_type = FieldValue(
            value=tv, line_id=_find_lid(tv), validators_passed=["kv_box_fahrzeugtyp"]
        )
    if "fahrzeugart" in kv and kv["fahrzeugart"].strip():
        cv = kv["fahrzeugart"].strip()
        bundle.vehicle_class = FieldValue(
            value=cv, line_id=_find_lid(cv), validators_passed=["kv_box_fahrzeugart"]
        )
    for pk in ("amtl. kennzeichen", "kennzeichen", "kfz-kennzeichen"):
        p_cand = kv.get(pk, "").strip()
        if p_cand and re.search(r"[A-ZÄÖÜ]{1,3}[\-\s][A-Z]{1,2}\s*\d{1,4}", p_cand):
            pv = re.sub(r"\s+", " ", p_cand)
            bundle.plate = FieldValue(
                value=pv,
                line_id=_find_lid(pv),
                validators_passed=["kv_box_plate"],
            )
            break

    for idx, line in enumerate(lines):
        if bundle.make is None:
            mm = _MAKE_RE.search(line.text)
            if mm:
                bundle.make = FieldValue(
                    value=mm.group(1).strip(),
                    line_id=line.line_id,
                    confidence=line.confidence,
                    status=status_from_confidence(line.confidence),
                    validators_passed=["fabrikat_label"],
                )
        if bundle.vehicle_type is None:
            tm = _TYPE_RE.search(line.text)
            if tm:
                bundle.vehicle_type = FieldValue(
                    value=tm.group(1).strip(),
                    line_id=line.line_id,
                    confidence=line.confidence,
                    status=status_from_confidence(line.confidence),
                    validators_passed=["fahrzeugtyp_label"],
                )
            elif "fahrzeugtyp" in line.text.lower() and idx > 0:
                # Recover standalone uppercase code orphaned on adjacent line
                prev_cand = lines[idx - 1].text.strip()
                if re.fullmatch(r"[A-Z0-9]{2,8}", prev_cand):
                    bundle.vehicle_type = FieldValue(
                        value=prev_cand,
                        line_id=lines[idx - 1].line_id,
                        confidence=lines[idx - 1].confidence,
                        status=status_from_confidence(lines[idx - 1].confidence),
                        validators_passed=["fahrzeugtyp_orphan_recovery"],
                    )
        if bundle.vehicle_class is None:
            cm = _CLASS_RE.search(line.text)
            if cm:
                bundle.vehicle_class = FieldValue(
                    value=re.sub(r"\s+", " ", cm.group(1).strip()),
                    line_id=line.line_id,
                    confidence=line.confidence,
                    status=status_from_confidence(line.confidence),
                    validators_passed=["fahrzeugart_label"],
                )
        if bundle.plate is None:
            pm = _PLATE_LABEL_RE.search(line.text)
            if pm:
                bundle.plate = FieldValue(
                    value=re.sub(r"\s+", " ", pm.group(1).strip()),
                    line_id=line.line_id,
                    confidence=line.confidence,
                    status=status_from_confidence(line.confidence),
                    validators_passed=["kennzeichen_label"],
                )

    return bundle
