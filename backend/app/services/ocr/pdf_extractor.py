"""PDF text extraction using pypdf (and PyMuPDF when installed)."""

from __future__ import annotations

import io

from pypdf import PdfReader

from app.services.ocr.base import OCRResult


def extract_pdf_text(pdf_bytes: bytes) -> OCRResult:
    """Extract embedded UTF-8 text from digital PDFs."""
    warnings: list[str] = []
    reader = PdfReader(io.BytesIO(pdf_bytes))
    pages_text: list[str] = []
    for idx, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        if text:
            pages_text.append(f"--- Seite {idx} ---\n{text}")

    joined = "\n\n".join(pages_text).strip()
    if not joined:
        warnings.append("PDF has no embedded text layer (scanned PDF); optical OCR is required.")
        return OCRResult(text="", confidence=0.0, engine_used="pypdf", warnings=warnings)

    return OCRResult(text=joined, confidence=0.98, engine_used="pypdf", warnings=warnings)
