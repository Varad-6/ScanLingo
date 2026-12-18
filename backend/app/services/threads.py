"""P8 Optional Case Threads: group sequential letters by sender, reference & prior-letter date."""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field

from app.schemas.document import DocumentResponse

_PRIOR_LETTER_DATE_RE = re.compile(
    r"(?i)(?:unser(?:em)?\s+Schreiben\s+vom|Bezug:\s*Schreiben\s+vom|our\s+letter\s+(?:dated|of))\s+"
    r"(\d{1,2}\.\d{1,2}\.\d{2,4}|\d{4}-\d{2}-\d{2})"
)


class ThreadDocumentNode(BaseModel):
    """Single chronological entry inside a grouped correspondence escalation thread."""

    document_id: str
    filename: str
    doc_type: str
    letter_date_iso: str | None = None
    earliest_deadline_iso: str | None = None
    superseded_by_doc_id: str | None = None
    escalation_stage: str = "initial"


class CaseThread(BaseModel):
    """Grouped sequence of letters referring to the same case or prior correspondence."""

    thread_id: str
    sender: str
    reference_key: str
    documents: list[ThreadDocumentNode] = Field(default_factory=list)


def _norm_sender(sender: str | None) -> str:
    if not sender:
        return "unknown"
    return re.sub(r"[^a-z0-9]+", " ", sender.lower()).strip()[:48]


def _stage_label(doc_type: str) -> str:
    if any(k in doc_type for k in ("enforcement", "bailiff", "court_dunning")):
        return "enforcement"
    if any(k in doc_type for k in ("reminder", "debt_collection", "collection")):
        return "reminder"
    if "closure" in doc_type:
        return "closed"
    return "initial"


def build_case_threads(docs: list[DocumentResponse]) -> list[CaseThread]:
    """Group processed documents by normalized sender + reference or prior-letter date anchor."""
    groups: dict[str, list[DocumentResponse]] = {}
    for doc in docs:
        if not doc.extraction:
            continue
        parties = doc.extraction.intelligence.parties
        sender_norm = _norm_sender(parties.sender)
        refs = [re.sub(r"[^A-Za-z0-9]", "", r).upper() for r in parties.reference_numbers if r]
        ref_key = refs[0] if refs else ""
        if not ref_key:
            # Try matching explicit "our letter of <date>" back to another letter in the same sender
            m = _PRIOR_LETTER_DATE_RE.search(doc.extraction.raw_german_text)
            if m:
                ref_key = f"DATE_{m.group(1)}"
            elif parties.letter_date_iso:
                ref_key = f"SENDER_ONLY_{sender_norm}"
            else:
                ref_key = doc.id[:12]

        tkey = f"{sender_norm}::{ref_key}"
        groups.setdefault(tkey, []).append(doc)

    threads: list[CaseThread] = []
    for tkey, items in groups.items():
        if len(items) < 2 and tkey.endswith(items[0].id[:12]):
            continue
        sorted_docs = sorted(
            items,
            key=lambda d: (
                (d.extraction.intelligence.parties.letter_date_iso or "9999-99-99")
                if d.extraction is not None
                else "9999-99-99",
                d.created_at.isoformat(),
            ),
        )
        nodes: list[ThreadDocumentNode] = []
        for idx, d in enumerate(sorted_docs):
            assert d.extraction is not None
            intel = d.extraction.intelligence
            deadlines = [dl.iso_date for dl in intel.deadlines if dl.iso_date]
            superseded_by: str | None = (
                sorted_docs[-1].id if idx < len(sorted_docs) - 1 and deadlines else None
            )
            nodes.append(
                ThreadDocumentNode(
                    document_id=d.id,
                    filename=d.original_filename,
                    doc_type=intel.parties.doc_type or "other",
                    letter_date_iso=intel.parties.letter_date_iso,
                    earliest_deadline_iso=min(deadlines) if deadlines else None,
                    superseded_by_doc_id=superseded_by,
                    escalation_stage=_stage_label(intel.parties.doc_type or "other"),
                )
            )
        lead_ext = sorted_docs[0].extraction
        first_sender = (
            (lead_ext.intelligence.parties.sender or "Unknown Sender")
            if lead_ext is not None
            else "Unknown Sender"
        )
        threads.append(
            CaseThread(
                thread_id=f"thread_{abs(hash(tkey)) % 10_000_000:07d}",
                sender=first_sender,
                reference_key=tkey.split("::", 1)[-1],
                documents=nodes,
            )
        )
    return threads


def serialize_case_threads(docs: list[DocumentResponse]) -> list[dict[str, Any]]:
    """Return JSON-serializable case threads list."""
    return [t.model_dump() for t in build_case_threads(docs)]
