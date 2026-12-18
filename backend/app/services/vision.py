"""P3 Vision Policy: strict opt-in masked-crop transcription + validator gate (`model-read`)."""

from __future__ import annotations

import base64
import json
import logging
import re
from typing import Any

import cv2
import numpy as np
from pydantic import BaseModel, Field

from app.services.extractors.iban_bank import validate_iban_mod97
from app.services.glossary import load_versioned_prompt
from app.services.llm.base import LLMProvider, call_llm_provider
from app.services.ocr.base import OcrLine

logger = logging.getLogger(__name__)


class VisionCropTranscript(BaseModel):
    """Structured transcription returned by vision model for one masked crop."""

    transcribed_text: str = ""
    has_handwriting: bool = False
    illegible_spans: list[str] = Field(default_factory=list)


class VisionCropPayload(BaseModel):
    """Prepared anonymized JPEG crop ready for strict opt-in vision transcription."""

    line_id: str
    reason: str
    jpeg_bytes: bytes
    thumbnail_b64: str
    is_full_page: bool = False


class VisionPolicyOutcome(BaseModel):
    """Aggregated P3 vision escalation output after validator gating."""

    crops_sent: int = 0
    requires_full_page_confirmation: bool = False
    full_page_preview_b64: str | None = None
    transcriptions: dict[str, VisionCropTranscript] = Field(default_factory=dict)
    validated_iban_repairs: list[str] = Field(default_factory=list)
    validated_date_repairs: list[str] = Field(default_factory=list)
    validated_amount_repairs: list[str] = Field(default_factory=list)
    thumbnails_b64: list[str] = Field(default_factory=list)
    notices: list[str] = Field(default_factory=list)


def _strip_exif_and_mask_regions(
    img_bgr: np.ndarray[Any, Any],
    *,
    mask_boxes: list[list[list[float]]],
    crop_box: list[list[float]] | None = None,
    pad: int = 16,
) -> tuple[bytes, str]:
    """Blur sensitive photo/QR regions, optionally crop, strip EXIF via fresh encode, + thumb."""
    working = img_bgr.copy()
    h, w = working.shape[:2]

    # Blur any person photos, faces, or QR/barcode regions before anything leaves the device
    for poly in mask_boxes:
        if not poly:
            continue
        xs = [int(max(0, min(w - 1, pt[0]))) for pt in poly]
        ys = [int(max(0, min(h - 1, pt[1]))) for pt in poly]
        x1, x2 = min(xs), max(xs)
        y1, y2 = min(ys), max(ys)
        if x2 > x1 + 4 and y2 > y1 + 4:
            roi = working[y1:y2, x1:x2]
            working[y1:y2, x1:x2] = cv2.GaussianBlur(roi, (51, 51), 30)

    if crop_box:
        xs = [int(pt[0]) for pt in crop_box]
        ys = [int(pt[1]) for pt in crop_box]
        x1 = max(0, min(xs) - pad)
        y1 = max(0, min(ys) - pad)
        x2 = min(w, max(xs) + pad)
        y2 = min(h, max(ys) + pad)
        if x2 > x1 + 8 and y2 > y1 + 8:
            working = working[y1:y2, x1:x2]

    ok, enc = cv2.imencode(".jpg", working, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
    jpeg_bytes = enc.tobytes() if ok else b""

    # Generate small UI thumbnail for the "What was sent" viewer
    th_h, th_w = working.shape[:2]
    scale = min(1.0, 260.0 / max(1, max(th_h, th_w)))
    if scale < 1.0:
        thumb = cv2.resize(working, (max(1, int(th_w * scale)), max(1, int(th_h * scale))))
    else:
        thumb = working
    ok_th, enc_th = cv2.imencode(".jpg", thumb, [int(cv2.IMWRITE_JPEG_QUALITY), 72])
    thumb_b64 = base64.b64encode(enc_th.tobytes()).decode("ascii") if ok_th else ""
    return jpeg_bytes, thumb_b64


def select_and_mask_vision_crops(
    image_bytes: bytes,
    *,
    lines: list[OcrLine],
    sensitive_mask_boxes: list[list[list[float]]] | None = None,
    handwriting_boxes: list[list[list[float]]] | None = None,
    conf_threshold: float = 0.80,
    max_crops: int = 6,
    allow_full_page: bool = False,
) -> tuple[list[VisionCropPayload], str | None]:
    """Select ONLY failed/handwritten/checksum regions as masked EXIF-stripped crops."""
    arr = np.frombuffer(image_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        return [], None

    masks = list(sensitive_mask_boxes or [])
    crops: list[VisionCropPayload] = []
    seen_ids: set[str] = set()

    # 1. Explicit low-confidence lines & table/amount/IBAN suspect lines
    for line in lines:
        if len(crops) >= max_crops:
            break
        if not line.polygon:
            continue
        low_conf = line.confidence < conf_threshold
        suspect_bank_amt = bool(
            re.search(r"\b(?:IBAN|BIC|EUR|€|Betrag|Summe|DE\d{2})\b", line.text, re.I)
            and line.confidence < 0.92
        )
        if not (low_conf or suspect_bank_amt):
            continue
        reason = "low_confidence" if low_conf else "financial_checksum_verify"
        jb, tb = _strip_exif_and_mask_regions(img, mask_boxes=masks, crop_box=line.polygon)
        if jb:
            crops.append(
                VisionCropPayload(
                    line_id=line.line_id,
                    reason=reason,
                    jpeg_bytes=jb,
                    thumbnail_b64=tb,
                )
            )
            seen_ids.add(line.line_id)

    # 2. Explicit handwriting zone crops if not already captured
    for idx, hw_poly in enumerate(handwriting_boxes or [], start=1):
        if len(crops) >= max_crops:
            break
        lid = f"HW_{idx}"
        if lid in seen_ids or not hw_poly:
            continue
        jb, tb = _strip_exif_and_mask_regions(img, mask_boxes=masks, crop_box=hw_poly)
        if jb:
            crops.append(
                VisionCropPayload(
                    line_id=lid,
                    reason="handwriting_zone",
                    jpeg_bytes=jb,
                    thumbnail_b64=tb,
                )
            )

    # 3. Full-page fallback ONLY when no narrow crops exist; require explicit full-page opt-in
    full_preview_b64: str | None = None
    if not crops:
        jb_full, tb_full = _strip_exif_and_mask_regions(img, mask_boxes=masks, crop_box=None)
        full_preview_b64 = tb_full
        if allow_full_page and jb_full:
            crops.append(
                VisionCropPayload(
                    line_id="FULL_PAGE",
                    reason="full_page_handwriting_confirmed",
                    jpeg_bytes=jb_full,
                    thumbnail_b64=tb_full,
                    is_full_page=True,
                )
            )
    return crops, full_preview_b64


async def run_masked_crop_vision_escalation(
    *,
    image_bytes: bytes,
    lines: list[OcrLine],
    provider: LLMProvider,
    sensitive_mask_boxes: list[list[list[float]]] | None = None,
    handwriting_boxes: list[list[list[float]]] | None = None,
    existing_valid_ibans: set[str] | None = None,
    conf_threshold: float = 0.80,
    max_crops: int = 6,
    allow_full_page: bool = False,
    prompts_dir: Any = None,
) -> VisionPolicyOutcome:
    """Run vision transcription on masked crops, validating any recovered field strictly."""
    crops, full_preview = select_and_mask_vision_crops(
        image_bytes,
        lines=lines,
        sensitive_mask_boxes=sensitive_mask_boxes,
        handwriting_boxes=handwriting_boxes,
        conf_threshold=conf_threshold,
        max_crops=max_crops,
        allow_full_page=allow_full_page,
    )
    if not crops and full_preview:
        return VisionPolicyOutcome(
            requires_full_page_confirmation=True,
            full_page_preview_b64=full_preview,
            notices=[
                "No failed crops found; full-page vision send needs confirmation."
            ],
        )

    prompt_info = load_versioned_prompt(
        "cloud_vision_crop_v1.md",
        str(prompts_dir) if prompts_dir else "",
    )
    prompt_txt = prompt_info.body
    p_ver = prompt_info.version
    schema = VisionCropTranscript.model_json_schema()
    outcome = VisionPolicyOutcome(
        thumbnails_b64=[c.thumbnail_b64 for c in crops if c.thumbnail_b64],
    )
    valid_existing = existing_valid_ibans or set()
    iban_pat = re.compile(r"\bDE\d{2}(?:\s*\d{4}){4}\s*\d{2}\b", re.I)
    date_pat = re.compile(r"\b\d{1,2}\.\d{1,2}\.\d{4}\b")
    amt_pat = re.compile(r"\b\d{1,3}(?:\.\d{3})*,\d{2}\s*(?:EUR|€)\b")

    for crop in crops:
        try:
            comp = await call_llm_provider(
                provider,
                messages=[
                    {"role": "system", "content": prompt_txt},
                    {
                        "role": "user",
                        "content": (
                            f"Transcribe image crop {crop.line_id} (reason={crop.reason}). "
                            "Mark illegible characters as [?]."
                        ),
                    },
                ],
                schema=schema,
                images=[crop.jpeg_bytes],
                stage=f"vision_crop:{crop.line_id}",
                prompt_version=p_ver,
                escalated=True,
                escalation_reason=crop.reason,
                num_predict=512,
            )
            parsed = VisionCropTranscript.model_validate(json.loads(comp.content))
            outcome.transcriptions[crop.line_id] = parsed
            outcome.crops_sent += 1

            txt = parsed.transcribed_text
            for m in iban_pat.finditer(txt):
                compact = re.sub(r"\s+", "", m.group(0)).upper()
                if compact not in valid_existing and validate_iban_mod97(compact):
                    outcome.validated_iban_repairs.append(compact)
                    outcome.notices.append(
                        f"Vision crop {crop.line_id} recovered mod-97 validated IBAN (model-read)."
                    )
            for m in date_pat.finditer(txt):
                outcome.validated_date_repairs.append(m.group(0))
            for m in amt_pat.finditer(txt):
                outcome.validated_amount_repairs.append(m.group(0))
        except Exception as exc:
            logger.warning("Vision crop %s failed cleanly: %s", crop.line_id, exc)
            outcome.notices.append(f"Vision crop {crop.line_id} skipped: {exc}")

    return outcome
