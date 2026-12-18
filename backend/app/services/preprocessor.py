"""Stage 1 — OpenCV image preprocessing for skewed/shadowed German phone photos."""

from __future__ import annotations

import io
import logging
from typing import Any, Literal

from PIL import Image, ImageEnhance, ImageOps
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


class PreprocessedImage(BaseModel):
    """Normalized image ready for OCR inference alongside detected metadata."""

    png_bytes: bytes
    width: int
    height: int
    used_opencv: bool
    perspective_warped: bool = False
    deskew_angle_deg: float = 0.0
    upscale_factor: float = 1.0
    shadow_removed: bool = False
    glare_reduced: bool = False
    cutoff_edges: list[str] = Field(default_factory=list)
    photo_boxes: list[list[list[float]]] = Field(default_factory=list)
    handwriting_boxes: list[list[list[float]]] = Field(default_factory=list)
    evidence_photo_present: bool = False
    handwriting_detected: bool = False
    variant: Literal["standard", "retry"] = "standard"
    qr_payloads: list[str] = Field(default_factory=list)
    redacted_boxes_count: int = 0


def rotate_image_quadrant(raw_bytes: bytes, angle_deg: int) -> bytes:
    """Losslessly rotate an uploaded image by 0, 90, 180, or 270 degrees clockwise."""
    clean_angle = angle_deg % 360
    if clean_angle == 0:
        return raw_bytes
    with Image.open(io.BytesIO(raw_bytes)) as img:
        oriented = ImageOps.exif_transpose(img).convert("RGB")
        # Pillow rotate() is counter-clockwise
        rotated = oriented.rotate(-clean_angle, expand=True)
        buf = io.BytesIO()
        rotated.save(buf, format="PNG")
        return buf.getvalue()


def _reduce_specular_glare(cv2: Any, np: Any, image_rgb: Any) -> tuple[Any, bool]:
    """Dampen plastic-sleeve glare highlights while keeping underlying dark ink sharp."""
    hsv = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2HSV)
    s_ch = hsv[:, :, 1]
    v_ch = hsv[:, :, 2]
    glare_mask = ((v_ch > 242) & (s_ch < 22)).astype("uint8") * 255
    area_ratio = float(np.count_nonzero(glare_mask)) / float(max(1, glare_mask.size))
    if area_ratio < 0.015 or area_ratio > 0.65:
        return image_rgb, False
    # Gentle morphological close + median blend only across bright glare regions
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
    glare_mask = cv2.morphologyEx(glare_mask, cv2.MORPH_CLOSE, kernel)
    inpainted = cv2.inpaint(image_rgb, glare_mask, 3, cv2.INPAINT_TELEA)
    blended = np.where(glare_mask[:, :, None] > 0, inpainted, image_rgb)
    return blended.astype("uint8"), True


def _detect_cutoff_edges(cv2: Any, np: Any, gray: Any) -> list[str]:
    """Detect whether dense foreground ink hits any image border (clipped right/bottom edge)."""
    h, w = gray.shape[:2]
    if h < 120 or w < 120:
        return []
    edges = cv2.Canny(gray, 60, 180)
    cutoffs: list[str] = []
    margin = 4
    # Right edge cut-off: foreground strokes terminating hard at right frame boundary
    right_strip = edges[int(0.12 * h) : int(0.88 * h), max(0, w - margin) : w]
    inner_right = edges[int(0.12 * h) : int(0.88 * h), max(0, w - 24) : max(0, w - 6)]
    if float(np.mean(right_strip)) > 14.0 and float(np.mean(inner_right)) > 10.0:
        cutoffs.append("right")
    left_strip = edges[int(0.12 * h) : int(0.88 * h), 0:margin]
    inner_left = edges[int(0.12 * h) : int(0.88 * h), 6:24]
    if float(np.mean(left_strip)) > 14.0 and float(np.mean(inner_left)) > 10.0:
        cutoffs.append("left")
    return cutoffs


def _detect_embedded_photo_boxes(
    cv2: Any, np: Any, image_rgb: Any
) -> tuple[Any, list[list[list[float]]]]:
    """Detect embedded camera/driver photo rectangles (high texture, medium luma) and exclude."""
    h, w = image_rgb.shape[:2]
    gray = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2GRAY)
    grad_x = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    grad_y = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    mag = cv2.magnitude(grad_x, grad_y)

    # Smooth texture map at coarse window to spot photographic tiles inside white document page
    photo_boxes: list[list[list[float]]] = []
    cleaned_rgb = image_rgb.copy()
    win_w, win_h = max(55, w // 9), max(55, h // 9)
    _, dark_regions = cv2.threshold(gray, 215, 255, cv2.THRESH_BINARY_INV)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (13, 13))
    closed = cv2.morphologyEx(dark_regions, cv2.MORPH_CLOSE, kernel)
    num_lbl, _lbl, stats, _ = cv2.connectedComponentsWithStats(closed)
    page_area = float(max(1, h * w))
    for idx in range(1, num_lbl):
        x, y, bw, bh, _area = [int(v) for v in stats[idx]]
        box_area = float(bw * bh)
        if bw < win_w or bh < win_h or box_area > 0.40 * page_area:
            continue
        aspect = bw / float(max(1, bh))
        if not (0.45 <= aspect <= 2.4):
            continue
        patch_gray = gray[y : y + bh, x : x + bw]
        patch_hsv = cv2.cvtColor(image_rgb[y : y + bh, x : x + bw], cv2.COLOR_RGB2HSV)
        mean_luma = float(np.mean(patch_gray))
        std_luma = float(np.std(patch_gray))
        # Black redaction boxes have std_luma < 25 and mean_luma < 40; photo has continuous tone!
        if 40.0 <= mean_luma <= 200.0 and std_luma >= 16.0:
            edge_density = float(np.mean(mag[y : y + bh, x : x + bw] > 45.0))
            sat_mean = float(np.mean(patch_hsv[:, :, 1]))
            # Text blocks have high crisp white background (>45% >220 luma), photos do not
            white_ratio = float(np.mean(patch_gray > 220))
            if white_ratio < 0.25 and (sat_mean > 12.0 or edge_density < 0.35):
                photo_boxes.append(
                    [
                        [float(x), float(y)],
                        [float(x + bw), float(y)],
                        [float(x + bw), float(y + bh)],
                        [float(x), float(y + bh)],
                    ]
                )
                # Exclude photo region from OCR pixel input safely
                cleaned_rgb[y : y + bh, x : x + bw] = 255
    return cleaned_rgb, photo_boxes


def _detect_handwriting_regions(cv2: Any, np: Any, gray: Any) -> list[list[list[float]]]:
    """Detect irregular/cursive connected strokes characteristic of handwritten form entries."""
    h, w = gray.shape[:2]
    if h < 120 or w < 120:
        return []
    bw = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 25, 11
    )
    # Dilate horizontally across line gaps inside potential handwritten phrases
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (19, 5))
    grouped = cv2.dilate(bw, kernel)
    num_lbl, _lbl, stats, _ = cv2.connectedComponentsWithStats(grouped)
    hw_boxes: list[list[list[float]]] = []
    for idx in range(1, num_lbl):
        x, y, bw_c, bh_c, area = [int(v) for v in stats[idx]]
        if bw_c < 90 or bh_c < 22 or bh_c > 110 or bw_c > int(0.85 * w):
            continue
        fill = float(area) / float(max(1, bw_c * bh_c))
        # Cursive/handwritten ink bands have noticeably sparse fill compared to printed text lines
        if 0.14 <= fill <= 0.38 and bh_c >= 32:
            hw_boxes.append(
                [
                    [float(x), float(y)],
                    [float(x + bw_c), float(y)],
                    [float(x + bw_c), float(y + bh_c)],
                    [float(x), float(y + bh_c)],
                ]
            )
    return hw_boxes[:6]


def _remove_uneven_shadows(cv2: Any, np: Any, gray: Any) -> tuple[Any, bool]:
    """Normalize uneven phone-photo illumination gradients via background estimation."""
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))
    dilated = cv2.dilate(gray, kernel)
    bg = cv2.medianBlur(dilated, 21)
    if float(np.std(bg)) <= 14.0:
        return gray, False
    bg_safe = np.clip(bg, 1, 255).astype("uint8")
    normalized = cv2.divide(gray, bg_safe, scale=255)
    return normalized, True


def _order_quad_points(pts: Any) -> Any:
    import numpy as np

    rect = np.zeros((4, 2), dtype="float32")
    s = pts.sum(axis=1)
    rect[0] = pts[np.argmin(s)]
    rect[2] = pts[np.argmax(s)]
    diff = np.diff(pts, axis=1)
    rect[1] = pts[np.argmin(diff)]
    rect[3] = pts[np.argmax(diff)]
    return rect


def _apply_perspective_correction(cv2: Any, np: Any, image_rgb: Any) -> tuple[Any, bool]:
    """Find outer page contour (>=25% frame area) and warp perspective if cleanly rectangular."""
    h, w = image_rgb.shape[:2]
    gray = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2GRAY)
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(blurred, 50, 150)
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return image_rgb, False

    contours = sorted(contours, key=cv2.contourArea, reverse=True)[:5]
    min_area = 0.25 * float(h * w)
    for cnt in contours:
        area = cv2.contourArea(cnt)
        if area < min_area:
            break
        peri = cv2.arcLength(cnt, True)
        approx = cv2.approxPolyDP(cnt, 0.02 * peri, True)
        if len(approx) == 4 and cv2.isContourConvex(approx):
            pts = _order_quad_points(approx.reshape(4, 2).astype("float32"))
            width_top = float(np.linalg.norm(pts[1] - pts[0]))
            width_bot = float(np.linalg.norm(pts[2] - pts[3]))
            height_left = float(np.linalg.norm(pts[3] - pts[0]))
            height_right = float(np.linalg.norm(pts[2] - pts[1]))
            max_w = max(int(width_top), int(width_bot))
            max_h = max(int(height_left), int(height_right))
            if max_w < 200 or max_h < 200:
                continue
            dst = np.array(
                [[0, 0], [max_w - 1, 0], [max_w - 1, max_h - 1], [0, max_h - 1]],
                dtype="float32",
            )
            mat = cv2.getPerspectiveTransform(pts, dst)
            warped = cv2.warpPerspective(image_rgb, mat, (max_w, max_h))
            return warped, True
    return image_rgb, False


def _estimate_and_deskew(cv2: Any, np: Any, gray: Any) -> tuple[Any, float]:
    """Correct small page tilt angles (<= 12 deg) while preserving orientation."""
    edges = cv2.Canny(gray, 50, 150)
    coords = np.column_stack(np.where(edges > 0))
    if len(coords) < 200:
        return gray, 0.0
    rect = cv2.minAreaRect(coords[:, ::-1].astype("float32"))
    angle = float(rect[-1])
    if angle < -45.0:
        angle += 90.0
    elif angle > 45.0:
        angle -= 90.0
    if abs(angle) < 0.4 or abs(angle) > 12.0:
        return gray, 0.0
    h, w = gray.shape[:2]
    mat = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), angle, 1.0)
    rotated = cv2.warpAffine(
        gray,
        mat,
        (w, h),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )
    return rotated, round(angle, 2)


def _decode_qr_and_mask_black_boxes(cv2: Any, np: Any, gray: Any) -> tuple[Any, list[str], int]:
    """Decode QR/barcodes into metadata and white-mask solid black redaction boxes."""
    qr_payloads: list[str] = []
    detector = cv2.QRCodeDetector()
    try:
        ok, decoded_info, _pts, _ = detector.detectAndDecodeMulti(gray)
        if ok and decoded_info:
            qr_payloads.extend(s.strip() for s in decoded_info if s and s.strip())
    except Exception:
        try:
            single, _pts, _ = detector.detectAndDecode(gray)
            if single and single.strip():
                qr_payloads.append(single.strip())
        except Exception:
            pass

    try:
        from pyzbar.pyzbar import decode as zbar_decode

        for item in zbar_decode(gray):
            val = item.data.decode("utf-8", errors="replace").strip()
            if val:
                qr_payloads.append(val)
    except Exception:
        # Optional DLL (libzbar) may not exist on minimal Windows hosts; OpenCV fallback handled it.
        pass

    # Detect solid black redaction boxes (large low-variance very dark blobs)
    cleaned = gray.copy()
    dark_mask = (cleaned < 35).astype("uint8") * 255
    num_labels, _labels, stats, _centroids = cv2.connectedComponentsWithStats(dark_mask)
    redacted_count = 0
    for idx in range(1, num_labels):
        x, y, bw, bh, area = [int(v) for v in stats[idx]]
        if area >= 2000 and bw >= 40 and bh >= 25:
            patch = cleaned[y : y + bh, x : x + bw]
            if float(np.mean(patch)) < 40.0 and float(np.std(patch)) < 25.0:
                cleaned[y : y + bh, x : x + bw] = 255
                redacted_count += 1

    return cleaned, list(dict.fromkeys(qr_payloads)), redacted_count


def _upscale_for_text_height(cv2: Any, np: Any, gray: Any, max_edge_px: int) -> tuple[Any, float]:
    """Estimate text component height and upscale toward >=30px text height inside edge cap."""
    h, w = gray.shape[:2]
    longest = max(h, w)
    if longest >= max_edge_px:
        return gray, 1.0

    _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    num_labels, _labels, stats, _ = cv2.connectedComponentsWithStats(bw)
    heights = [
        int(stats[i, cv2.CC_STAT_HEIGHT])
        for i in range(1, num_labels)
        if 6 <= stats[i, cv2.CC_STAT_HEIGHT] <= 120 and stats[i, cv2.CC_STAT_WIDTH] >= 2
    ]
    scale = 1.0
    if heights:
        heights.sort()
        median_h = heights[len(heights) // 2]
        if 0 < median_h < 18 and longest < 1400:
            scale = min(28.0 / float(median_h), float(max_edge_px) / float(longest), 1.6)

    if scale > 1.05:
        resized = cv2.resize(
            gray,
            (int(w * scale), int(h * scale)),
            interpolation=cv2.INTER_CUBIC,
        )
        return resized, round(scale, 2)
    return gray, 1.0


def preprocess_image_bytes(
    raw_bytes: bytes,
    max_edge_px: int = 2400,
    variant: Literal["standard", "retry"] = "standard",
) -> PreprocessedImage:
    """Fix EXIF, warp perspective, deskew, scale text >=30px, CLAHE/denoise, mask redactions."""
    with Image.open(io.BytesIO(raw_bytes)) as img:
        oriented = ImageOps.exif_transpose(img).convert("RGB")
        if max(oriented.size) > max_edge_px:
            oriented.thumbnail((max_edge_px, max_edge_px), Image.Resampling.LANCZOS)

        try:
            import cv2
            import numpy as np

            rgb = np.array(oriented)
            deglared_rgb, glare_reduced = _reduce_specular_glare(cv2, np, rgb)
            photo_clean_rgb, photo_boxes = _detect_embedded_photo_boxes(cv2, np, deglared_rgb)
            warped_rgb, warped = _apply_perspective_correction(cv2, np, photo_clean_rgb)
            gray = cv2.cvtColor(warped_rgb, cv2.COLOR_RGB2GRAY)
            cutoff_edges = _detect_cutoff_edges(cv2, np, gray)
            hw_boxes = _detect_handwriting_regions(cv2, np, gray)
            deskewed, angle = _estimate_and_deskew(cv2, np, gray)
            cleaned_gray, qr_payloads, redactions = _decode_qr_and_mask_black_boxes(
                cv2, np, deskewed
            )
            lit_gray, shadow_removed = _remove_uneven_shadows(cv2, np, cleaned_gray)
            scaled, scale = _upscale_for_text_height(cv2, np, lit_gray, max_edge_px=max_edge_px)
            # Apply gentle CLAHE only on dark/low-contrast scans so white-paper back-page
            # bleedthrough is not amplified into spurious OCR text.
            mean_luma = float(np.mean(scaled))
            std_luma = float(np.std(scaled))
            if variant == "retry" or mean_luma < 160.0 or std_luma < 45.0:
                clahe = cv2.createCLAHE(clipLimit=1.2, tileGridSize=(16, 16))
                enhanced = clahe.apply(scaled)
            else:
                enhanced = scaled
            denoised = cv2.fastNlMeansDenoising(enhanced, None, h=4, templateWindowSize=7)

            if variant == "retry":
                rh, rw = denoised.shape[:2]
                retry_cap = min(max_edge_px + 800, 3200)
                retry_scale = min(1.5, retry_cap / float(max(rh, rw)))
                if retry_scale > 1.05:
                    denoised = cv2.resize(
                        denoised,
                        (int(rw * retry_scale), int(rh * retry_scale)),
                        interpolation=cv2.INTER_CUBIC,
                    )
                output_img = cv2.adaptiveThreshold(
                    denoised,
                    255,
                    cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                    cv2.THRESH_BINARY,
                    31,
                    11,
                )
            else:
                output_img = denoised

            out_h, out_w = output_img.shape[:2]
            ok, encoded = cv2.imencode(".png", output_img)
            if ok:
                return PreprocessedImage(
                    png_bytes=encoded.tobytes(),
                    width=out_w,
                    height=out_h,
                    used_opencv=True,
                    perspective_warped=warped,
                    deskew_angle_deg=angle,
                    upscale_factor=scale,
                    shadow_removed=shadow_removed,
                    glare_reduced=glare_reduced,
                    cutoff_edges=cutoff_edges,
                    photo_boxes=photo_boxes,
                    handwriting_boxes=hw_boxes,
                    evidence_photo_present=bool(photo_boxes),
                    handwriting_detected=bool(hw_boxes),
                    variant=variant,
                    qr_payloads=qr_payloads,
                    redacted_boxes_count=redactions,
                )
        except ImportError:
            pass

        width, height = oriented.size
        gray_pil = ImageOps.grayscale(oriented)
        contrasted = ImageOps.autocontrast(gray_pil, cutoff=1)
        sharpened = ImageEnhance.Sharpness(contrasted).enhance(1.3)
        out = io.BytesIO()
        sharpened.save(out, format="PNG")
        return PreprocessedImage(
            png_bytes=out.getvalue(),
            width=width,
            height=height,
            used_opencv=False,
            variant=variant,
        )
