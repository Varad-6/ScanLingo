"""P5 overlay/UI-chrome removal, form checkbox extractor & perceptual near-duplicate hash."""

from __future__ import annotations

import io
import re

from PIL import Image, ImageOps

from app.schemas.document import FormFieldItem
from app.services.ocr.base import OcrLine

_OVERLAY_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?i)\btranslated\s+(?:with|by)\b"), "translation_app_banner"),
    (re.compile(r"(?i)\btry\s+it\s+yourself\s*!?"), "translation_app_cta"),
    (re.compile(r"(?i)\btap\s+to\s+view\s+original\b"), "translation_app_banner"),
    (re.compile(r"(?i)\b(?:google\s+translate|deepl\s+translate)\b"), "translation_app_brand"),
    (re.compile(r"(?i)^\s*(?:type\s+a\s+message|send\s+a\s+message|reply)\s*$"), "chat_ui_chrome"),
    (
        re.compile(r"^\s*\d{1,2}:\d{2}\s*(?:AM|PM)?\s*(?:5G|4G|LTE|Wi-?Fi)?\s*$", re.I),
        "phone_status_bar",
    ),
    (re.compile(r"^\s*(?:100|\d{1,2})%\s*$"), "phone_battery_indicator"),
]

_CHECKBOX_RE = re.compile(r"^\s*(?:(\[[xXvV✓✔]\]|[☑☒])|(\[\s*\]|[☐]))\s*(.+)$")
_FILL_BLANK_RE = re.compile(r"^([A-Za-zÄÖÜäöüß0-9/\-.\s]{2,48}):\s*([_.]{3,}|(.*))\s*$")


def classify_overlay_chrome(text: str) -> str | None:
    """Return overlay/chrome reason tag if line is mobile translator/chat chrome, else None."""
    clean = text.strip()
    if not clean:
        return None
    for pat, reason in _OVERLAY_PATTERNS:
        if pat.search(clean):
            return reason
    # Standalone emoji/UI glyph lines without alphanumeric words (keep ASCII separators for layout)
    if (
        len(clean) <= 6
        and not re.search(r"[A-Za-zÄÖÜäöüß0-9]", clean)
        and not re.fullmatch(r"[-_=.*|•·—–/\\+~]+", clean)
    ):
        return "ui_emoji_or_nav_bar"
    return None


def filter_overlay_lines(lines: list[OcrLine]) -> tuple[list[OcrLine], list[tuple[OcrLine, str]]]:
    """Filter mobile translator watermarks and phone/chat UI bars before layout analysis."""
    kept: list[OcrLine] = []
    dropped: list[tuple[OcrLine, str]] = []
    for ln in lines:
        reason = classify_overlay_chrome(ln.text)
        if reason is not None:
            dropped.append((ln, reason))
        else:
            kept.append(ln)
    return kept, dropped


def detect_form_fields(lines: list[OcrLine]) -> list[FormFieldItem]:
    """Detect structured checkboxes (`[x]`/`[ ]`) and form fill-in fields generically."""
    items: list[FormFieldItem] = []
    for ln in lines:
        txt = ln.text.strip()
        if not txt:
            continue
        cm = _CHECKBOX_RE.match(txt)
        if cm:
            checked = cm.group(1) is not None
            label = cm.group(3).strip()
            hw = "[handwritten" in label.lower() or ln.confidence < 0.72
            items.append(
                FormFieldItem(
                    label=label[:120],
                    checked=checked,
                    handwritten=hw,
                    line_id=ln.line_id,
                )
            )
            continue

        fm = _FILL_BLANK_RE.match(txt)
        if fm and ("____" in txt or "...." in txt or "[handwritten" in txt.lower()):
            lbl = fm.group(1).strip()
            raw_val = (fm.group(2) or "").strip()
            hw = "[handwritten" in raw_val.lower() or ln.confidence < 0.72
            clean_val = None if re.fullmatch(r"[_.]+", raw_val) else raw_val
            items.append(
                FormFieldItem(
                    label=lbl[:100],
                    value=clean_val,
                    handwritten=hw,
                    line_id=ln.line_id,
                )
            )
    return items


def compute_dhash_hex(image_bytes: bytes) -> str:
    """Compute a 64-bit difference hash (dHash) robust against JPEG recompression & resizing."""
    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            gray = ImageOps.grayscale(ImageOps.exif_transpose(img)).resize(
                (9, 8), Image.Resampling.LANCZOS
            )
            pixels = list(gray.tobytes())
        bits = 0
        for row in range(8):
            offset = row * 9
            for col in range(8):
                bits = (bits << 1) | (1 if pixels[offset + col] < pixels[offset + col + 1] else 0)
        return f"{bits:016x}"
    except Exception:
        return ""


def dhash_hamming_distance(hex_a: str, hex_b: str) -> int:
    """Return Hamming bit distance between two 16-char dHash hex strings (<= 8 near duplicate)."""
    if len(hex_a) != 16 or len(hex_b) != 16:
        return 64
    return (int(hex_a, 16) ^ int(hex_b, 16)).bit_count()
