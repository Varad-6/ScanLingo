"""P4 Hybrid Escalation Gates: deterministic triggers deciding when cloud escalation fires."""

from __future__ import annotations

from typing import Any

from app.services.classifier import DocumentClassification
from app.services.config_registry import load_config_registry
from app.services.extractors import DeterministicExtractionResult
from app.services.ocr.base import OCRResult


def evaluate_ocr_escalation_gates(
    *,
    ocr_result: OCRResult,
    extracted: DeterministicExtractionResult,
    classification: DocumentClassification,
    conf_threshold: float = 0.80,
) -> list[str]:
    """Return concrete escalation reasons when local OCR fails confidence/completeness gates."""
    reasons: list[str] = []
    if ocr_result.confidence < conf_threshold:
        reasons.append(
            f"ocr_confidence_below_threshold ({ocr_result.confidence:.2f} < {conf_threshold:.2f})"
        )
    if getattr(ocr_result, "handwriting_detected", False):
        reasons.append("handwriting_detected")
    if getattr(ocr_result, "orientation_unresolved", False):
        reasons.append("orientation_unresolved")

    # Check unresolved IBAN/amount checksums
    for iban_fv in extracted.ibans:
        if isinstance(iban_fv.value, dict) and not iban_fv.value.get("checksum_valid", False):
            reasons.append("iban_checksum_unresolved")
            break
    if extracted.money.late_fee_check_passed is False:
        reasons.append("amount_or_surcharge_check_unresolved")

    # Check doc_type required fields from config registry
    reg = load_config_registry()
    dt = reg.doc_types.get(classification.doc_type)
    if dt and dt.required_fields:
        missing = _find_missing_required_fields(dt.required_fields, extracted)
        if missing:
            reasons.append(f"missing_required_fields ({', '.join(missing)})")
    return reasons


def _find_missing_required_fields(
    required_fields: list[str], extracted: DeterministicExtractionResult
) -> list[str]:
    missing: list[str] = []
    for req in required_fields:
        key = req.lower()
        if key == "sender" and not (extracted.parties.sender and extracted.parties.sender.value):
            missing.append("sender")
        elif (
            key in ("due_date", "deadline")
            and not any(
                isinstance(d.value, dict) and d.value.get("is_deadline") for d in extracted.dates
            )
            or key in ("letter_date", "date")
            and not any(
                isinstance(d.value, dict) and d.value.get("role") == "letter_date"
                for d in extracted.dates
            )
            or key in ("amount_due", "total")
            and extracted.money.total_amount is None
            or key in ("bank_account", "iban")
            and not extracted.ibans
        ):
            missing.append(key)
        elif key == "payment_reference" and not (
            extracted.identifiers.payment_reference
            and extracted.identifiers.payment_reference.value
        ):
            missing.append("payment_reference")
    return missing


def evaluate_classifier_tiebreak_gate(
    classification: DocumentClassification,
    *,
    gap_threshold: float = 1.5,
) -> bool:
    """Return True if doc_type is unknown (`other`) or top-2 classifier scores are close."""
    if classification.doc_type == "other":
        return True
    if len(classification.top_candidates) >= 2:
        c1_score = float(classification.top_candidates[0][1])
        c2_score = float(classification.top_candidates[1][1])
        if (c1_score - c2_score) < gap_threshold:
            return True
    return False


def evaluate_translation_escalation_gates(
    *,
    translation_available: bool,
    translation_notices: list[str],
    ollama_offline: bool = False,
    opus_unavailable: bool = False,
) -> list[str]:
    """Escalate translation to cloud if local guards failed twice or local translators are down."""
    reasons: list[str] = []
    if not translation_available:
        reasons.append("local_translation_unavailable")
    if ollama_offline and opus_unavailable:
        reasons.append("ollama_and_opus_unavailable")
    guard_failures = sum(
        1
        for n in translation_notices
        if any(
            k in n.lower()
            for k in (
                "placeholder",
                "negation",
                "not in source",
                "guard",
                "unavailable",
                "english check",
            )
        )
    )
    if guard_failures >= 2:
        reasons.append("translation_guards_failed_twice")
    return reasons


def evaluate_analysis_escalation_gates(
    *,
    used_fallback: bool,
    verification_dropped_count: int,
    total_claims_count: int,
    has_deadlines: bool,
    action_points_count: int,
    doc_type: str,
    drop_ratio_threshold: float = 0.30,
    allow_no_action_doc_types: set[str] | None = None,
) -> list[str]:
    """Escalate analysis if JSON failed, >30% claims dropped, or actions missing."""
    reasons: list[str] = []
    if used_fallback:
        reasons.append("local_analysis_json_invalid_fallback")
    if (
        total_claims_count > 0
        and (verification_dropped_count / total_claims_count) > drop_ratio_threshold
    ):
        reasons.append("verification_dropped_over_30_percent")
    no_action_types = allow_no_action_doc_types or {"fine_closure", "marketing_spam"}
    if has_deadlines and action_points_count == 0 and doc_type not in no_action_types:
        reasons.append("deadlines_present_but_actions_empty")
    if doc_type == "other":
        reasons.append("doc_type_unknown")
    return reasons


def should_use_cloud_first(mode: str, *, cloud_allowed: bool) -> bool:
    """True when `cloud_preferred` or explicit cloud provider should execute primary stages."""
    return cloud_allowed and mode in ("cloud_preferred", "api", "openai", "anthropic", "gemini")


def should_allow_hybrid_escalation(mode: str, *, cloud_allowed: bool) -> bool:
    """True when failed local gates should escalate selectively to masked cloud."""
    return cloud_allowed and mode in ("hybrid", "auto")


def format_stage_summary_notices(records: list[dict[str, Any]]) -> list[str]:
    """Create concise notices summarizing escalated or budgeted cloud steps without secrets."""
    notes: list[str] = []
    for r in records:
        if r.get("escalated"):
            st = r.get("stage")
            eng = r.get("engine")
            rsn = r.get("escalation_reason")
            notes.append(f"Stage {st} escalated to {eng} ({rsn}).")
    return notes
