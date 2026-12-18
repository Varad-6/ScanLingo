"""Stage 2 — Process-isolated PaddleOCR adapter with retry & Tesseract fallback."""

from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import tempfile
from pathlib import Path

from app.services.ocr.base import OcrLine, OCRResult
from app.services.ocr.tesseract_ocr import TesseractOCREngine
from app.services.preprocessor import preprocess_image_bytes

logger = logging.getLogger(__name__)
_WORKER_SCRIPT = Path(__file__).resolve().with_name("paddle_worker.py")


def _bbox_from_poly(poly: list[list[float]]) -> tuple[float, float, float, float] | None:
    if not poly:
        return None
    xs = [float(p[0]) for p in poly if len(p) >= 2]
    ys = [float(p[1]) for p in poly if len(p) >= 2]
    if not xs or not ys:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def _rect_iou(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    ix0, iy0 = max(ax0, bx0), max(ay0, by0)
    ix1, iy1 = min(ax1, bx1), min(ay1, by1)
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    area_a = max(1.0, (ax1 - ax0) * (ay1 - ay0))
    area_b = max(1.0, (bx1 - bx0) * (by1 - by0))
    return inter / max(1.0, area_a + area_b - inter)


def merge_ocr_lines_by_iou(
    lines_a: list[OcrLine],
    lines_b: list[OcrLine],
    *,
    iou_threshold: float = 0.35,
    scale_b_x: float = 1.0,
    scale_b_y: float = 1.0,
) -> list[OcrLine]:
    """Merge two OCR variants line-by-line by bbox IoU, keeping higher-confidence lines."""
    if not lines_b:
        return list(lines_a)
    if not lines_a:
        return list(lines_b)

    inv_x = 1.0 / scale_b_x if scale_b_x > 0 else 1.0
    inv_y = 1.0 / scale_b_y if scale_b_y > 0 else 1.0
    norm_b: list[OcrLine] = []
    for ln in lines_b:
        if ln.polygon and (abs(inv_x - 1.0) > 0.02 or abs(inv_y - 1.0) > 0.02):
            scaled_poly = [[round(p[0] * inv_x, 1), round(p[1] * inv_y, 1)] for p in ln.polygon]
            norm_b.append(ln.model_copy(update={"polygon": scaled_poly}))
        else:
            norm_b.append(ln)

    b_boxes = [_bbox_from_poly(ln.polygon) for ln in norm_b]
    used_b: set[int] = set()
    merged: list[OcrLine] = []

    for ln_a in lines_a:
        box_a = _bbox_from_poly(ln_a.polygon)
        best_j = -1
        best_iou = 0.0
        if box_a is not None:
            for j, box_b in enumerate(b_boxes):
                if j in used_b or box_b is None or norm_b[j].page != ln_a.page:
                    continue
                iou = _rect_iou(box_a, box_b)
                if iou >= iou_threshold and iou > best_iou:
                    best_iou = iou
                    best_j = j
        if best_j >= 0:
            used_b.add(best_j)
            ln_b = norm_b[best_j]
            alnum_a = sum(1 for c in ln_a.text if c.isalnum())
            alnum_b = sum(1 for c in ln_b.text if c.isalnum())
            if ln_b.confidence > ln_a.confidence + 0.01 or (
                abs(ln_b.confidence - ln_a.confidence) <= 0.01 and alnum_b > alnum_a
            ):
                merged.append(ln_b.model_copy(update={"line_id": ln_a.line_id}))
            else:
                merged.append(ln_a)
        else:
            merged.append(ln_a)

    for j, ln_b in enumerate(norm_b):
        if j in used_b:
            continue
        if ln_b.confidence >= 0.55 and sum(1 for c in ln_b.text if c.isalnum()) >= 3:
            merged.append(ln_b.model_copy(update={"line_id": f"M{len(merged) + 1:03d}"}))
    return merged


def _crop_reocr_info_and_headers(
    png_bytes: bytes, lines: list[OcrLine]
) -> tuple[list[OcrLine], int]:
    """Run 2.5x crop + Tesseract deu re-OCR on weak info-block and small header lines."""
    if not lines or not TesseractOCREngine.is_available():
        return lines, 0
    boxes = [_bbox_from_poly(ln.polygon) for ln in lines]
    valid_boxes = [b for b in boxes if b is not None]
    if not valid_boxes:
        return lines, 0
    max_x = max(b[2] for b in valid_boxes)
    max_y = max(b[3] for b in valid_boxes)
    heights = sorted(max(4.0, b[3] - b[1]) for b in valid_boxes)
    median_h = heights[len(heights) // 2]

    try:
        import io
        import re as _re

        import pytesseract
        from PIL import Image

        with Image.open(io.BytesIO(png_bytes)) as img:
            w, h = img.size
            updated: list[OcrLine] = []
            improved = 0
            for ln, box in zip(lines, boxes, strict=False):
                if box is None or ln.confidence >= 0.88:
                    updated.append(ln)
                    continue
                x0, y0, x1, y1 = box
                in_info_block = y0 <= max_y * 0.44 and x0 >= max_x * 0.40
                is_small_header = y0 <= max_y * 0.30 and (y1 - y0) <= median_h * 0.90
                if not (in_info_block or is_small_header):
                    updated.append(ln)
                    continue
                pad_x = max(12, int((x1 - x0) * 0.12))
                pad_y = max(8, int((y1 - y0) * 0.35))
                crop = img.crop(
                    (
                        max(0, int(x0) - pad_x),
                        max(0, int(y0) - pad_y),
                        min(w, int(x1) + pad_x),
                        min(h, int(y1) + pad_y),
                    )
                )
                up = crop.resize((max(1, int(crop.width * 2.5)), max(1, int(crop.height * 2.5))))
                tess_txt = _re.sub(
                    r"\s+", " ", pytesseract.image_to_string(up, lang="deu", config="--psm 6")
                ).strip()
                if tess_txt and sum(1 for c in tess_txt if c.isalnum()) >= sum(
                    1 for c in ln.text if c.isalnum()
                ):
                    improved += 1
                    updated.append(
                        ln.model_copy(
                            update={
                                "text": tess_txt,
                                "confidence": round(max(ln.confidence, 0.86), 3),
                            }
                        )
                    )
                else:
                    updated.append(ln)
            return updated, improved
    except Exception:
        return lines, 0


class PaddleOCREngine:
    """Runs PaddleOCR in an isolated Python 3.12 process so RAM is freed right after OCR."""

    name = "paddleocr"

    def __init__(
        self,
        *,
        python_executable: Path,
        lang: str = "de",
        enable_orientation: bool = True,
        enable_unwarping: bool = False,
        max_edge_px: int = 2400,
        retry_threshold: float = 0.80,
    ) -> None:
        self._python_exe = python_executable
        self._lang = lang
        self._orientation = enable_orientation
        self._unwarping = enable_unwarping
        self._max_edge_px = max_edge_px
        self._retry_threshold = retry_threshold

    def is_available(self) -> bool:
        """Return True when the dedicated PaddleOCR worker Python interpreter exists."""
        return self._python_exe.is_file() and _WORKER_SCRIPT.is_file()

    def _run_subprocess(self, png_bytes: bytes) -> tuple[list[OcrLine], str]:
        with tempfile.TemporaryDirectory() as tmpdir:
            img_path = Path(tmpdir) / "page.png"
            img_path.write_bytes(png_bytes)
            cmd = [
                str(self._python_exe),
                str(_WORKER_SCRIPT),
                str(img_path),
                self._lang,
                "1" if self._orientation else "0",
                "1" if self._unwarping else "0",
            ]
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=180,
                check=False,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"PaddleOCR worker failed: {proc.stderr.strip()[-400:]}")
            stdout_lines = [ln for ln in proc.stdout.splitlines() if ln.strip().startswith("{")]
            if not stdout_lines:
                raise RuntimeError(f"PaddleOCR worker produced invalid stdout: {proc.stdout[:200]}")
            data = json.loads(stdout_lines[-1])
            ver = str(data.get("version", "ppocr"))
            raw_lines = data.get("lines", [])
            parsed: list[OcrLine] = []
            for idx, item in enumerate(raw_lines, start=1):
                parsed.append(
                    OcrLine(
                        line_id=f"P{idx:03d}",
                        text=str(item.get("text", "")).strip(),
                        polygon=item.get("polygon", []),
                        confidence=float(item.get("confidence", 0.0)),
                    )
                )
            return parsed, ver

    async def extract_text(self, file_bytes: bytes, mime_type: str) -> OCRResult:
        """Merge two preprocessing variants by IoU and crop-rescue weak header/info lines."""
        if not self.is_available():
            raise RuntimeError(f"PaddleOCR Python worker not found at {self._python_exe}.")

        prep_std = await asyncio.to_thread(
            preprocess_image_bytes, file_bytes, max_edge_px=self._max_edge_px, variant="standard"
        )
        lines_std, ver = await asyncio.to_thread(self._run_subprocess, prep_std.png_bytes)
        conf_std = sum(ln.confidence for ln in lines_std) / len(lines_std) if lines_std else 0.0

        warnings: list[str] = []
        prep_retry = await asyncio.to_thread(
            preprocess_image_bytes, file_bytes, max_edge_px=self._max_edge_px, variant="retry"
        )
        lines_retry, _ver_retry = await asyncio.to_thread(
            self._run_subprocess, prep_retry.png_bytes
        )
        scale_x = prep_retry.width / max(1, prep_std.width)
        scale_y = prep_retry.height / max(1, prep_std.height)
        best_lines = merge_ocr_lines_by_iou(
            lines_std, lines_retry, scale_b_x=scale_x, scale_b_y=scale_y
        )
        best_lines, crop_rescued = await asyncio.to_thread(
            _crop_reocr_info_and_headers, prep_std.png_bytes, best_lines
        )
        if crop_rescued > 0:
            warnings.append(
                f"Targeted 2.5x Tesseract crop re-OCR refined {crop_rescued} header/info line(s)."
            )
        best_conf = (
            sum(ln.confidence for ln in best_lines) / len(best_lines) if best_lines else conf_std
        )
        best_prep = prep_std
        if lines_retry:
            warnings.append(
                f"Merged standard ({len(lines_std)} lines) + retry ({len(lines_retry)} lines) "
                f"by IoU (mean conf {best_conf:.2f})."
            )

        # Optional Tesseract fallback when overall OCR remained weak and CLI exists
        if best_conf < 0.65 and TesseractOCREngine.is_available():
            tess = TesseractOCREngine(max_edge_px=self._max_edge_px)
            tess_res = await tess.extract_text(best_prep.png_bytes, "image/png")
            if tess_res.text and not best_lines:
                best_lines = [
                    OcrLine(line_id=f"T{i:03d}", text=t, confidence=0.80)
                    for i, t in enumerate(tess_res.text.splitlines(), 1)
                    if t.strip()
                ]
                best_conf = 0.80
                warnings.append("Used Tesseract fallback due to very low PaddleOCR confidence.")

        if best_prep.redacted_boxes_count > 0:
            warnings.append(
                f"Detected and masked {best_prep.redacted_boxes_count} black redaction box(es)."
            )

        return OCRResult(
            text="\n".join(ln.text for ln in best_lines).strip(),
            confidence=round(best_conf, 3),
            engine_used=f"paddleocr:{ver}",
            lines=best_lines,
            qr_payloads=best_prep.qr_payloads,
            redacted_boxes_count=best_prep.redacted_boxes_count,
            warnings=warnings,
        )
