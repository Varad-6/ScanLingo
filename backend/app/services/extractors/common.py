"""Shared Stage 5 Pydantic contracts and deterministic line-matching utilities."""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.services.ocr.base import OcrLine

FieldStatus = Literal["verified", "unverified", "conflict"]
SensitivityClass = Literal["secret", "identifier", "financial", "personal", "public"]


class FieldValue(BaseModel):
    """Auditable extracted fact bound to its source OCR line and validator state."""

    value: Any
    line_id: str | None = None
    confidence: float = 1.0
    status: FieldStatus = "verified"
    sensitivity: SensitivityClass = "public"
    validators_passed: list[str] = Field(default_factory=list)
    notes: str | None = None


def match_lines(
    lines: list[OcrLine], pattern: re.Pattern[str]
) -> list[tuple[OcrLine, re.Match[str]]]:
    """Return every (line, regex match) across ordered OCR lines."""
    hits: list[tuple[OcrLine, re.Match[str]]] = []
    for line in lines:
        for match in pattern.finditer(line.text):
            hits.append((line, match))
    return hits


def status_from_confidence(conf: float, passed: bool = True) -> FieldStatus:
    """Determine verification state from validator outcome and OCR line confidence."""
    if not passed:
        return "conflict"
    return "verified" if conf >= 0.75 else "unverified"
