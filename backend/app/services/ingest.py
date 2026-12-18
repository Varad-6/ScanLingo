"""Stage 0 — Document ingestion (PyMuPDF PDF text-layer/300-DPI raster & debug artifact writer)."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

import fitz
from pydantic import BaseModel, Field

from app.services.ocr.base import OcrLine

logger = logging.getLogger(__name__)

_PAGE_MARKER_RE = re.compile(
    r"\b(?:Seite|Blatt|Page)\s+0*(\d{1,3})(?:\s*(?:von|of|/)\s*0*(\d{1,3}))?\b",
    re.IGNORECASE,
)
_DE_STOPWORDS = frozenset(
    {
        "der",
        "die",
        "das",
        "und",
        "für",
        "mit",
        "von",
        "auf",
        "bitte",
        "sehr",
        "geehrte",
        "herr",
        "frau",
    }
)
_EN_STOPWORDS = frozenset(
    {"the", "and", "for", "with", "from", "please", "dear", "your", "payment", "notice", "dated"}
)


class IngestedPage(BaseModel):
    """Single ingested page containing either vector PDF text lines or 300-DPI PNG bytes."""

    page_number: int
    has_text_layer: bool
    lines: list[OcrLine] = Field(default_factory=list)
    image_bytes: bytes | None = None
    page_marker: str | None = None


class IngestResult(BaseModel):
    """Stage 0 ingestion output across all document pages."""

    mime_type: str
    pages: list[IngestedPage] = Field(default_factory=list)
    used_pdf_text_layer: bool = False
    detected_language: str = "de"
    is_unreadable: bool = False
    warnings: list[str] = Field(default_factory=list)


class DebugArtifactWriter:
    """Writes per-document intermediate artifacts under `debug_dir/<doc_id>` when DEBUG=1."""

    def __init__(self, *, enabled: bool, root_dir: Path, doc_id: str) -> None:
        self.enabled = enabled
        self.folder = (root_dir / doc_id) if enabled else None
        if self.folder is not None:
            self.folder.mkdir(parents=True, exist_ok=True)

    def save_bytes(self, filename: str, data: bytes) -> None:
        if self.folder is None:
            return
        (self.folder / filename).write_bytes(data)

    def save_text(self, filename: str, text: str) -> None:
        if self.folder is None:
            return
        (self.folder / filename).write_text(text, encoding="utf-8")

    def save_json(self, filename: str, payload: Any) -> None:
        if self.folder is None:
            return
        serialized = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
        (self.folder / filename).write_text(serialized, encoding="utf-8")


def _extract_fitz_page_lines(page: fitz.Page, page_number: int, start_idx: int) -> list[OcrLine]:
    """Extract ordered line coordinates from a digital PDF page via PyMuPDF."""
    raw_dict = page.get_text("dict")
    extracted: list[OcrLine] = []
    line_num = start_idx

    for block in raw_dict.get("blocks", []):
        if block.get("type", 0) != 0:
            continue
        for line in block.get("lines", []):
            spans_text = "".join(str(span.get("text", "")) for span in line.get("spans", []))
            clean_txt = spans_text.strip()
            if not clean_txt:
                continue
            x0, y0, x1, y1 = [float(v) for v in line.get("bbox", (0.0, 0.0, 0.0, 0.0))]
            extracted.append(
                OcrLine(
                    line_id=f"L{line_num:03d}",
                    text=clean_txt,
                    polygon=[[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
                    confidence=0.99,
                    page=page_number,
                )
            )
            line_num += 1
    return extracted


def ingest_document_bytes(
    *,
    file_bytes: bytes,
    mime_type: str,
    debug: DebugArtifactWriter | None = None,
) -> IngestResult:
    """Ingest image or PDF bytes; use PyMuPDF text-layer coordinates when present, else 300 DPI."""
    if mime_type != "application/pdf":
        return IngestResult(
            mime_type=mime_type,
            pages=[IngestedPage(page_number=1, has_text_layer=False, image_bytes=file_bytes)],
            used_pdf_text_layer=False,
        )

    pages: list[IngestedPage] = []
    warnings: list[str] = []
    next_line_idx = 1
    all_text_layer = True

    with fitz.open(stream=file_bytes, filetype="pdf") as pdf_doc:
        for idx, page in enumerate(pdf_doc, start=1):
            lines = _extract_fitz_page_lines(page, idx, next_line_idx)
            joined_len = sum(len(item.text) for item in lines)
            if joined_len >= 20:
                next_line_idx += len(lines)
                pages.append(IngestedPage(page_number=idx, has_text_layer=True, lines=lines))
            else:
                all_text_layer = False
                pix = page.get_pixmap(dpi=300, alpha=False)
                png_bytes = pix.tobytes("png")
                if debug is not None:
                    debug.save_bytes(f"stage0_page{idx}_300dpi.png", png_bytes)
                pages.append(
                    IngestedPage(page_number=idx, has_text_layer=False, image_bytes=png_bytes)
                )

    if not all_text_layer:
        warnings.append("PDF lacked full text layer; rasterized scanned pages at 300 DPI for OCR.")
    combined_txt = "\n".join(ln.text for p in pages for ln in p.lines)
    detected_lang = "de"
    is_unreadable = False
    if combined_txt.strip():
        detected_lang, is_unreadable, scope_warns = assess_text_scope_and_language(combined_txt)
        warnings.extend(scope_warns)

    logger.info(
        "Ingested PDF pages=%d text_layer=%s lang=%s",
        len(pages),
        all_text_layer,
        detected_lang,
    )
    result = IngestResult(
        mime_type=mime_type,
        pages=pages,
        used_pdf_text_layer=all_text_layer,
        detected_language=detected_lang,
        is_unreadable=is_unreadable,
        warnings=list(dict.fromkeys(warnings)),
    )
    if debug is not None:
        debug.save_json(
            "stage0_ingest.json",
            {
                "mime_type": mime_type,
                "used_pdf_text_layer": all_text_layer,
                "page_count": len(pages),
                "detected_language": detected_lang,
                "is_unreadable": is_unreadable,
                "warnings": result.warnings,
            },
        )
    return result


def detect_page_order_number(text: str) -> tuple[int, int | None] | None:
    """Parse `Seite x von y`, `Blatt n`, or `Page x of y` ordering hints from page text."""
    m = _PAGE_MARKER_RE.search(text or "")
    if not m:
        return None
    cur = int(m.group(1))
    tot = int(m.group(2)) if m.group(2) else None
    return cur, tot


def order_multipage_lines(pages_lines: list[list[OcrLine]]) -> list[OcrLine]:
    """Order multi-image batch pages by `Seite x von y` / `Blatt n` markers when present."""
    indexed: list[tuple[tuple[int, int], list[OcrLine]]] = []
    for fallback_idx, plines in enumerate(pages_lines, start=1):
        joined = "\n".join(ln.text for ln in plines)
        marker = detect_page_order_number(joined)
        sort_key = (marker[0], fallback_idx) if marker else (fallback_idx, fallback_idx)
        indexed.append((sort_key, plines))

    indexed.sort(key=lambda item: item[0])
    ordered: list[OcrLine] = []
    for final_page_num, (_sort_key, plines) in enumerate(indexed, start=1):
        for ln in plines:
            ordered.append(ln.model_copy(update={"page": final_page_num}))
    return ordered


def assess_text_scope_and_language(
    text: str,
    avg_confidence: float = 1.0,
) -> tuple[str, bool, list[str]]:
    """Detect unreadable/out-of-scope inputs and distinguish German vs non-German pages."""
    warnings: list[str] = []
    alpha_chars = sum(1 for ch in text if ch.isalpha())
    words = [
        w.strip(".,:;!?()[]{}\"'").lower()
        for w in text.split()
        if any(c.isalpha() for c in w)
    ]

    if alpha_chars < 15 or len(words) < 4 or (avg_confidence < 0.35 and alpha_chars < 40):
        warnings.append(
            "Input appears unreadable or out-of-scope (too little legible text)."
        )
        return "unknown", True, warnings

    word_set = set(words)
    de_hits = len(word_set & _DE_STOPWORDS) + sum(
        1 for ch in text if ch in "äöüßÄÖÜ"
    )
    en_hits = len(word_set & _EN_STOPWORDS)

    detected = "de"
    if en_hits > de_hits + 1:
        detected = "en"
    else:
        try:
            from langdetect import detect

            guess = str(detect(text[:1500]))
            if guess and guess != "de" and de_hits < 2:
                detected = guess
        except Exception:
            if en_hits >= 2 and de_hits == 0:
                detected = "en"

    if detected != "de":
        warnings.append(
            f"Detected non-German language ({detected}); using language-aware translation path."
        )
    return detected, False, warnings


def ingest_batch_inputs(
    files: list[tuple[bytes, str]],
    *,
    debug: DebugArtifactWriter | None = None,
) -> IngestResult:
    """Ingest a batch of images/PDFs into a unified ordered IngestResult."""
    all_pages: list[IngestedPage] = []
    all_warnings: list[str] = []
    page_counter = 1
    used_pdf_all = bool(files)

    for file_bytes, mime_type in files:
        single = ingest_document_bytes(file_bytes=file_bytes, mime_type=mime_type, debug=debug)
        if not single.used_pdf_text_layer:
            used_pdf_all = False
        all_warnings.extend(single.warnings)
        for pg in single.pages:
            joined = "\n".join(ln.text for ln in pg.lines)
            marker = detect_page_order_number(joined)
            all_pages.append(
                pg.model_copy(
                    update={
                        "page_number": page_counter,
                        "page_marker": f"Seite {marker[0]}" if marker else None,
                    }
                )
            )
            page_counter += 1

    # Re-order batch pages when embedded markers provide explicit page numbers
    if any(p.page_marker for p in all_pages):
        with_sort = []
        for idx, p in enumerate(all_pages, start=1):
            m = detect_page_order_number("\n".join(ln.text for ln in p.lines))
            key = (m[0], idx) if m else (idx, idx)
            with_sort.append((key, p))
        with_sort.sort(key=lambda item: item[0])
        all_pages = [
            p.model_copy(update={"page_number": new_idx})
            for new_idx, (_, p) in enumerate(with_sort, start=1)
        ]

    return IngestResult(
        mime_type=files[0][1] if files else "application/octet-stream",
        pages=all_pages,
        used_pdf_text_layer=used_pdf_all,
        warnings=list(dict.fromkeys(all_warnings)),
    )
