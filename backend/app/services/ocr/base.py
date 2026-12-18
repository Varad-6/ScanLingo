"""Base OCR Pydantic contracts preserving per-line polygon geometry and line IDs."""

from __future__ import annotations

from typing import Protocol

from pydantic import BaseModel, Field


class OcrLine(BaseModel):
    """Single OCR or embedded-PDF text line with polygon coordinates and confidence."""

    line_id: str
    text: str
    polygon: list[list[float]] = Field(default_factory=list)
    confidence: float = 1.0
    page: int = 1
    block_id: str | None = None


class OCRResult(BaseModel):
    """Normalized OCR extraction result including structured line geometry."""

    text: str
    confidence: float
    engine_used: str
    lines: list[OcrLine] = Field(default_factory=list)
    qr_payloads: list[str] = Field(default_factory=list)
    redacted_boxes_count: int = 0
    detected_language: str = "de"
    detected_languages_per_page: dict[int, str] = Field(default_factory=dict)
    orientation_angle: int = 0
    orientation_unresolved: bool = False
    cutoff_edges: list[str] = Field(default_factory=list)
    handwriting_detected: bool = False
    handwriting_boxes: list[list[list[float]]] = Field(default_factory=list)
    evidence_photo_present: bool = False
    photo_boxes: list[list[list[float]]] = Field(default_factory=list)
    glare_reduced: bool = False
    is_unreadable: bool = False
    warnings: list[str] = Field(default_factory=list)


class OCREngine(Protocol):
    """Protocol for pluggable German OCR engines."""

    name: str

    async def extract_text(self, file_bytes: bytes, mime_type: str) -> OCRResult:
        """Extract UTF-8 German text and line boxes from image or PDF bytes."""
        ...
