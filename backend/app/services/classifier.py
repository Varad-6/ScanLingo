"""Stage 6 — Registry-driven multi-label German official document classifier."""

from __future__ import annotations

import logging
from typing import Any

from pydantic import BaseModel, Field

from app.services.config_registry import DocTypeConfig, load_config_registry
from app.services.extractors import DeterministicExtractionResult
from app.services.llm.base import LLMProvider

logger = logging.getLogger(__name__)

DocumentCategory = str


class DocumentClassification(BaseModel):
    """Classified document type with top-3 candidates, multi-label & registry checklist."""

    doc_type: str
    doc_label: str = ""
    secondary_types: list[str] = Field(default_factory=list)
    confidence: float
    top_candidates: list[tuple[str, float]] = Field(default_factory=list)
    score_breakdown: dict[str, list[str]] = Field(default_factory=dict)
    matched_rules: list[str] = Field(default_factory=list)
    required_fields_present: dict[str, bool] = Field(default_factory=dict)
    missing_required_fields: list[str] = Field(default_factory=list)
    consult_hint: str = ""
    prompt_addendum: str
    informational_guidance: str
    used_llm_tiebreak: bool = False


def _evaluate_required_field(field_key: str, extracted: DeterministicExtractionResult) -> bool:
    """Evaluate a generic schema field requirement against deterministic extractions."""
    dates_dicts = [d.value for d in extracted.dates if isinstance(d.value, dict)]
    checks: dict[str, bool] = {
        "sender": extracted.parties.sender is not None,
        "recipient": extracted.parties.recipient is not None,
        "contact_person": extracted.parties.contact_person is not None,
        "steuernummer": extracted.identifiers.steuernummer is not None,
        "steuer_id": extracted.identifiers.steuer_id is not None,
        "aktenzeichen": bool(extracted.identifiers.aktenzeichen),
        "customer_numbers": bool(extracted.identifiers.customer_numbers),
        "invoice_number": extracted.identifiers.invoice_number is not None,
        "kassenzeichen": extracted.identifiers.kassenzeichen is not None,
        "insurance_number": extracted.identifiers.insurance_number is not None,
        "meter_number": extracted.identifiers.meter_number is not None,
        "bg_number": extracted.identifiers.bg_number is not None,
        "azr_number": extracted.identifiers.azr_number is not None,
        "payment_reference": extracted.identifiers.payment_reference is not None,
        "iban": bool(extracted.ibans),
        "vehicle_plate": bool(extracted.traffic_and_citations.vehicle_plates),
        "vehicle_make_and_type": (
            extracted.vehicle.make is not None and extracted.vehicle.vehicle_type is not None
        ),
        "offence_date_or_time": any(d.get("role") == "offence_date" for d in dates_dicts),
        "letter_date": any(d.get("role") == "letter_date" for d in dates_dicts),
        "statement_date": any(d.get("role") == "statement_date" for d in dates_dicts),
        "period": any(d.get("role") == "period" for d in dates_dicts),
        "compliance_deadline": any(bool(d.get("is_deadline")) for d in dates_dicts),
        "payment_due": any(d.get("role") == "payment_due" for d in dates_dicts),
        "due_date": any(bool(d.get("is_deadline")) for d in dates_dicts),
        "payment_due_or_relative_deadline": any(
            bool(d.get("is_deadline")) for d in dates_dicts
        ),
        "return_deadline": any(bool(d.get("is_deadline")) for d in dates_dicts),
        "response_deadline": any(bool(d.get("is_deadline")) for d in dates_dicts),
        "objection_deadline": any(bool(d.get("is_deadline")) for d in dates_dicts),
        "appointment": any(d.get("role") == "appointment" for d in dates_dicts),
        "validity": any(d.get("role") == "validity" for d in dates_dicts),
        "effective_date": any(d.get("role") == "effective_date" for d in dates_dicts),
        "amount": bool(extracted.money.items),
        "amount_due": extracted.money.total_amount is not None or bool(extracted.money.items),
        "total_amount": extracted.money.total_amount is not None,
        "tax_amount_and_total": (
            extracted.money.tax_amount is not None and extracted.money.total_amount is not None
        ),
        "speed_limit_and_measured": (
            extracted.traffic_and_citations.speed_limit_kmh is not None
            and extracted.traffic_and_citations.speed_measured_kmh is not None
        ),
        "legal_basis_citations": bool(extracted.traffic_and_citations.citations),
        "evidence": extracted.traffic_and_citations.evidence is not None,
        "portal_login": bool(
            extracted.traffic_and_citations.portals
            and extracted.traffic_and_citations.portals[0].login
        ),
    }
    return checks.get(field_key, False)


def _score_doc_types(
    german_text: str,
    extracted: DeterministicExtractionResult,
) -> tuple[list[tuple[str, float, list[str]]], dict[str, DocTypeConfig]]:
    reg = load_config_registry()
    low = german_text.lower()
    scores: list[tuple[str, float, list[str]]] = []

    for doc_id, cfg in reg.doc_types.items():
        if doc_id == "other":
            continue
        score = 0.0
        hits: list[str] = []
        for pos in cfg.match.any:
            if pos.term.lower() in low:
                score += pos.w
                hits.append(f"+{pos.term} ({pos.w:+.1f})")
        for neg in cfg.match.none:
            if neg.term.lower() in low:
                score += neg.w
                hits.append(f"-{neg.term} ({neg.w:+.1f})")

        # Generic structural entity boosts (zero instance literals)
        if doc_id in ("tax_reminder", "tax_assessment") and extracted.identifiers.steuernummer:
            score += 1.5
            hits.append("+entity:steuernummer (+1.5)")
        if doc_id == "fine_hearing" and extracted.traffic_and_citations.speed_measured_kmh:
            score += 2.0
            hits.append("+entity:speed_measured (+2.0)")
        if (
            doc_id == "vehicle_registration"
            and extracted.vehicle.make
            and extracted.traffic_and_citations.vehicle_plates
        ):
            score += 2.5
            hits.append("+entity:vehicle_make_plate (+2.5)")
        if doc_id == "jobcenter_notice" and extracted.identifiers.bg_number:
            score += 2.0
            hits.append("+entity:bg_number (+2.0)")
        if doc_id == "utility_bill" and extracted.identifiers.meter_number:
            score += 2.0
            hits.append("+entity:meter_number (+2.0)")

        if score > 0:
            scores.append((doc_id, round(score, 2), hits))

    scores.sort(key=lambda item: (-item[1], item[0]))
    return scores, reg.doc_types


def _assemble_classification(
    chosen_id: str,
    scores: list[tuple[str, float, list[str]]],
    doc_map: dict[str, DocTypeConfig],
    extracted: DeterministicExtractionResult,
    *,
    used_tiebreak: bool = False,
) -> DocumentClassification:
    reg = load_config_registry()
    cfg = doc_map.get(chosen_id) or doc_map.get("other")
    if cfg is None:
        cfg = DocTypeConfig(id="other", label="Official letter")

    top_candidates = [(dt, sc) for dt, sc, _ in scores[:3]]
    breakdown = {dt: hits for dt, _sc, hits in scores[:5]}
    best_score = next((sc for dt, sc, _ in scores if dt == chosen_id), 0.0)
    matched_rules = next((hits for dt, _sc, hits in scores if dt == chosen_id), [])

    secondary: list[str] = []
    if chosen_id != "other" and best_score >= 4.0:
        for dt, sc, _ in scores[1:4]:
            if dt != chosen_id and sc >= 4.0 and sc >= best_score * 0.55:
                secondary.append(dt)

    checklist = {
        field_key: _evaluate_required_field(field_key, extracted)
        for field_key in cfg.required_fields
    }
    missing = [field for field, ok in checklist.items() if not ok]

    guidance = cfg.guidance or "Review sender details, reference numbers, and any stated deadlines."
    addendum = cfg.llm_focus or (
        "Extract sender, recipient, key dates, amounts, and primary requested action."
    )
    consult_txt = reg.consult_hints.get(cfg.consult_hint, reg.consult_hints.get("none", ""))
    conf = min(0.99, 0.50 + (0.04 * best_score)) if best_score > 0 else 0.40

    logger.debug("classifier top=%s breakdown=%s", top_candidates, breakdown)
    return DocumentClassification(
        doc_type=cfg.id,
        doc_label=cfg.label,
        secondary_types=secondary,
        confidence=round(conf, 2),
        top_candidates=top_candidates,
        score_breakdown=breakdown,
        matched_rules=matched_rules,
        required_fields_present=checklist,
        missing_required_fields=missing,
        consult_hint=consult_txt,
        prompt_addendum=addendum,
        informational_guidance=guidance,
        used_llm_tiebreak=used_tiebreak,
    )


def classify_document(
    german_text: str,
    extracted: DeterministicExtractionResult,
) -> DocumentClassification:
    """Classify German correspondence from the `/config/doc_types/*.yaml` registry."""
    scores, doc_map = _score_doc_types(german_text, extracted)
    best_id = scores[0][0] if scores and scores[0][1] >= 2.0 else "other"
    return _assemble_classification(best_id, scores, doc_map, extracted)


async def classify_document_with_tiebreak(
    german_text: str,
    extracted: DeterministicExtractionResult,
    *,
    provider: LLMProvider | None = None,
) -> DocumentClassification:
    """Run rule classification with optional few-shot LLM tiebreak for narrow top-2 gaps."""
    scores, doc_map = _score_doc_types(german_text, extracted)
    best_id = scores[0][0] if scores and scores[0][1] >= 2.0 else "other"
    used_tb = False

    ambiguous = (
        provider is not None
        and len(scores) >= 2
        and (scores[0][1] < 4.5 or (scores[0][1] - scores[1][1]) <= 1.5)
    )
    if ambiguous and provider is not None:
        cands = [dt for dt, _sc, _ in scores[:3]] + ["other"]
        cand_desc = "\n".join(
            f"- {cid}: {doc_map[cid].label if cid in doc_map else 'Other'}" for cid in cands
        )
        schema: dict[str, Any] = {
            "type": "object",
            "properties": {"doc_type": {"type": "string", "enum": cands}},
            "required": ["doc_type"],
        }
        try:
            resp = await provider.generate(
                messages=[
                    {
                        "role": "system",
                        "content": "Choose the single best matching German letter doc_type id.",
                    },
                    {
                        "role": "user",
                        "content": f"Candidates:\n{cand_desc}\n\nExcerpt:\n{german_text[:1200]}",
                    },
                ],
                schema=schema,
                temperature=0.0,
            )
            import json

            picked = str(json.loads(resp.content).get("doc_type", "")).strip()
            if picked in doc_map:
                best_id = picked
                used_tb = True
        except Exception as exc:
            logger.debug("LLM classifier tiebreak skipped: %s", exc)

    return _assemble_classification(best_id, scores, doc_map, extracted, used_tiebreak=used_tb)
