"""Stage 10 — Validation notices builder & German-vs-English numeric consistency audit."""

from __future__ import annotations

import re

from pydantic import BaseModel, Field

from app.services.analyzer import ResolvedAnalysisResult
from app.services.classifier import DocumentClassification
from app.services.extractors import DeterministicExtractionResult
from app.services.extractors.common import FieldValue
from app.services.ocr.base import OcrLine
from app.services.translator import TranslationResult

_NUM_RE = re.compile(r"\b\d+(?:[.,]\d+)?\b")
_LOW_CONF_LINE_RE = re.compile(r"Low OCR confidence \([^)]+\) on \[(P?\d*-?L\d+)\]", re.I)


class ValidationReport(BaseModel):
    """Unified Stage 10 validation & verification audit report."""

    numeric_audit_passed: bool
    invented_numbers_in_english: list[str] = Field(default_factory=list)
    evidence_invariant_passed: bool = True
    evidence_violations: list[str] = Field(default_factory=list)
    low_confidence_summary: str | None = None
    low_confidence_line_ids: list[str] = Field(default_factory=list)
    notices: list[str] = Field(default_factory=list)


def _norm_alnum_compact(s: str) -> str:
    return re.sub(r"[^A-Za-zÄÖÜäöüß0-9]", "", s).lower()


def verify_extraction_evidence_invariant(
    extracted: DeterministicExtractionResult,
    lines: list[OcrLine],
) -> tuple[bool, list[str]]:
    """Every extracted field must cite a source line_id matching normalized OCR text."""
    line_map = {ln.line_id: ln.text for ln in lines}
    full_compact = _norm_alnum_compact(" ".join(ln.text for ln in lines))
    violations: list[str] = []

    def _check_fv(label: str, fv: FieldValue | None) -> None:
        if fv is None:
            return
        lid = fv.line_id
        if not lid or (lid != "MARGIN" and lid not in line_map):
            violations.append(f"Field '{label}' is missing a valid source line_id ({lid}).")
            return
        if lid == "MARGIN":
            return
        src_line = line_map[lid]
        src_compact = _norm_alnum_compact(src_line)
        val = fv.value
        if isinstance(val, dict):
            probe = str(
                val.get("raw_text")
                or val.get("iban")
                or val.get("value")
                or val.get("formatted_eur")
                or ""
            )
        else:
            probe = str(val)
        if (
            not probe
            or "[opening hours unclear" in probe.lower()
            or "(possibly incomplete)" in probe.lower()
        ):
            # Strip trailing incomplete marker / formatting hints before checking digits
            probe = probe.replace("(possibly incomplete)", "").strip()
        if not probe:
            return
        # Handle phone/IBAN/date normalized variants and multi-line office composites
        p_compact = _norm_alnum_compact(probe)
        if not p_compact:
            return
        if p_compact in src_compact or p_compact in full_compact:
            return
        # Date ranges ("DD.MM.YY - DD.MM.YY") or digits (last 5 chars of phone after +49 conversion)
        digits_probe = re.sub(r"\D", "", probe)
        digits_line = re.sub(r"\D", "", src_line)
        if len(digits_probe) >= 5 and digits_probe[-5:] in digits_line:
            return
        # Multi-token field like recipient address/office: first tokens must appear in source
        words = [_norm_alnum_compact(w) for w in probe.split() if len(_norm_alnum_compact(w)) >= 4]
        if words and all(w in full_compact for w in words[:2]):
            return
        violations.append(f"Field '{label}' value '{probe}' not found in OCR text [{lid}].")

    for fname in (
        "sender",
        "office",
        "office_address",
        "recipient",
        "recipient_address",
        "contact_person",
        "opening_hours",
        "bank_account_holder",
    ):
        _check_fv(f"parties.{fname}", getattr(extracted.parties, fname))
    _check_fv("identifiers.steuernummer", extracted.identifiers.steuernummer)
    _check_fv("identifiers.steuer_id", extracted.identifiers.steuer_id)
    _check_fv("identifiers.creditor_id", extracted.identifiers.creditor_id)
    _check_fv("identifiers.payment_reference", extracted.identifiers.payment_reference)
    for idx, az in enumerate(extracted.identifiers.aktenzeichen):
        _check_fv(f"identifiers.aktenzeichen[{idx}]", az)
    for fname in ("make", "vehicle_type", "vehicle_class", "plate"):
        _check_fv(f"vehicle.{fname}", getattr(extracted.vehicle, fname))
    for idx, d in enumerate(extracted.dates):
        _check_fv(f"dates[{idx}]", d)
    for idx, ib in enumerate(extracted.ibans):
        _check_fv(f"ibans[{idx}]", ib)
    for idx, vp in enumerate(extracted.traffic_and_citations.vehicle_plates):
        _check_fv(f"vehicle_plates[{idx}]", vp)
    for idx, ct in enumerate(extracted.traffic_and_citations.citations):
        _check_fv(f"citations[{idx}]", ct)

    return (len(violations) == 0), violations


def _collect_displayed_line_ids(extracted: DeterministicExtractionResult) -> set[str]:
    lids: set[str] = set()
    for fname in (
        "sender",
        "office_address",
        "recipient",
        "contact_person",
        "opening_hours",
        "bank_account_holder",
    ):
        fv = getattr(extracted.parties, fname)
        if fv and fv.line_id:
            lids.add(fv.line_id)
    for fv in (
        extracted.identifiers.steuernummer,
        extracted.identifiers.steuer_id,
        extracted.identifiers.creditor_id,
        extracted.identifiers.payment_reference,
        *extracted.identifiers.aktenzeichen,
        extracted.vehicle.make,
        extracted.vehicle.vehicle_type,
        extracted.vehicle.vehicle_class,
        extracted.vehicle.plate,
        *extracted.dates,
        *extracted.ibans,
    ):
        if fv and fv.line_id:
            lids.add(fv.line_id)
    for lp in extracted.traffic_and_citations.labeled_phones:
        if lp.role != "unknown" and lp.line_id:
            lids.add(lp.line_id)
    return lids


def _normalize_number_variants(token: str) -> set[str]:
    """Generate German comma and English dot representations for cross-checking."""
    variants = {token}
    if "," in token:
        variants.add(token.replace(".", "").replace(",", "."))
    if "." in token:
        variants.add(token.replace(",", ""))
    if re.fullmatch(r"\d+\.\d{2}", token):
        variants.add(token.replace(".", ","))
    if re.fullmatch(r"\d+\.00", token):
        variants.add(token.split(".")[0])
    if re.fullmatch(r"\d+,00", token):
        variants.add(token.split(",")[0])
    # Also allow stripped leading zeroes e.g. '08' -> '8'
    variants.add(token.lstrip("0") or "0")
    return variants


def run_stage10_validation(
    *,
    german_text: str,
    extracted: DeterministicExtractionResult,
    classification: DocumentClassification,
    translation: TranslationResult,
    analysis: ResolvedAnalysisResult,
    layout_notices: list[str] | None = None,
    cleaner_notices: list[str] | None = None,
    lines: list[OcrLine] | None = None,
) -> ValidationReport:
    """Audit extracted facts, translation numeric integrity, and collect grouped notices."""
    de_nums: set[str] = set()
    for m in _NUM_RE.finditer(german_text):
        de_nums.update(_normalize_number_variants(m.group(0)))

    # Also allow valid merged totals/cents, normalized phone digits, and ISO dates from Stage 5
    for d in extracted.dates:
        if isinstance(d.value, dict) and d.value.get("iso_date"):
            for part in str(d.value["iso_date"]).split("-"):
                de_nums.update(_normalize_number_variants(part))
    for lp in extracted.traffic_and_citations.labeled_phones:
        for pm in _NUM_RE.finditer(lp.normalized):
            de_nums.update(_normalize_number_variants(pm.group(0)))
        for pm in _NUM_RE.finditer(lp.raw):
            de_nums.update(_normalize_number_variants(pm.group(0)))
    for mf in extracted.money.items:
        if isinstance(mf.value, dict) and mf.value.get("amount_eur") is not None:
            amt = float(mf.value["amount_eur"])
            de_nums.update(_normalize_number_variants(f"{amt:.2f}"))
            de_nums.add(str(int(amt)))
            cents_part = f"{round((amt - int(amt)) * 100):02d}"
            de_nums.add(cents_part)

    # Also mask time hh:mm into integer tokens so "07:30" matches "7:30" -> {"07", "7", "30"}
    if re.search(r"\b\d{1,2}:\d{2}\b", german_text):
        for tm in re.finditer(r"\b(\d{1,2}):(\d{2})\b", german_text):
            de_nums.update(_normalize_number_variants(tm.group(1)))
            de_nums.update(_normalize_number_variants(tm.group(2)))

    invented: list[str] = []
    if (
        translation.simple_english_text
        and "[translation unavailable]" not in translation.simple_english_text
    ):
        for m in _NUM_RE.finditer(translation.simple_english_text):
            raw_num = m.group(0)
            # Skip Section markers or single-digit list indices (1..9)
            if re.fullmatch(r"\d", raw_num):
                continue
            cand_variants = _normalize_number_variants(raw_num)
            if not (cand_variants & de_nums):
                invented.append(raw_num)

    invented_unique = list(dict.fromkeys(invented))

    # Item 11: Group low-confidence notices; keep individual notices ONLY for displayed-field lines
    displayed_lids = _collect_displayed_line_ids(extracted)
    grouped_low_lids: list[str] = []
    kept_cleaner_notices: list[str] = []
    for cn in cleaner_notices or []:
        lm = _LOW_CONF_LINE_RE.search(cn)
        if lm:
            lid = lm.group(1)
            grouped_low_lids.append(lid)
            if lid in displayed_lids:
                kept_cleaner_notices.append(cn)
        else:
            kept_cleaner_notices.append(cn)

    low_conf_summary: str | None = None
    grouped_low_lids = list(dict.fromkeys(grouped_low_lids))
    if grouped_low_lids:
        low_conf_summary = (
            f"Low OCR confidence detected on {len(grouped_low_lids)} line(s): "
            f"{', '.join(grouped_low_lids)}."
        )

    ev_ok = True
    ev_violations: list[str] = []
    if lines:
        ev_ok, ev_violations = verify_extraction_evidence_invariant(extracted, lines)

    notices: list[str] = []
    notices.extend(layout_notices or [])
    notices.extend(kept_cleaner_notices)
    notices.extend(extracted.notices)
    notices.extend(translation.notices)
    notices.extend(analysis.notices)
    for viol in ev_violations:
        notices.append(f"Evidence verification notice: {viol}")

    for d in extracted.dates:
        if isinstance(d.value, dict) and d.value.get("is_overdue"):
            notices.append(
                f"OVERDUE deadline detected: {d.value.get('raw_text')} ({d.value.get('iso_date')})."
            )

    if classification.missing_required_fields:
        notices.append(
            f"Missing checklist fields for {classification.doc_type}: "
            f"{', '.join(classification.missing_required_fields)}."
        )

    if invented_unique:
        notices.append(
            f"Numeric audit: numbers in English translation not matched verbatim in German OCR: "
            f"{', '.join(invented_unique)}."
        )

    return ValidationReport(
        numeric_audit_passed=(len(invented_unique) == 0),
        invented_numbers_in_english=invented_unique,
        evidence_invariant_passed=ev_ok,
        evidence_violations=ev_violations,
        low_confidence_summary=low_conf_summary,
        low_confidence_line_ids=grouped_low_lids,
        notices=list(dict.fromkeys(notices)),
    )
