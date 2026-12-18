"""Deterministic urgency scorer driven by deadlines, risk triggers, and service cues."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

from app.services.classifier import DocumentClassification
from app.services.config_registry import load_config_registry
from app.services.extractors import DeterministicExtractionResult

UrgencyLevel = Literal["none", "info", "normal", "soon", "urgent", "overdue"]

_FORMAL_SERVICE_RE = re.compile(
    r"\b(?:Einschreiben|Postzustellungsurkunde|förmliche\s+Zustellung|Zustellung|Mahnbescheid|"
    r"Vollstreckungsbescheid)\b",
    re.IGNORECASE,
)
_IMMEDIATE_CUES_RE = re.compile(
    r"\b(?:letzte\s+Mahnung|Fristsetzung|sofort|unverzüglich|umgehend|fristlos)\b",
    re.IGNORECASE,
)


class UrgencyResult(BaseModel):
    """Explainable urgency tier with deterministic reasons."""

    level: UrgencyLevel
    score: int
    reasons: list[str] = Field(default_factory=list)
    overdue_banner: str | None = None


def compute_urgency(
    *,
    clean_german: str,
    extracted: DeterministicExtractionResult,
    classification: DocumentClassification,
) -> UrgencyResult:
    """Compute explainable urgency score from deadlines, consequences, service & amount size."""
    reasons: list[str] = []
    score = 0
    overdue_banner: str | None = None

    has_overdue = False
    min_remaining: int | None = None
    for d in extracted.dates:
        val = d.value
        if not isinstance(val, dict) or not val.get("is_deadline"):
            continue
        if val.get("is_overdue"):
            has_overdue = True
            d_over = val.get("days_overdue")
            raw_d = val.get("raw_text") or val.get("iso_date") or ""
            if isinstance(d_over, int):
                reasons.append(f"Deadline '{raw_d}' is {d_over} days overdue.")
                if overdue_banner is None:
                    overdue_banner = (
                        f"Deadline passed {d_over} days ago ({raw_d}). "
                        "Contact the office now; the situation may have changed."
                    )
            else:
                reasons.append(f"Deadline '{raw_d}' has already passed.")
            score += 50
        else:
            rem = val.get("days_remaining")
            if isinstance(rem, int) and (min_remaining is None or rem < min_remaining):
                min_remaining = rem

    if not has_overdue and min_remaining is not None:
        if min_remaining <= 3:
            score += 35
            reasons.append(f"Deadline expires within {min_remaining} day(s).")
        elif min_remaining <= 14:
            score += 20
            reasons.append(f"Deadline due within {min_remaining} day(s).")
        else:
            score += 5
            reasons.append(f"Future deadline in {min_remaining} day(s).")

    # Consequence keywords from registry / high-stakes cues (matched phrase only)
    reg = load_config_registry()
    low_txt = clean_german.lower()
    matched_risks: list[str] = []
    for trig in reg.risk_triggers.values():
        hit_kw = next((kw for kw in trig.keywords if kw.lower() in low_txt), None)
        if hit_kw:
            matched_risks.append(f"{trig.label_en or hit_kw} ('{hit_kw}')")
    if matched_risks:
        score += 25
        reasons.append(f"Matched consequence phrase: {matched_risks[0]}.")

    m_service = _FORMAL_SERVICE_RE.search(clean_german)
    if m_service:
        score += 20
        reasons.append(f"Matched legal service cue: '{m_service.group(0)}'.")

    m_imm = _IMMEDIATE_CUES_RE.search(clean_german)
    if m_imm:
        score += 15
        reasons.append(f"Matched immediate-action phrase: '{m_imm.group(0)}'.")

    total_amt = extracted.money.total_amount
    if total_amt is not None and total_amt >= 500.0 and extracted.money.net_direction == "pay":
        score += 10
        reasons.append(f"Significant payable balance ({total_amt:.2f} EUR).")

    # Classify tier strictly from aggregated deterministic signals
    if classification.doc_type == "fine_closure" and not has_overdue and min_remaining is None:
        return UrgencyResult(
            level="none",
            score=0,
            reasons=["Proceeding discontinued / closure notice — no action required."],
            overdue_banner=None,
        )
    if has_overdue:
        level: UrgencyLevel = "overdue"
    elif score >= 45 or (min_remaining is not None and min_remaining <= 3):
        level = "urgent"
    elif score >= 20 or (min_remaining is not None and min_remaining <= 14):
        level = "soon"
    elif classification.doc_type == "marketing_spam" or (
        extracted.money.net_direction == "receive" and not reasons
    ):
        level = "info"
        if not reasons:
            reasons.append("Informational or credit notice with no stated urgent deadline.")
    else:
        level = "normal"
        if not reasons:
            reasons.append("No immediate statutory deadline or enforcement escalation detected.")

    return UrgencyResult(
        level=level,
        score=score,
        reasons=list(dict.fromkeys(reasons)),
        overdue_banner=overdue_banner,
    )
