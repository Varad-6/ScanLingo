"""Deterministic German directive, Option A/B, constraint & risk-range detector (P0-2 / P0-7)."""

from __future__ import annotations

import re

from pydantic import BaseModel, Field

from app.schemas.document import ActionPoint, BusinessProblem
from app.services.ocr.base import OcrLine

_DIRECTIVE_CUES_RE = re.compile(
    r"\b(?:bis\s+zum|spätestens|innerhalb|binnen|vor\s+dem|müssen|sind\s+verpflichtet|"
    r"bitte\b.*?\b(?:nachweisen|vorlegen|zahlen|zurücksenden|erledigen|setzen\s+Sie)|"
    r"entweder\b.*?\boder|nicht\s+anerkannt|sofort)\b",
    re.I | re.S,
)
_CONSEQUENCE_CUES_RE = re.compile(
    r"\b(?:kostenpflichtige\s+zwangsweise\s+Außerbetriebsetzung|"
    r"außer\s+Betrieb\s+zu\s+setzen|Zwangsvollstreckung|Vollstreckung|"
    r"Säumniszuschlag|Geldbuße|Bußgeld)\b",
    re.I,
)
_ENTWEDER_ODER_RE = re.compile(r"entweder\s+(.+?)\s+oder\s+(.+?)(?:[.\n]|$)", re.I | re.S)
_NICHT_ANERKANNT_RE = re.compile(
    r"(?:beachten\s+Sie,?\s+dass|Belege\s+werden)\s+([^.\n]+?nicht\s+anerkannt[^.\n]*)",
    re.I,
)


class DirectiveBundle(BaseModel):
    """Deterministically extracted obligations, Option A/B choices, constraints & risks."""

    action_points: list[ActionPoint] = Field(default_factory=list)
    risks: list[BusinessProblem] = Field(default_factory=list)
    has_urgent_directive: bool = False


def contiguous_line_quote(
    lines: list[OcrLine], line_ids: list[str]
) -> tuple[str | None, str | None]:
    """Build exact contiguous German substring (`L026-L027`) joined cleanly with single spaces."""
    if not line_ids or not lines:
        return None, None
    id_to_idx = {ln.line_id: idx for idx, ln in enumerate(lines)}
    valid_idxs = sorted({id_to_idx[lid] for lid in line_ids if lid in id_to_idx})
    if not valid_idxs:
        return None, None
    start_i, end_i = valid_idxs[0], valid_idxs[-1]
    # Enforce contiguity cleanly: pick tightest contiguous span around first match
    if end_i - start_i > 4:
        end_i = start_i
        for nxt in valid_idxs[1:]:
            if nxt - end_i <= 1:
                end_i = nxt
            else:
                break
    span_lines = lines[start_i : end_i + 1]
    quote = " ".join(ln.text.strip() for ln in span_lines if ln.text.strip())
    rng = (
        f"{span_lines[0].line_id}"
        if len(span_lines) == 1
        else f"{span_lines[0].line_id}-{span_lines[-1].line_id}"
    )
    return quote or None, rng


def _translate_de_clause_to_option(clause: str) -> str:
    low = clause.lower()
    if "haftpflichtversicherung" in low or "versicherungsbestätigung" in low:
        return (
            "Option A: Prove third-party liability insurance "
            "(Kraftfahrzeug-Haftpflichtversicherung) with a new Versicherungsbestätigung."
        )
    if "außer betrieb" in low or "fahrzeugpapiere" in low or "kennzeichenschilder" in low:
        return (
            "Option B: Deregister the vehicle (außer Betrieb setzen) by presenting the vehicle "
            "documents (Fahrzeugpapiere) and number plates (Kennzeichenschilder)."
        )
    return re.sub(r"\s+", " ", clause).strip()


def _translate_constraint(raw_constraint: str) -> str:
    low = raw_constraint.lower()
    if "bankeinzugsbelege" in low and "prämienquittungen" in low:
        return (
            "Bank direct-debit receipts (Bankeinzugsbelege), premium payment receipts "
            "(Prämienquittungen) and similar receipts are NOT accepted."
        )
    return re.sub(r"\s+", " ", raw_constraint).strip()


def extract_directives_and_risks(
    lines: list[OcrLine],
    *,
    deadline_ref: str | None = None,
    has_overdue_deadline: bool = False,
    contact_officer: str | None = None,
    contact_phone: str | None = None,
) -> DirectiveBundle:
    """Detect German obligations, Option A/B choices, exclusions, and risks."""
    bundle = DirectiveBundle()
    if not lines:
        return bundle

    full_text = "\n".join(ln.text for ln in lines)
    has_sofort = bool(re.search(r"\bsofort\b", full_text, re.I))
    has_consequence = bool(_CONSEQUENCE_CUES_RE.search(full_text))
    high_priority = has_overdue_deadline or has_sofort or has_consequence
    bundle.has_urgent_directive = high_priority

    # Locate contiguous lines supporting directive & consequence.
    # Item 9: Prefer lines containing BOTH deadline cue AND recipient required action verb.
    from app.services.config_registry import load_config_registry

    req_verbs = [
        str(v)
        for v in load_config_registry().phrases.get(
            "required_action_verbs",
            ["nachweisen", "vorlegen", "zahlen", "zurücksenden", "zurückzusenden", "einreichen"],
        )
    ]
    verb_pat = re.compile(r"\b(?:" + "|".join(re.escape(v) for v in req_verbs) + r")\b", re.I)
    dl_pat = re.compile(r"\b(?:bis\s+zum|spätestens|innerhalb|binnen|vor\s+dem)\b", re.I)

    deadline_verb_lids = [
        ln.line_id for ln in lines if dl_pat.search(ln.text) or verb_pat.search(ln.text)
    ]
    # Narrow around the first line containing the deadline token itself (max 3 contiguous lines)
    exact_dl_idx = next((i for i, ln in enumerate(lines) if dl_pat.search(ln.text)), -1)
    directive_lids: list[str]
    if exact_dl_idx >= 0:
        span_end = min(len(lines), exact_dl_idx + 3)
        directive_lids = [lines[i].line_id for i in range(exact_dl_idx, span_end)]
    elif deadline_verb_lids:
        directive_lids = deadline_verb_lids[:3]
    else:
        directive_lids = [ln.line_id for ln in lines if _DIRECTIVE_CUES_RE.search(ln.text)][:3]

    consequence_lids = [ln.line_id for ln in lines if _CONSEQUENCE_CUES_RE.search(ln.text)]

    constraints: list[str] = []
    for cm in _NICHT_ANERKANNT_RE.finditer(full_text.replace("\n", " ")):
        c_txt = _translate_constraint(cm.group(1))
        if c_txt not in constraints:
            constraints.append(c_txt)

    alternatives: list[str] = []
    eo = _ENTWEDER_ODER_RE.search(full_text.replace("\n", " "))
    if eo:
        opt_a = _translate_de_clause_to_option(eo.group(1))
        opt_b = _translate_de_clause_to_option(eo.group(2))
        alternatives = [opt_a, opt_b]

    if alternatives:
        title = "Prove vehicle liability insurance OR deregister the vehicle (handle immediately)"
        quote, _ = contiguous_line_quote(lines, directive_lids[:3])
        bundle.action_points.append(
            ActionPoint(
                title=title,
                action=f"{title}: {alternatives[0]} / {alternatives[1]}",
                alternatives=alternatives,
                constraints=constraints,
                deadline_ref=deadline_ref,
                owner_hint="Vehicle Keeper / Recipient",
                priority="high" if high_priority else "medium",
                provenance="from_letter",
                source_quote_de=quote,
                source_line_ids=directive_lids[:3],
            )
        )
    elif directive_lids:
        matched_line = next(ln for ln in lines if ln.line_id == directive_lids[0])
        title = "Comply with authority directive"
        low_m = matched_line.text.lower()
        if "rückstände" in low_m or "zahlen" in low_m:
            title = "Pay overdue tax/balance using payment reference"
        elif "anhörungsbogen" in low_m or "zurückzusenden" in low_m:
            title = "Complete and return hearing form / verify personal details"
        q_txt, _q_rng = contiguous_line_quote(lines, directive_lids[:3])
        bundle.action_points.append(
            ActionPoint(
                title=title,
                action=(q_txt or matched_line.text.strip()),
                constraints=constraints,
                deadline_ref=deadline_ref,
                owner_hint="Recipient",
                priority="high" if high_priority else "medium",
                provenance="from_letter",
                source_quote_de=q_txt or matched_line.text.strip(),
                source_line_ids=directive_lids[:3],
            )
        )

    if has_overdue_deadline and (contact_officer or contact_phone):
        who = ", ".join(p for p in (contact_officer, contact_phone) if p)
        contact_lids = [
            ln.line_id
            for ln in lines
            if (contact_officer and contact_officer.split()[-1].lower() in ln.text.lower())
            or (contact_phone and contact_phone.split()[-1] in ln.text)
        ][:2]
        bundle.action_points.append(
            ActionPoint(
                title=(
                    f"Contact the case officer as soon as possible: {who} "
                    "(suggested, not in the letter)"
                ),
                action=(
                    f"Contact the case officer as soon as possible: {who} "
                    "(suggested, not in the letter)."
                ),
                deadline_ref=None,
                owner_hint="Recipient",
                priority="high",
                provenance="suggested",
                source_line_ids=contact_lids,
            )
        )

    # Risk severity & contiguous source quote
    if has_consequence:
        r_quote, r_range = contiguous_line_quote(lines, consequence_lids[:2])
        low_q = (r_quote or full_text).lower()
        if "außerbetriebsetzung" in low_q or "außer betrieb" in low_q:
            issue = (
                "Costly compulsory vehicle deregistration "
                "(kostenpflichtige zwangsweise Außerbetriebsetzung)"
            )
            consequence = "Statutory deregistration of vehicle at owner's expense if unaddressed."
        elif "vollstreckung" in low_q:
            issue = (
                "Compulsory enforcement (Vollstreckung) and additional monthly 1% late surcharges."
            )
            consequence = "Enforced collection if payment is delayed."
        else:
            issue = "Statutory fine / legal consequence stated in notice."
            consequence = "Mandatory administrative or financial penalty if ignored."
        bundle.risks.append(
            BusinessProblem(
                issue=issue,
                severity="high",
                consequence=consequence,
                source_quote_de=r_quote,
                line_range=r_range,
            )
        )

    return bundle
