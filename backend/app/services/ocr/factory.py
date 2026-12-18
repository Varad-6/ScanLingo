"""OCR engine factory routing Stage 0 ingest, Stage 2 PaddleOCR, and fallbacks."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from app.config import Settings
from app.services.ingest import (
    DebugArtifactWriter,
    IngestedPage,
    assess_text_scope_and_language,
    detect_page_order_number,
    ingest_batch_inputs,
    ingest_document_bytes,
)
from app.services.ocr.base import OcrLine, OCRResult
from app.services.ocr.german_ocr_vlm import GermanOCRVLMEngine
from app.services.ocr.paddle_ocr import PaddleOCREngine
from app.services.ocr.pdf_extractor import extract_pdf_text
from app.services.ocr.tesseract_ocr import TesseractOCREngine
from app.services.preprocessor import preprocess_image_bytes, rotate_image_quadrant

logger = logging.getLogger(__name__)
RapidOCRCallable = Callable[[bytes], tuple[list[Any] | None, Any]]
_RAPID_SINGLETON: RapidOCRCallable | None = None
_OCR_HASH_CACHE: dict[str, OCRResult] = {}


def _get_rapidocr() -> RapidOCRCallable | None:
    global _RAPID_SINGLETON
    if _RAPID_SINGLETON is not None:
        return _RAPID_SINGLETON
    try:
        from rapidocr_onnxruntime import RapidOCR

        _RAPID_SINGLETON = cast(RapidOCRCallable, RapidOCR())
        return _RAPID_SINGLETON
    except ImportError:
        return None


def _resolve_paddle_python(settings: Settings) -> Path:
    cfg = settings.paddle_python_path
    if cfg.is_file():
        return cfg
    backend_root = Path(__file__).resolve().parents[3]
    cand = backend_root / ".venv312" / "Scripts" / "python.exe"
    return cand


async def _run_ocr_backend_once(
    *,
    image_bytes: bytes,
    mime_type: str,
    settings: Settings,
    mode: str,
) -> OCRResult:
    """Run primary configured OCR backend once on a rasterized page."""
    paddle_py = _resolve_paddle_python(settings)
    paddle_engine = PaddleOCREngine(
        python_executable=paddle_py,
        lang=settings.paddle_lang,
        enable_orientation=settings.paddle_enable_orientation,
        enable_unwarping=settings.paddle_enable_unwarping,
        max_edge_px=settings.image_max_edge_px,
        retry_threshold=settings.ocr_retry_conf_threshold,
    )

    if mode == "paddleocr" or (mode == "auto" and paddle_engine.is_available()):
        try:
            return await paddle_engine.extract_text(image_bytes, mime_type)
        except Exception as exc:
            if mode == "paddleocr":
                raise RuntimeError(f"PaddleOCR failed: {exc}") from exc
            logger.warning("PaddleOCR unavailable/failed in auto mode (%s); trying fallback.", exc)

    if mode in ("auto", "tesseract") and TesseractOCREngine.is_available():
        tess = TesseractOCREngine(
            lang=settings.tesseract_lang, max_edge_px=settings.image_max_edge_px
        )
        return await tess.extract_text(image_bytes, mime_type)

    if mode in ("auto", "rapidocr"):
        rapid = _get_rapidocr()
        if rapid is not None:
            prep = preprocess_image_bytes(image_bytes, max_edge_px=settings.image_max_edge_px)
            raw_boxes, _ = await asyncio.to_thread(rapid, prep.png_bytes)
            if raw_boxes:
                lines: list[OcrLine] = []
                for idx, item in enumerate(raw_boxes, start=1):
                    if len(item) >= 2:
                        pts = [[float(p[0]), float(p[1])] for p in item[0]] if item[0] else []
                        conf = float(item[2]) if len(item) >= 3 else 0.85
                        lines.append(
                            OcrLine(
                                line_id=f"R{idx:03d}",
                                text=str(item[1]),
                                polygon=pts,
                                confidence=round(conf, 4),
                            )
                        )
                avg_conf = sum(ln.confidence for ln in lines) / len(lines) if lines else 0.8
                return OCRResult(
                    text="\n".join(ln.text for ln in lines).strip(),
                    confidence=round(avg_conf, 3),
                    engine_used="rapidocr_fallback",
                    lines=lines,
                    qr_payloads=prep.qr_payloads,
                    redacted_boxes_count=prep.redacted_boxes_count,
                )
        if mode == "rapidocr":
            raise RuntimeError("rapidocr-onnxruntime is not installed in this environment.")

    if mode in ("auto", "german_ocr_vlm"):
        vlm = GermanOCRVLMEngine(
            base_url=settings.ollama_base_url,
            model=settings.ollama_vlm_model,
            keep_alive=settings.ollama_keep_alive,
            timeout_seconds=settings.ollama_timeout_seconds,
            max_edge_px=settings.image_max_edge_px,
        )
        return await vlm.extract_text(image_bytes, mime_type)

    raise RuntimeError(f"Requested OCR engine '{mode}' is not available.")


async def _run_single_raster_ocr(
    *,
    image_bytes: bytes,
    mime_type: str,
    settings: Settings,
    mode: str,
) -> OCRResult:
    """Run raster OCR + 4-way orientation fallback + P5 clutter/glare/photo/handwriting metadata."""
    prep_meta = preprocess_image_bytes(image_bytes, max_edge_px=settings.image_max_edge_px)
    best = await _run_ocr_backend_once(
        image_bytes=image_bytes, mime_type=mime_type, settings=settings, mode=mode
    )
    best_angle = 0
    orientation_unresolved = False

    # 4-way rotation fallback when confidence is poor or text yield is tiny
    if best.confidence < 0.72 or len(best.text.split()) < 4:
        candidates: list[tuple[float, int, OCRResult]] = [
            (best.confidence + min(0.2, len(best.text.split()) * 0.01), 0, best)
        ]
        for angle in (90, 180, 270):
            try:
                rot_bytes = rotate_image_quadrant(image_bytes, angle)
                rot_res = await _run_ocr_backend_once(
                    image_bytes=rot_bytes, mime_type="image/png", settings=settings, mode=mode
                )
                score = rot_res.confidence + min(0.2, len(rot_res.text.split()) * 0.01)
                candidates.append((score, angle, rot_res))
            except Exception:
                continue
        candidates.sort(key=lambda item: item[0], reverse=True)
        _, best_angle, best = candidates[0]
        if best.confidence < 0.60:
            orientation_unresolved = True

    warns = list(best.warnings)
    for edge in prep_meta.cutoff_edges:
        warns.append(f"page cut off at {edge} edge")
    if prep_meta.evidence_photo_present:
        warns.append("evidence photo present (excluded from OCR and blurred)")
    if prep_meta.handwriting_detected:
        warns.append(
            "Handwriting detected — cursive regions marked [handwritten - not reliably read]."
        )
    if best_angle != 0:
        warns.append(f"Auto-rotated rotated scan by {best_angle} deg for optimal reading.")

    return best.model_copy(
        update={
            "orientation_angle": best_angle,
            "orientation_unresolved": orientation_unresolved,
            "cutoff_edges": prep_meta.cutoff_edges,
            "handwriting_detected": prep_meta.handwriting_detected,
            "handwriting_boxes": prep_meta.handwriting_boxes,
            "evidence_photo_present": prep_meta.evidence_photo_present,
            "photo_boxes": prep_meta.photo_boxes,
            "glare_reduced": prep_meta.glare_reduced,
            "qr_payloads": list(dict.fromkeys([*best.qr_payloads, *prep_meta.qr_payloads])),
            "warnings": list(dict.fromkeys(warns)),
        }
    )


async def run_ocr(
    *,
    file_bytes: bytes,
    mime_type: str,
    settings: Settings,
    engine_override: str | None = None,
    debug: DebugArtifactWriter | None = None,
) -> OCRResult:
    """Execute Stage 0 ingest -> Stage 1-2 OCR (cached by file SHA-256 + engine mode)."""
    mode = engine_override or settings.ocr_engine

    if mode == "mock":
        mock_text = (
            "Finanzamt Berlin\n"
            "Datum: 15.12.2026\n"
            "Aktenzeichen: 12/345/67890\n"
            "Betreff: Erinnerung zur Abgabe der Umsatzsteuererklärung 2025\n"
            "Bitte reichen Sie die fehlenden Belege bis zum 31.12.2026 ein.\n"
            "Bei Fristversäumnis wird ein Verspätungszuschlag von 250,00 EUR festgesetzt."
        )
        lines = [
            OcrLine(line_id=f"L{i:03d}", text=ln, confidence=0.99)
            for i, ln in enumerate(mock_text.splitlines(), 1)
        ]
        return OCRResult(text=mock_text, confidence=0.99, engine_used="mock", lines=lines)

    file_hash = hashlib.sha256(file_bytes).hexdigest()
    cache_key = f"{file_hash}:{mode}"
    if cache_key in _OCR_HASH_CACHE:
        logger.info("Using cached OCR result for sha256=%s", file_hash[:12])
        return _OCR_HASH_CACHE[cache_key]

    ingest = ingest_document_bytes(file_bytes=file_bytes, mime_type=mime_type, debug=debug)
    if ingest.used_pdf_text_layer:
        all_lines = [ln for p in ingest.pages for ln in p.lines]
        result = OCRResult(
            text="\n".join(ln.text for ln in all_lines),
            confidence=0.99,
            engine_used="pymupdf_text_layer",
            lines=all_lines,
            warnings=ingest.warnings,
        )
        _OCR_HASH_CACHE[cache_key] = result
        return result

    all_page_lines: list[OcrLine] = []
    all_warnings: list[str] = list(ingest.warnings)
    all_qrs: list[str] = []
    redactions = 0
    engines: list[str] = []
    confs: list[float] = []
    angles: list[int] = []
    orientation_unresolved = False
    cutoff_edges: list[str] = []
    hw_detected = False
    hw_boxes: list[list[list[float]]] = []
    photo_present = False
    photo_boxes: list[list[list[float]]] = []
    glare_reduced = False
    langs_per_page: dict[int, str] = {}

    for page in ingest.pages:
        if page.has_text_layer and page.lines:
            all_page_lines.extend(page.lines)
            confs.append(0.99)
            engines.append("pymupdf")
            pg_lang, _, _ = assess_text_scope_and_language(
                "\n".join(ln.text for ln in page.lines), avg_confidence=0.99
            )
            langs_per_page[page.page_number] = pg_lang
            continue
        if page.image_bytes is None:
            continue
        try:
            res = await _run_single_raster_ocr(
                image_bytes=page.image_bytes,
                mime_type="image/png" if mime_type == "application/pdf" else mime_type,
                settings=settings,
                mode=mode,
            )
            for ln in res.lines:
                all_page_lines.append(ln.model_copy(update={"page": page.page_number}))
            pg_lang, _, _ = assess_text_scope_and_language(
                "\n".join(ln.text for ln in res.lines), avg_confidence=res.confidence
            )
            langs_per_page[page.page_number] = pg_lang
            all_warnings.extend(res.warnings)
            all_qrs.extend(res.qr_payloads)
            redactions += res.redacted_boxes_count
            engines.append(res.engine_used)
            confs.append(res.confidence)
            angles.append(res.orientation_angle)
            orientation_unresolved = orientation_unresolved or res.orientation_unresolved
            cutoff_edges.extend(res.cutoff_edges)
            hw_detected = hw_detected or res.handwriting_detected
            hw_boxes.extend(res.handwriting_boxes)
            photo_present = photo_present or res.evidence_photo_present
            photo_boxes.extend(res.photo_boxes)
            glare_reduced = glare_reduced or res.glare_reduced
        except Exception:
            if mime_type == "application/pdf":
                pdf_fb = extract_pdf_text(file_bytes)
                if pdf_fb.text:
                    return pdf_fb
            raise

    avg_conf = round(sum(confs) / len(confs), 3) if confs else 0.0
    combined_text = "\n".join(ln.text for ln in all_page_lines).strip()
    det_lang, is_unreadable, scope_warns = assess_text_scope_and_language(
        combined_text, avg_confidence=avg_conf
    )
    all_warnings.extend(scope_warns)

    result = OCRResult(
        text=combined_text,
        confidence=avg_conf,
        engine_used="+".join(dict.fromkeys(engines)) or mode,
        lines=all_page_lines,
        qr_payloads=list(dict.fromkeys(all_qrs)),
        redacted_boxes_count=redactions,
        detected_language=det_lang,
        detected_languages_per_page=langs_per_page,
        orientation_angle=angles[0] if angles else 0,
        orientation_unresolved=orientation_unresolved,
        cutoff_edges=list(dict.fromkeys(cutoff_edges)),
        handwriting_detected=hw_detected,
        handwriting_boxes=hw_boxes[:8],
        evidence_photo_present=photo_present,
        photo_boxes=photo_boxes[:8],
        glare_reduced=glare_reduced,
        is_unreadable=is_unreadable,
        warnings=list(dict.fromkeys(all_warnings)),
    )
    if debug is not None:
        debug.save_json("stage2_ocr.json", result.model_dump())
    _OCR_HASH_CACHE[cache_key] = result
    return result


async def run_batch_ocr(
    *,
    files: list[tuple[bytes, str]],
    settings: Settings,
    engine_override: str | None = None,
    debug: DebugArtifactWriter | None = None,
) -> OCRResult:
    """Run OCR across a multi-image/PDF batch, ordering pages by `Seite x von y` / `Blatt n`."""
    if not files:
        return OCRResult(text="", confidence=0.0, engine_used="none", is_unreadable=True)
    if len(files) == 1:
        return await run_ocr(
            file_bytes=files[0][0],
            mime_type=files[0][1],
            settings=settings,
            engine_override=engine_override,
            debug=debug,
        )

    mode = engine_override or settings.ocr_engine
    ingest = ingest_batch_inputs(files, debug=debug)
    page_results: list[
        tuple[IngestedPage, list[OcrLine], str, float, list[str], list[str], int]
    ] = []

    for page in ingest.pages:
        if page.has_text_layer and page.lines:
            page_results.append((page, page.lines, "pymupdf", 0.99, [], [], 0))
            continue
        if page.image_bytes is None:
            continue
        pg_mime = (
            "image/png"
            if ingest.mime_type == "application/pdf"
            else (page.page_marker or "image/jpeg")
        )
        if pg_mime not in ("image/png", "image/jpeg", "image/webp"):
            pg_mime = "image/png"
        res = await _run_single_raster_ocr(
            image_bytes=page.image_bytes,
            mime_type=pg_mime,
            settings=settings,
            mode=mode,
        )
        page_results.append(
            (
                page,
                res.lines,
                res.engine_used,
                res.confidence,
                res.warnings,
                res.qr_payloads,
                res.redacted_boxes_count,
            )
        )

    # Order rasterized pages by explicit Seite/Blatt page number when OCR finds them
    ordered_entries: list[
        tuple[tuple[int, int], list[OcrLine], str, float, list[str], list[str], int]
    ] = []
    for idx, (_pg, plines, eng, conf, warns, qrs, red) in enumerate(page_results, start=1):
        marker = detect_page_order_number("\n".join(ln.text for ln in plines))
        sort_key = (marker[0], idx) if marker else (idx, idx)
        ordered_entries.append((sort_key, plines, eng, conf, warns, qrs, red))
    ordered_entries.sort(key=lambda item: item[0])

    all_lines: list[OcrLine] = []
    engines: list[str] = []
    confs: list[float] = []
    all_warns: list[str] = list(ingest.warnings)
    all_qrs: list[str] = []
    total_red = 0
    for final_page_idx, (_, plines, eng, conf, warns, qrs, red) in enumerate(
        ordered_entries, start=1
    ):
        for ln in plines:
            all_lines.append(ln.model_copy(update={"page": final_page_idx}))
        engines.append(eng)
        confs.append(conf)
        all_warns.extend(warns)
        all_qrs.extend(qrs)
        total_red += red

    avg_conf = round(sum(confs) / len(confs), 3) if confs else 0.0
    combined_text = "\n".join(ln.text for ln in all_lines).strip()
    det_lang, is_unreadable, scope_warns = assess_text_scope_and_language(
        combined_text, avg_confidence=avg_conf
    )
    all_warns.extend(scope_warns)

    return OCRResult(
        text=combined_text,
        confidence=avg_conf,
        engine_used="+".join(dict.fromkeys(engines)) or mode,
        lines=all_lines,
        qr_payloads=list(dict.fromkeys(all_qrs)),
        redacted_boxes_count=total_red,
        detected_language=det_lang,
        is_unreadable=is_unreadable,
        warnings=list(dict.fromkeys(all_warns)),
    )
