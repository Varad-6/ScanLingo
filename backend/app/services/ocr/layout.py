"""Stage 3 — Coordinate-aware layout reconstruction, 2-column reading order & table handling."""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field

from app.services.config_registry import load_config_registry
from app.services.ocr.base import OcrLine
from app.services.ocr.overlay_filter import filter_overlay_lines

_FILE_URI_RE = re.compile(r"file:///[^\s]+", re.IGNORECASE)
_PAGE_FRACTION_RE = re.compile(r"^\s*\d{1,2}\s*/\s*\d{1,2}\s*$")
_BLATT_MARGIN_RE = re.compile(r"\bBlatt\s+\d+\s+von\s+\d+(?:\s+KontrollNr\.?\s*[\d*]+)?", re.I)
_BARCODE_DIGITS_RE = re.compile(r"^\s*\*?\d{4,}[*\d]{4,}\*?\s*$")
_PRINT_FOOTER_RE = re.compile(
    r"^\s*(?:\d{1,2}\.\d{1,2}\.\d{2,4},?\s+\d{1,2}:\d{2}\b.*)?file:///.*",
    re.IGNORECASE,
)
_SOFT_HYPHEN_PAIR_RE = re.compile(r"([A-Za-zÄÖÜäöüß]{2,})-$")


class LayoutTable(BaseModel):
    """Structured table extracted from grid or aligned columns."""

    headers: list[str] = Field(default_factory=list)
    rows: list[list[str]] = Field(default_factory=list)
    line_ids: list[str] = Field(default_factory=list)


class KeyValuePair(BaseModel):
    """Geometry-paired key-value field with type compatibility and confidence."""

    label: str
    canonical_key: str
    value: str
    line_ids: list[str] = Field(default_factory=list)
    pairing_confidence: float = 0.9
    ambiguous: bool = False
    value_type: str = "text"


class DroppedLineRecord(BaseModel):
    """Audit record for any OCR line filtered out during layout reconstruction."""

    line_id: str
    text: str
    confidence: float
    filter_name: str
    reason: str


class LayoutBlock(BaseModel):
    """Logical document region assigned by layout reconstruction."""

    block_id: str
    block_type: str
    lines: list[OcrLine] = Field(default_factory=list)


class LayoutResult(BaseModel):
    """Structured Stage 3 layout output with `[L001]` line index & KV pairs."""

    clean_german_text: str
    clean_german_reflowed: str = ""
    numbered_german_text: str
    lines: list[OcrLine] = Field(default_factory=list)
    blocks: list[LayoutBlock] = Field(default_factory=list)
    tables: list[LayoutTable] = Field(default_factory=list)
    key_values: dict[str, str] = Field(default_factory=dict)
    kv_pairs_structured: list[KeyValuePair] = Field(default_factory=list)
    unresolved_kv_values: list[dict[str, Any]] = Field(default_factory=list)
    merged_table_amounts: list[str] = Field(default_factory=list)
    table_notices: list[str] = Field(default_factory=list)
    margin_metadata: list[str] = Field(default_factory=list)
    dropped_junk: list[str] = Field(default_factory=list)
    dropped_line_records: list[DroppedLineRecord] = Field(default_factory=list)
    has_back_page_reference: bool = False


def _box_metrics(line: OcrLine) -> tuple[float, float, float, float, float]:
    """Return (x0, x1, y0, y1, height) from polygon or sensible defaults."""
    if not line.polygon:
        return (0.0, float(len(line.text) * 10), 0.0, 20.0, 20.0)
    xs = [float(p[0]) for p in line.polygon if len(p) >= 2]
    ys = [float(p[1]) for p in line.polygon if len(p) >= 2]
    if not xs or not ys:
        return (0.0, float(len(line.text) * 10), 0.0, 20.0, 20.0)
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    return (x0, x1, y0, y1, max(8.0, y1 - y0))


def _is_rotated_vertical_box(line: OcrLine) -> bool:
    """Detect vertical (~90-deg) margin stamps/codes whose polygon height >> width."""
    if not line.polygon or len(line.text.strip()) < 5:
        return False
    x0, x1, y0, y1, _ = _box_metrics(line)
    bw = max(1.0, x1 - x0)
    bh = max(1.0, y1 - y0)
    return bh > bw * 1.9 and bh > 70.0


def _deduplicate_repeated_page_furniture(lines: list[OcrLine]) -> tuple[list[OcrLine], list[str]]:
    """On multi-page letters, keep page 1 headers/footers and deduplicate exact page copies."""
    pages_present = {ln.page for ln in lines}
    if len(pages_present) <= 1:
        return lines, []

    seen_per_seg: dict[str, set[int]] = {}
    for ln in lines:
        if " | " in ln.text:
            segs = [s.strip() for s in ln.text.split(" | ") if s.strip()]
        else:
            segs = [ln.text]
        for seg in segs:
            norm = re.sub(r"\s+", " ", seg.strip().lower())
            if len(norm) >= 6:
                seen_per_seg.setdefault(norm, set()).add(ln.page)

    repeated_norms = {norm for norm, pgs in seen_per_seg.items() if len(pgs) >= 2}
    if not repeated_norms:
        return lines, []

    kept: list[OcrLine] = []
    emitted_repeated: set[str] = set()
    removed_count = 0
    for ln in lines:
        if " | " in ln.text:
            segs = [s.strip() for s in ln.text.split(" | ") if s.strip()]
            out_segs: list[str] = []
            for seg in segs:
                norm = re.sub(r"\s+", " ", seg.lower())
                if norm in repeated_norms:
                    if ln.page == 1 or norm not in emitted_repeated:
                        emitted_repeated.add(norm)
                        out_segs.append(seg)
                    else:
                        removed_count += 1
                else:
                    out_segs.append(seg)
            if out_segs:
                kept.append(ln.model_copy(update={"text": " | ".join(out_segs)}))
        else:
            norm = re.sub(r"\s+", " ", ln.text.strip().lower())
            if norm in repeated_norms:
                if ln.page == 1 or norm not in emitted_repeated:
                    emitted_repeated.add(norm)
                    kept.append(ln)
                else:
                    removed_count += 1
            else:
                kept.append(ln)
    notes = (
        [f"Deduplicated {removed_count} repeated header/footer segment(s) across multi-page pages."]
        if removed_count
        else []
    )
    return kept, notes


def _classify_junk_line(
    text: str, confidence: float = 0.95, y_ratio: float = 0.5
) -> tuple[bool, str, str, str | None]:
    """Identify junk filters with hard protection for readable (>=4 alnum, conf>0.5) text.

    Returns (should_drop, filter_name, reason, optional_margin_metadata).
    """
    stripped = text.strip()
    if not stripped:
        return True, "empty", "blank OCR line", None
    alnum_count = sum(1 for c in stripped if c.isalnum())

    if _PRINT_FOOTER_RE.search(stripped) or _FILE_URI_RE.search(stripped):
        return True, "print_footer", "browser print timestamp or file:/// URI footer", None
    if _PAGE_FRACTION_RE.match(stripped):
        return True, "page_fraction", "bare page counter (e.g. 1/4)", None
    if _BARCODE_DIGITS_RE.match(stripped):
        return True, "barcode_digits", "barcode digit/asterisk sequence", None
    if _BLATT_MARGIN_RE.search(stripped):
        return True, "blatt_margin", "sheet/margin counter metadata", stripped
    # Single punctuation or stray separator tokens
    if re.fullmatch(r"[\W_]+", stripped):
        return (
            True,
            "single_punctuation",
            "punctuation-only token without alphanumeric content",
            None,
        )
    # Logo region noise: isolated short low-confidence token in top 16% banner
    if (
        y_ratio <= 0.16
        and confidence < 0.62
        and len(stripped.split()) == 1
        and alnum_count <= 4
        and not re.search(r"\b(?:amt|kreis|stadt|finanz)\b", stripped, re.I)
    ):
        return True, "logo_region_noise", "low-confidence logo/crest header artifact", None
    # Very low confidence short non-word noise (< 0.30 and short)
    if confidence < 0.30 and alnum_count < 4:
        return True, "low_conf_short_noise", f"short low-confidence noise ({confidence:.2f})", None
    # Hard safety invariant: never drop >=4 alnum with confidence > 0.5 unless classified above
    if alnum_count >= 4 and confidence > 0.50:
        return False, "", "", None
    if confidence < 0.30 and len(stripped.split()) == 1 and not stripped.isalpha():
        return (
            True,
            "low_conf_short_noise",
            f"low-confidence non-dictionary token ({confidence:.2f})",
            None,
        )
    return False, "", "", None


def _is_footer_or_margin_junk(text: str) -> tuple[bool, str | None]:
    """Backward-compatible wrapper returning `(is_junk, margin_meta)`."""
    drop, _fname, _reason, meta = _classify_junk_line(text, confidence=0.95, y_ratio=0.5)
    return drop, meta


def _rebuild_horizontal_rows(raw_lines: list[OcrLine]) -> list[OcrLine]:
    """Group horizontal fragments by y-center and insert spaces or column separators cleanly."""
    if not raw_lines:
        return []
    has_coords = any(line.polygon for line in raw_lines)
    if not has_coords:
        return [
            OcrLine(
                line_id=f"L{idx:03d}",
                text=re.sub(r"\s+", " ", line.text).strip(),
                confidence=line.confidence,
                page=line.page,
            )
            for idx, line in enumerate(raw_lines, start=1)
            if line.text.strip()
        ]

    enriched = [(line, _box_metrics(line)) for line in raw_lines if line.text.strip()]
    heights = sorted(m[4] for _, m in enriched)
    median_h = heights[len(heights) // 2] if heights else 20.0
    row_tol = max(10.0, median_h * 0.55)

    # Sort top-to-bottom within page, then left-to-right
    enriched.sort(key=lambda item: (item[0].page, (item[1][2] + item[1][3]) / 2.0, item[1][0]))

    rows: list[list[tuple[OcrLine, tuple[float, float, float, float, float]]]] = []
    row_centers: list[tuple[int, float]] = []

    for item in enriched:
        page = item[0].page
        yc = (item[1][2] + item[1][3]) / 2.0
        if rows and row_centers[-1][0] == page and abs(yc - row_centers[-1][1]) <= row_tol:
            rows[-1].append(item)
            n = len(rows[-1])
            row_centers[-1] = (page, ((row_centers[-1][1] * (n - 1)) + yc) / n)
        else:
            rows.append([item])
            row_centers.append((page, yc))

    merged_rows: list[OcrLine] = []
    for idx, row in enumerate(rows, start=1):
        row.sort(key=lambda item: item[1][0])
        parts: list[str] = [row[0][0].text.strip()]
        prev_right = row[0][1][1]
        prev_char_w = max(6.0, (row[0][1][1] - row[0][1][0]) / max(len(row[0][0].text), 1))
        for cell, metrics in row[1:]:
            gap = metrics[0] - prev_right
            if gap > max(26.0, prev_char_w * 3.0):
                parts.append(" | ")
            else:
                parts.append(" ")
            parts.append(cell.text.strip())
            prev_right = max(prev_right, metrics[1])
            prev_char_w = max(6.0, (metrics[1] - metrics[0]) / max(len(cell.text), 1))

        x0 = min(m[0] for _, m in row)
        x1 = max(m[1] for _, m in row)
        y0 = min(m[2] for _, m in row)
        y1 = max(m[3] for _, m in row)
        avg_conf = sum(c.confidence for c, _ in row) / len(row)
        merged_rows.append(
            OcrLine(
                line_id=f"L{idx:03d}",
                text="".join(parts).strip(),
                polygon=[[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
                confidence=round(avg_conf, 3),
                page=row[0][0].page,
            )
        )
    return merged_rows


def _rebuild_columns_then_rows(raw_lines: list[OcrLine]) -> list[OcrLine]:
    """Rebuild rows independently within two-column top header blocks so left/right never merge."""
    if not raw_lines or not any(line.polygon for line in raw_lines):
        return _rebuild_horizontal_rows(raw_lines)

    max_x = max((_box_metrics(ln)[1] for ln in raw_lines if ln.polygon), default=0.0)
    max_y = max((_box_metrics(ln)[3] for ln in raw_lines if ln.polygon), default=0.0)
    if max_x <= 0.0 or max_y <= 0.0:
        return _rebuild_horizontal_rows(raw_lines)

    top_cut = max_y * 0.37
    mid_x = max_x * 0.46
    top_banner: list[OcrLine] = []
    p1_left: list[OcrLine] = []
    p1_right: list[OcrLine] = []
    body: list[OcrLine] = []

    for line in raw_lines:
        x0, x1, y0, _y1, _h = _box_metrics(line)
        width = x1 - x0
        if line.page == 1 and y0 <= top_cut and width < max_x * 0.52:
            if y0 < max_y * 0.14 and x0 < max_x * 0.35:
                top_banner.append(line)
            elif x0 < mid_x:
                p1_left.append(line)
            else:
                p1_right.append(line)
        else:
            body.append(line)

    if p1_left and p1_right:
        return [
            *_rebuild_horizontal_rows(top_banner),
            *_rebuild_horizontal_rows(p1_left),
            *_rebuild_horizontal_rows(p1_right),
            *_rebuild_horizontal_rows(body),
        ]
    return _rebuild_horizontal_rows(raw_lines)


def _apply_two_column_header_reading_order(raw_lines: list[OcrLine]) -> list[OcrLine]:
    """Read two-column top letterhead/address left first, right metadata box second, then body."""
    if not raw_lines or not any(line.polygon for line in raw_lines):
        return raw_lines

    max_x = max((_box_metrics(ln)[1] for ln in raw_lines if ln.polygon), default=0.0)
    max_y = max((_box_metrics(ln)[3] for ln in raw_lines if ln.polygon), default=0.0)
    if max_x <= 0.0 or max_y <= 0.0:
        return raw_lines

    # Check top 35% of page 1 for split left/right columns
    top_cut = max_y * 0.36
    mid_x = max_x * 0.48
    p1_top_left: list[OcrLine] = []
    p1_top_right: list[OcrLine] = []
    rest: list[OcrLine] = []

    for line in raw_lines:
        x0, x1, y0, _y1, _h = _box_metrics(line)
        width = x1 - x0
        if line.page == 1 and y0 <= top_cut and width < max_x * 0.55:
            if x0 < mid_x:
                p1_top_left.append(line)
            else:
                p1_top_right.append(line)
        else:
            rest.append(line)

    if p1_top_left and p1_top_right:
        p1_top_left.sort(key=lambda ln: _box_metrics(ln)[2])
        p1_top_right.sort(key=lambda ln: _box_metrics(ln)[2])
        return [*p1_top_left, *p1_top_right, *rest]
    return raw_lines


def _split_unrelated_two_column_clusters(lines: list[OcrLine]) -> list[OcrLine]:
    """Reorder unrelated side-by-side boxed two-column regions cleanly."""
    if len(lines) < 4 or not any(ln.polygon for ln in lines):
        return lines
    max_x = max((_box_metrics(ln)[1] for ln in lines if ln.polygon), default=0.0)
    if max_x <= 0.0:
        return lines
    mid_x = max_x * 0.48
    out: list[OcrLine] = []
    idx = 0
    while idx < len(lines):
        curr = lines[idx]
        if " | " in curr.text and idx + 1 < len(lines) and " | " in lines[idx + 1].text:
            band: list[OcrLine] = []
            while idx < len(lines) and " | " in lines[idx].text:
                row_txt = lines[idx].text
                # Skip genuine financial/table rows or KV label:value pairs
                left_seg = row_txt.split(" | ", 1)[0].strip().rstrip(":# ")
                is_kv_row = bool(
                    any(pat.fullmatch(left_seg) for _d, _c, pat in _KNOWN_KV_LABELS)
                    or row_txt.split(" | ", 1)[0].strip().endswith(":")
                )
                if is_kv_row or any(
                    k in row_txt.lower()
                    for k in ("eur", "ct", "schuldbetrag", "gesamtbetrag", "summe", "zeitraum")
                ):
                    break
                band.append(lines[idx])
                idx += 1
            if len(band) >= 2:
                left_col: list[OcrLine] = []
                right_col: list[OcrLine] = []
                for b in band:
                    x0, x1, y0, y1, _ = _box_metrics(b)
                    seg_parts = [p.strip() for p in b.text.split(" | ") if p.strip()]
                    if len(seg_parts) == 2 and x1 > mid_x:
                        left_poly = [[x0, y0], [mid_x, y0], [mid_x, y1], [x0, y1]]
                        right_poly = [[mid_x + 4, y0], [x1, y0], [x1, y1], [mid_x + 4, y1]]
                        left_col.append(
                            b.model_copy(update={"text": seg_parts[0], "polygon": left_poly})
                        )
                        right_col.append(
                            b.model_copy(update={"text": seg_parts[1], "polygon": right_poly})
                        )
                    else:
                        left_col.append(b)
                if left_col and right_col:
                    out.extend(left_col)
                    out.extend(right_col)
                    continue
                out.extend(band)
                continue
        out.append(curr)
        idx += 1
    return out


def _join_hyphenated_lines(lines: list[OcrLine]) -> list[OcrLine]:
    """Rejoin German compound wraps (`ha-` + `ben` -> `haben`) and hyphenated URLs/emails."""
    if not lines:
        return []
    out: list[OcrLine] = []
    skip_next = False
    for idx, curr in enumerate(lines):
        if skip_next:
            skip_next = False
            continue
        curr_s = curr.text.strip()
        if idx + 1 < len(lines) and " | " not in curr_s:
            nxt = lines[idx + 1]
            nxt_txt = nxt.text.lstrip()
            # Hyphenated URL or email broken across line ending (keep hyphen inside host/localpart!)
            if (
                re.search(r"(?:https?://\S+|www\.\S+|\S+@\S+)-$", curr_s, re.IGNORECASE)
                and nxt_txt
                and not nxt_txt.startswith(("http", "www."))
            ):
                tok_m = re.match(r"^([^\s]+)(.*)", nxt_txt)
                if tok_m:
                    joined = f"{curr_s}{tok_m.group(1)}"
                    tail = tok_m.group(2).strip()
                    combined_line = f"{joined} {tail}".strip() if tail else joined
                    out.append(
                        curr.model_copy(
                            update={
                                "text": combined_line,
                                "confidence": round(min(curr.confidence, nxt.confidence), 3),
                            }
                        )
                    )
                    skip_next = True
                    continue

            m = _SOFT_HYPHEN_PAIR_RE.search(curr_s)
            if m and nxt_txt and nxt_txt[0].islower():
                first_word_m = re.match(r"^([a-zäöüß]+)(.*)", nxt_txt)
                if first_word_m:
                    joined = f"{curr_s[:-1]}{first_word_m.group(1)}"
                    rest_tail = first_word_m.group(2).strip()
                    combined_line = f"{joined} {rest_tail}".strip() if rest_tail else joined
                    out.append(
                        curr.model_copy(
                            update={
                                "text": combined_line,
                                "confidence": round(min(curr.confidence, nxt.confidence), 3),
                            }
                        )
                    )
                    skip_next = True
                    continue
        out.append(curr)
    return out


def _detect_and_merge_split_eur_tables(lines: list[OcrLine]) -> tuple[list[str], list[str]]:
    """Detect `EUR | Ct` grid rows and merge integer pairs (`120 | 50` -> `120,50 EUR`)."""
    joined = "\n".join(line.text for line in lines)
    lower = joined.lower()
    has_split_cue = ("eur" in lower and "ct" in lower) or any(
        cue in lower for cue in ("schuldbetrag", "säumniszuschlag", "gesamtbetrag", "summen")
    )
    if not has_split_cue:
        return [], []

    amounts: list[str] = []
    notices: list[str] = []
    row_cue_re = re.compile(
        r"(?:umsatzsteuer|schuldbetrag|säumniszuschlag|gesamtbetrag|summen|\d{1,2}\.\d{1,2}\.\d{2,4})",
        re.IGNORECASE,
    )
    for line in lines:
        if not row_cue_re.search(line.text):
            continue
        cleaned = re.sub(r"\b\d{1,2}\.\d{1,2}\.\d{2,4}\b", " ", line.text)
        cleaned = re.sub(r"\b\d+\.Vj\.\d{2}\b", " ", cleaned)
        cleaned = re.sub(r"\b\d+[.,]\d{2}\b", " ", cleaned)
        cleaned = cleaned.replace("|", " ")
        for m in re.finditer(r"(?<![.\d])(\d{1,6})\s+(\d{2})(?![.\d])", cleaned):
            val = f"{int(m.group(1))},{m.group(2)} EUR"
            if val not in amounts:
                amounts.append(val)
                notices.append(
                    f"[{line.line_id}] Merged split EUR|Ct columns into {val}; verify table row."
                )
    return amounts, notices


def _extract_structured_tables(lines: list[OcrLine]) -> list[LayoutTable]:
    """Extract structured column tables from contiguous ` | ` lines."""
    tables: list[LayoutTable] = []
    idx = 0
    while idx < len(lines):
        if " | " in lines[idx].text:
            group: list[OcrLine] = []
            while idx < len(lines) and " | " in lines[idx].text:
                group.append(lines[idx])
                idx += 1
            if len(group) >= 2:
                rows = [[c.strip() for c in g.text.split(" | ")] for g in group]
                headers = rows[0] if any(any(ch.isalpha() for ch in c) for c in rows[0]) else []
                body_rows = rows[1:] if headers else rows
                tables.append(
                    LayoutTable(
                        headers=headers,
                        rows=body_rows,
                        line_ids=[g.line_id for g in group],
                    )
                )
            continue
        idx += 1
    return tables


def _classify_block_type(text: str, idx: int, total: int, y_ratio: float = 0.5) -> str:
    """Classify line into generic DIN 5008 zones using position prior + German cues."""
    low = text.lower()
    if "|" in text and any(
        k in low for k in ("eur", "ct", "umsatzsteuer", "gesamtbetrag", "summe", "betrag")
    ):
        return "table"
    if any(k in low for k in ("iban", "bic", "gläubiger-id", "bankverbindung", "kontoinhaber")):
        return "bank_block"
    if any(
        k in low for k in ("rechtsbehelfsbelehrung", "widerspruch können sie", "einspruch können")
    ):
        return "legal_notice"
    if any(k in low for k in ("rückseite beachten", "siehe rückseite", "umseitig")):
        return "back_page_notice"
    if re.match(r"^\s*anlagen?\b[:\s]", low):
        return "enclosures"
    if re.match(r"^\s*(?:sehr geehrte|guten tag|hallo)\b", low):
        return "salutation"
    if re.match(r"^\s*(?:mit freundlichen grüßen|hochachtungsvoll|im auftrag)\b", low):
        return "closing"
    if (
        y_ratio < 0.25
        and any(k in low for k in ("postfach", "straß", "weg", "gmbh", "amt"))
        and ("," in low or idx < 4)
    ):
        if idx <= 2:
            return "letterhead"
        if re.search(r"\b\d{5}\b", text) and len(text.split()) >= 4:
            return "return_address"
    if y_ratio < 0.38 and re.match(r"^\s*(?:herr|frau|firma)\b", low):
        return "address_window"
    if any(
        k in low
        for k in (
            "aktenzeichen",
            "steuernummer",
            "auskunft erteilt",
            "bearbeiter",
            "datum:",
            "öffnungszeiten",
        )
    ):
        return "info_block"
    subject_cues = ("anhörung", "mahnung", "achtung -", "bescheid", "kündigung", "ladung")
    if (re.match(r"^\s*betreff\b", low) or any(k in low for k in subject_cues)) and len(text) <= 95:
        return "subject"
    if y_ratio > 0.80 or (
        idx >= max(total - 4, 0)
        and any(k in low for k in ("verwendungszweck", "kontostand", "http", "telefon-zentrale"))
    ):
        return "footer"
    return "body"


_KNOWN_KV_LABELS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("E-Mail Bearbeiter/in", "email", re.compile(r"(?:E-?Mail\s+Bearb[a-z/]+)", re.I)),
    (
        "Bearbeiter/in",
        "contact_person",
        re.compile(r"(?:Bearbeiter(?:/(?:in|lin))?|Bearbeiterin|Bearbeterin)", re.I),
    ),
    ("Auskunft erteilt", "contact_person", re.compile(r"Auskunft\s+erteilt", re.I)),
    ("Dienstgebäude", "office_address", re.compile(r"Dienstgebäude", re.I)),
    ("Aktenzeichen", "aktenzeichen", re.compile(r"(?:Aktenzeichen|Az\.?|Geschäftszeichen)", re.I)),
    ("Telefon-Zentrale", "phone", re.compile(r"Telefon-Zentrale", re.I)),
    ("Fax-Zentrale", "fax", re.compile(r"Fax-Zentrale", re.I)),
    ("Telefon", "phone", re.compile(r"(?:Telefon|Tel\.?-?Nr\.?)", re.I)),
    ("Fax", "fax", re.compile(r"(?:Telefax|Fax)", re.I)),
    ("E-Mail", "email", re.compile(r"E-?Mail", re.I)),
    (
        "Öffnungszeiten",
        "opening_hours",
        re.compile(r"(?:Öffnungszeiten|Sprechzeiten|Besuchszeiten)", re.I),
    ),
    ("Datum", "letter_date", re.compile(r"\bDatum\b", re.I)),
    ("Fabrikat", "vehicle_make", re.compile(r"\bFabrikat\b", re.I)),
    ("Fahrzeugtyp", "vehicle_type", re.compile(r"\bFahrzeugtyp\b", re.I)),
    ("Fahrzeugart", "vehicle_class", re.compile(r"\bFahrzeugart\b", re.I)),
    ("amtl. Kennzeichen", "kennzeichen", re.compile(r"\bamtl\.\s*Kennzeichen\b", re.I)),
    ("Kennzeichen", "kennzeichen", re.compile(r"\bKennzeichen\b", re.I)),
)

_VALID_HOURS_RE = re.compile(
    r"\b(?:Mo|Di|Mi|Do|Fr|Sa|So)\b.{0,40}\d{1,2}[:.]\d{2}\s*[-–—]\s*\d{1,2}[:.]\d{2}",
    re.I,
)


def _levenshtein(a: str, b: str) -> int:
    if len(a) < len(b):
        return _levenshtein(b, a)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for ca in a:
        curr = [prev[0] + 1]
        for j, cb in enumerate(b):
            curr.append(min(prev[j + 1] + 1, curr[j] + 1, prev[j] + (ca != cb)))
        prev = curr
    return prev[-1]


def _get_kv_label_patterns() -> list[tuple[str, str, re.Pattern[str], list[str]]]:
    """Combine core KV patterns with dynamic synonyms from `/config/labels_de.yaml`."""
    entries: list[tuple[str, str, re.Pattern[str], list[str]]] = [
        (disp, canon, pat, [disp]) for disp, canon, pat in _KNOWN_KV_LABELS
    ]
    entries[1][3].extend(["Bearbeiter/in", "Bearbeiterin", "Bearbeiter/lin", "Bearbeiter"])
    entries[6][3].extend(["Telefon"])
    entries[7][3].extend(["Telefax", "Fax"])
    entries[9][3].extend(["E-Mail"])
    entries[10][3].extend(["Öffnungszeiten", "Sprechzeiten"])
    seen_disp = {d.lower() for d, _, _, _ in entries}
    try:
        reg = load_config_registry()
        for canon_key, syns in reg.canonical_labels.items():
            if not syns:
                continue
            disp = syns[0]
            if disp.lower() in seen_disp:
                for idx, (ed, ec, ep, esyns) in enumerate(entries):
                    if ec == canon_key:
                        merged_syns = list(dict.fromkeys([*esyns, *syns]))
                        entries[idx] = (ed, ec, ep, merged_syns)
                continue
            escaped = "|".join(re.escape(s) for s in syns if isinstance(s, str) and s.strip())
            if escaped:
                entries.append((disp, canon_key, re.compile(rf"(?:{escaped})", re.I), list(syns)))
                seen_disp.add(disp.lower())
    except Exception:
        pass
    return entries


def _fuzzy_match_kv_label(
    raw_text: str,
    kv_labels: list[tuple[str, str, re.Pattern[str], list[str]]],
) -> tuple[str | None, str | None, float]:
    """Match a whole label token (including slash variants & edit dist <= 2) before splitting."""
    cleaned = raw_text.strip().rstrip(":# ").strip()
    if not cleaned:
        return None, None, 0.0
    for disp, canon, pat, _syns in kv_labels:
        if pat.fullmatch(cleaned):
            return disp, canon, 1.0
    # Consume whole token slash/OCR variants via normalized Levenshtein <= 2
    norm_tok = re.sub(r"[/\s\-]+", "", cleaned).lower()
    if len(norm_tok) < 4:
        return None, None, 0.0
    best: tuple[str, str, float] | None = None
    best_dist = 3
    for disp, canon, _pat, syns in kv_labels:
        for syn in syns:
            norm_syn = re.sub(r"[/\s\-]+", "", syn).lower()
            if len(norm_syn) < 4:
                continue
            max_d = 2 if len(norm_syn) >= 6 else 1
            d = _levenshtein(norm_tok, norm_syn)
            if d <= max_d and d < best_dist:
                best_dist = d
                conf = round(1.0 - d * 0.12, 2)
                best = (disp, canon, conf)
    if best:
        return best
    return None, None, 0.0


def _infer_kv_value_type(val: str) -> str:
    s = val.strip()
    if "@" in s:
        return "email"
    if re.search(r"https?://|www\.", s, re.I):
        return "url"
    if re.search(r"\b\d{1,2}\.\d{1,2}\.\d{2,4}\b", s) and len(s) <= 22:
        return "date"
    if _VALID_HOURS_RE.search(s) or re.search(r"\b(?:Mo|Di|Mi|Do|Fr)\b.*\d{1,2}[:.]\d{2}", s, re.I):
        return "hours"
    if re.search(r"(?:\+49|0\d{2,4})[\d\s\-/()]{5,}\d", s):
        return "phone"
    if re.search(r"\b(?:Herr|Frau|Dr\.|Prof\.)\s+[A-ZÄÖÜ]", s):
        return "person"
    if re.search(r"\b\d{5}\b", s):
        return "address"
    if re.match(r"^[A-ZÄÖÜ]{1,3}[\-\s][A-Z]{1,2}\s*\d{1,4}$", s) or re.match(
        r"^[A-Z0-9.\-/]{2,24}(?:\s+[A-Z0-9]{1,8})?$", s
    ):
        return "plate_or_id"
    if re.fullmatch(r"[A-ZÄÖÜ][a-zäöüß\-]+(?:\s+[A-ZÄÖÜ][a-zäöüß\-]+){1,2}", s):
        return "person"
    return "text"


def _kv_type_compatibility(canon_key: str, vtype: str) -> float:
    """Return compatibility score between canonical KV label and candidate value type."""
    compat: dict[str, set[str]] = {
        "email": {"email"},
        "phone": {"phone"},
        "fax": {"phone"},
        "letter_date": {"date"},
        "opening_hours": {"hours", "text"},
        "contact_person": {"person", "text"},
        "office_address": {"address", "text"},
        "aktenzeichen": {"plate_or_id", "text"},
        "kennzeichen": {"plate_or_id", "text"},
        "steuernummer": {"plate_or_id"},
        "website": {"url"},
    }
    allowed = compat.get(canon_key)
    if allowed is None:
        return 0.7
    if vtype in allowed:
        return 1.0
    if vtype in ("email", "phone", "date", "hours") and vtype not in allowed:
        return 0.05  # Prevent binding email/phone/date to an incompatible label
    return 0.35


def _split_glued_label_before_email(text: str) -> tuple[str | None, str | None]:
    """Generically split OCR-fused contact/email label glued ahead of `@domain`."""
    em_m = re.search(r"([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})", text)
    if not em_m:
        return None, None
    token = em_m.group(1)
    local, dom = token.split("@", 1)
    for stem in ("bearbeiter/in", "bearbeiterin", "bearbeterin", "sachbearbeiter", "auskunft"):
        nstem = stem.replace("/", "")
        for plen in range(max(6, len(nstem) - 2), min(len(local), len(nstem) + 4)):
            pref = re.sub(r"[^a-z]", "", local[:plen].lower())
            if _levenshtein(pref, nstem) <= 3 and len(local) - plen >= 4:
                return "E-Mail Bearbeiter/in", f"{local[plen:]}@{dom}"
    return None, None


def _crop_reocr_tesseract_deu(image_bytes: bytes, polygon: list[list[float]]) -> tuple[str, float]:
    """Crop bbox with padding, upscale 2.5x, and retry via Tesseract deu when available."""
    if not polygon:
        return "", 0.0
    try:
        import io

        import pytesseract
        from PIL import Image

        xs = [float(p[0]) for p in polygon if len(p) >= 2]
        ys = [float(p[1]) for p in polygon if len(p) >= 2]
        if not xs or not ys:
            return "", 0.0
        with Image.open(io.BytesIO(image_bytes)) as img:
            w, h = img.size
            pad_x = max(12, int((max(xs) - min(xs)) * 0.12))
            pad_y = max(10, int((max(ys) - min(ys)) * 0.35))
            box = (
                max(0, int(min(xs)) - pad_x),
                max(0, int(min(ys)) - pad_y),
                min(w, int(max(xs)) + pad_x),
                min(h, int(max(ys)) + pad_y),
            )
            crop = img.crop(box)
            up = crop.resize((max(1, int(crop.width * 2.5)), max(1, int(crop.height * 2.5))))
            txt = pytesseract.image_to_string(up, lang="deu", config="--psm 6")
            return re.sub(r"\s+", " ", txt).strip(), 0.88 if txt.strip() else 0.0
    except Exception:
        return "", 0.0


def _untangle_kv_and_hours(
    lines: list[OcrLine],
    raw_boxes: list[OcrLine],
    *,
    image_bytes: bytes | None = None,
) -> tuple[list[OcrLine], dict[str, str], list[KeyValuePair], list[dict[str, Any]], list[str]]:
    """Pair label/value columns geometrically by y-overlap + type compatibility & repair hours."""
    kv: dict[str, str] = {}
    kv_structured: list[KeyValuePair] = []
    unresolved_kv: list[dict[str, Any]] = []
    notices: list[str] = []

    kv_labels = _get_kv_label_patterns()
    if any(b.polygon for b in raw_boxes):
        # Classify label vs candidate value boxes on each page
        label_cands: list[tuple[int, OcrLine, str, str, float]] = []
        label_indices: set[int] = set()
        for i, box in enumerate(raw_boxes):
            if not box.polygon:
                continue
            disp, canon, lconf = _fuzzy_match_kv_label(box.text, kv_labels)
            if disp is None and box.text.strip().endswith(":"):
                raw_k = box.text.strip().rstrip(": ")
                disp, canon, lconf = raw_k, raw_k.lower().replace(" ", "_"), 0.80
            if disp and canon:
                label_cands.append((i, box, disp, canon, lconf))
                label_indices.add(i)

        value_cands: list[tuple[int, OcrLine, str]] = []
        for j, box in enumerate(raw_boxes):
            if j in label_indices or not box.polygon:
                continue
            ctxt = box.text.strip()
            if len(ctxt) < 2 or not any(ch.isalnum() for ch in ctxt):
                continue
            value_cands.append((j, box, _infer_kv_value_type(ctxt)))

        matched_vals: set[int] = set()
        # Sort labels top-to-bottom within page
        label_cands.sort(
            key=lambda item: (item[1].page, _box_metrics(item[1])[2], _box_metrics(item[1])[0])
        )

        for lbl_idx, lbl_box, disp_lbl, canon_key, lconf in label_cands:
            lx0, lx1, ly0, ly1, lh = _box_metrics(lbl_box)
            lyc = (ly0 + ly1) / 2.0
            scored: list[tuple[float, int, OcrLine, str]] = []
            for val_idx, val_box, vtype in value_cands:
                if val_idx in matched_vals or val_box.page != lbl_box.page:
                    continue
                vx0, _vx1, vy0, vy1, vh = _box_metrics(val_box)
                vyc = (vy0 + vy1) / 2.0
                if vx0 < lx1 - 6.0:
                    continue
                dx = vx0 - lx1
                dy = abs(vyc - lyc)
                if dx > max(lh * 16.0, 380.0) or dy > max(max(lh, vh) * 1.1, 22.0):
                    continue
                t_compat = _kv_type_compatibility(canon_key, vtype)
                if t_compat < 0.15:
                    continue
                y_score = max(0.0, 1.0 - dy / max(max(lh, vh) * 1.1, 22.0))
                x_score = max(0.0, 1.0 - max(0.0, dx) / 380.0)
                total_score = round((y_score * 0.50 + t_compat * 0.40 + x_score * 0.10) * lconf, 3)
                if total_score >= 0.45:
                    scored.append((total_score, val_idx, val_box, vtype))

            if scored:
                scored.sort(key=lambda x: x[0], reverse=True)
                best_score, best_vidx, best_val, best_vtype = scored[0]
                matched_vals.add(best_vidx)
                vx0, _vx1, _vy0, vy1, vh = _box_metrics(best_val)
                val_parts = [best_val.text.strip()]
                attached_lids = [lbl_box.line_id, best_val.line_id]
                cur_bottom = vy1
                for k, cont, cont_type in value_cands:
                    if k in matched_vals or k == lbl_idx or cont.page != lbl_box.page:
                        continue
                    cx0, _cx1, cy0, cy1, ch = _box_metrics(cont)
                    cyc = (cy0 + cy1) / 2.0
                    # Do NOT steal a continuation box next to its own label on the same row
                    has_row_label = any(
                        oi != lbl_idx
                        and o_lbl.page == cont.page
                        and abs(((_box_metrics(o_lbl)[2] + _box_metrics(o_lbl)[3]) / 2.0) - cyc)
                        <= max(ch, _box_metrics(o_lbl)[4]) * 0.70
                        for oi, o_lbl, _, _, _ in label_cands
                    )
                    if has_row_label:
                        continue
                    if (
                        abs(cx0 - vx0) <= 32.0
                        and 0.0 <= (cy0 - cur_bottom) <= max(vh * 1.4, 24.0)
                        and _kv_type_compatibility(canon_key, cont_type) >= 0.65
                    ):
                        val_parts.append(cont.text.strip())
                        attached_lids.append(cont.line_id)
                        matched_vals.add(k)
                        cur_bottom = cy1
                joined_val = " ".join(val_parts)
                is_ambig = len(scored) > 1 and (scored[0][0] - scored[1][0]) < 0.08
                kv_structured.append(
                    KeyValuePair(
                        label=disp_lbl,
                        canonical_key=canon_key,
                        value=joined_val,
                        line_ids=attached_lids,
                        pairing_confidence=best_score,
                        ambiguous=is_ambig,
                        value_type=best_vtype,
                    )
                )
                if disp_lbl not in kv:
                    kv[disp_lbl] = joined_val

        # Track unresolved info-block / value-column values rather than forcing wrong labels
        all_max_x = max((_box_metrics(b)[1] for b in raw_boxes if b.polygon), default=0.0)
        all_max_y = max((_box_metrics(b)[3] for b in raw_boxes if b.polygon), default=0.0)
        kv_val_xs = [_box_metrics(raw_boxes[v])[0] for v in matched_vals if raw_boxes[v].polygon]
        kv_val_ys = [_box_metrics(raw_boxes[v])[3] for v in matched_vals if raw_boxes[v].polygon]
        col_x_min = min(kv_val_xs) if kv_val_xs else all_max_x * 0.55
        kv_y_max = max(kv_val_ys) + 90.0 if kv_val_ys else all_max_y * 0.42
        for val_idx, val_box, vtype in value_cands:
            if val_idx in matched_vals:
                continue
            vx0, _vx1, vy0, _vy1, _vh = _box_metrics(val_box)
            in_kv_band = (
                val_box.page == 1
                and vx0 >= min(col_x_min - 32.0, all_max_x * 0.55)
                and vy0 <= max(kv_y_max, all_max_y * 0.42)
            )
            if (
                in_kv_band
                and vtype in ("plate_or_id", "date", "phone", "email")
                and any(ch.isdigit() for ch in val_box.text)
            ):
                unresolved_kv.append(
                    {
                        "label": "Info Block Value",
                        "value": val_box.text.strip(),
                        "line_id": val_box.line_id,
                        "value_type": vtype,
                    }
                )

    # 2. Repair fused KV/vehicle lines & validate Öffnungszeiten
    fixed_lines: list[OcrLine] = []
    pending_orphan_code: str | None = None
    for idx, ln in enumerate(lines):
        t = ln.text.strip()
        glued_lbl, glued_email = _split_glued_label_before_email(t)
        if glued_lbl and glued_email:
            t = f"{glued_lbl}: {glued_email}"
            kv[glued_lbl] = glued_email
            kv_structured.append(
                KeyValuePair(
                    label=glued_lbl,
                    canonical_key="email",
                    value=glued_email,
                    line_ids=[ln.line_id],
                    pairing_confidence=0.82,
                    value_type="email",
                )
            )
            notices.append(f"[{ln.line_id}] Separated fused contact e-mail label and value.")

        # Reattach generic short orphan alphanumeric token to adjacent `Fahrzeugtyp:` line
        if (
            re.fullmatch(r"[A-Z0-9]{2,6}", t)
            and idx + 1 < len(lines)
            and "fahrzeugtyp" in lines[idx + 1].text.lower()
        ):
            pending_orphan_code = t
            continue
        if (
            "fahrzeugtyp:" in t.lower()
            and pending_orphan_code is not None
            and not re.search(r"fahrzeugtyp:\s*[A-Z0-9]{2,}", t, re.I)
        ):
            t = re.sub(r"(Fahrzeugtyp\s*:)", rf"\1 {pending_orphan_code}", t, flags=re.I)
            kv["Fahrzeugtyp"] = pending_orphan_code
            notices.append(
                f"[{ln.line_id}] Reassigned orphaned token '{pending_orphan_code}' to Fahrzeugtyp."
            )
            pending_orphan_code = None

        # Validate Öffnungszeiten (use paired geometric KV value if available before failing)
        if re.search(r"(?:Öffnungszeiten|Sprechzeiten|fnszeiten)", t, re.I):
            paired_h = kv.get("Öffnungszeiten", "")
            next_cont = (
                lines[idx + 1].text
                if idx + 1 < len(lines)
                and re.search(
                    r"\b(?:Mo|Di|Mi|Do|Fr|Sa|So|Termine)\b|\d{1,2}:\d{2}", lines[idx + 1].text, re.I
                )
                else ""
            )
            combined_hours = f"{t} {next_cont}".strip()
            if paired_h and _VALID_HOURS_RE.search(paired_h):
                if ln.confidence < 0.85:
                    notices.append(
                        f"[{ln.line_id}] Opening hours low OCR confidence ({ln.confidence:.2f}); "
                        "verify weekday times."
                    )
            elif ln.confidence < 0.85 or not _VALID_HOURS_RE.search(combined_hours):
                reocr_txt, reocr_conf = (
                    _crop_reocr_tesseract_deu(image_bytes, ln.polygon)
                    if image_bytes and ln.polygon
                    else ("", 0.0)
                )
                if reocr_txt and reocr_conf >= 0.85 and _VALID_HOURS_RE.search(reocr_txt):
                    t = f"Öffnungszeiten: {reocr_txt}"
                    kv["Öffnungszeiten"] = reocr_txt
                    notices.append(
                        f"[{ln.line_id}] Re-OCR improved opening hours crop via Tesseract deu."
                    )
                else:
                    t = "Öffnungszeiten: [opening hours unclear in scan]"
                    kv["Öffnungszeiten"] = "[opening hours unclear in scan]"
                    notices.append(
                        f"[{ln.line_id}] Opening hours unreadable ({ln.confidence:.2f}); "
                        "marked [opening hours unclear in scan]."
                    )
            else:
                cleaned_h = re.sub(
                    r"^(?:Öffnungszeiten|Sprechzeiten|fnszeiten)\s*[:#]?\s*",
                    "",
                    combined_hours,
                    flags=re.I,
                )
                kv.setdefault("Öffnungszeiten", cleaned_h)

        # Populate kv dict from cleanly separated `Label: Value` lines
        for part in t.split(" | "):
            for disp, _canon, pat, _syns in kv_labels:
                km = re.match(rf"^\s*(?:{pat.pattern})\s*[:#]?\s+(.+)$", part, re.I)
                if km and disp not in kv:
                    kv[disp] = km.group(1).strip()
                    break

        fixed_lines.append(ln.model_copy(update={"text": t}))

    return fixed_lines, kv, kv_structured, unresolved_kv, notices


def _reflow_german_paragraphs(lines: list[OcrLine]) -> str:
    """Reflow soft-wrapped body prose into complete sentences while keeping KV/header blocks."""
    out_blocks: list[str] = []
    buf: list[str] = []
    structured_blocks = {
        "letterhead",
        "return_address",
        "address_window",
        "info_block",
        "subject",
        "salutation",
        "closing",
        "table",
        "bank_block",
        "enclosures",
        "footer",
    }

    def _flush() -> None:
        if buf:
            out_blocks.append(" ".join(buf))
            buf.clear()

    for ln in lines:
        txt = ln.text.strip()
        if not txt:
            continue
        if (ln.block_id in structured_blocks) or "|" in txt:
            _flush()
            out_blocks.append(txt)
            continue
        buf.append(txt)
        if txt.endswith((".", "!", "?", ":")):
            _flush()
    _flush()
    return "\n".join(out_blocks)


def reconstruct_layout(
    *,
    raw_lines: list[OcrLine] | None = None,
    raw_text: str | None = None,
    ocr_boxes: list[Any] | None = None,
    image_bytes: bytes | None = None,
) -> LayoutResult:
    """Reconstruct reading order, word spacing, tables, blocks, and `[L001]` line index."""
    seed_lines: list[OcrLine] = list(raw_lines or [])
    if not seed_lines and ocr_boxes:
        for idx, item in enumerate(ocr_boxes, start=1):
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                pts = [[float(p[0]), float(p[1])] for p in item[0]] if item[0] else []
                conf = float(item[2]) if len(item) >= 3 else 0.9
                seed_lines.append(
                    OcrLine(line_id=f"R{idx:03d}", text=str(item[1]), polygon=pts, confidence=conf)
                )
    if not seed_lines and raw_text:
        seed_lines = [
            OcrLine(line_id=f"R{idx:03d}", text=ln.strip(), confidence=0.95)
            for idx, ln in enumerate(raw_text.splitlines(), start=1)
            if ln.strip()
        ]

    # Drop vertical rotated (~90-deg) margin strips before horizontal row grouping
    non_vertical: list[OcrLine] = []
    margin_meta: list[str] = []
    dropped_junk: list[str] = []
    dropped_records: list[DroppedLineRecord] = []
    for ln in seed_lines:
        if _is_rotated_vertical_box(ln):
            txt_s = ln.text.strip()
            margin_meta.append(txt_s)
            dropped_junk.append(txt_s)
            dropped_records.append(
                DroppedLineRecord(
                    line_id=ln.line_id,
                    text=txt_s,
                    confidence=ln.confidence,
                    filter_name="rotated_margin",
                    reason="vertical (~90-deg) margin stamp or control number strip",
                )
            )
        else:
            non_vertical.append(ln)

    # Strip mobile translation watermarks & phone/chat UI chrome before layout grouping
    non_overlay, overlay_dropped = filter_overlay_lines(non_vertical)
    for ov_ln, ov_reason in overlay_dropped:
        dropped_junk.append(ov_ln.text.strip())
        dropped_records.append(
            DroppedLineRecord(
                line_id=ov_ln.line_id,
                text=ov_ln.text.strip(),
                confidence=ov_ln.confidence,
                filter_name="overlay_ui_chrome",
                reason=ov_reason,
            )
        )

    # Split top two-column header before horizontal row joining so left/right boxes stay separate
    horizontal_lines = _rebuild_columns_then_rows(non_overlay)
    split_cols = _split_unrelated_two_column_clusters(horizontal_lines)
    untangled_lines, kv_pairs, kv_structured, unresolved_kv, kv_notices = _untangle_kv_and_hours(
        split_cols, non_vertical, image_bytes=image_bytes
    )
    unhyphenated = _join_hyphenated_lines(untangled_lines)

    page_max_y_pre = max((_box_metrics(ln)[3] for ln in unhyphenated if ln.polygon), default=0.0)
    kept: list[OcrLine] = []
    total_pre = max(len(unhyphenated), 1)
    for pre_idx, line in enumerate(unhyphenated):
        y_rat = (
            ((_box_metrics(line)[2] + _box_metrics(line)[3]) / 2.0 / page_max_y_pre)
            if page_max_y_pre > 0.0 and line.polygon
            else (pre_idx / total_pre)
        )
        should_drop, fname, reason, meta = _classify_junk_line(
            line.text, confidence=line.confidence, y_ratio=y_rat
        )
        if should_drop:
            dropped_junk.append(line.text)
            dropped_records.append(
                DroppedLineRecord(
                    line_id=line.line_id,
                    text=line.text,
                    confidence=line.confidence,
                    filter_name=fname,
                    reason=reason,
                )
            )
            if meta:
                margin_meta.append(meta)
            continue
        cleaned_txt = _FILE_URI_RE.sub("", line.text).strip()
        if cleaned_txt:
            kept.append(line.model_copy(update={"text": cleaned_txt}))

    # Deduplicate repeated headers/footers across multi-page letters
    deduped_kept, dedup_notices = _deduplicate_repeated_page_furniture(kept)

    # Assign final monotonic IDs (`L001` single-page, `P1-L001` multi-page) & DIN 5008 block types
    multi_page = len({ln.page for ln in deduped_kept}) > 1
    page_max_y: dict[int, float] = {}
    for ln in deduped_kept:
        if ln.polygon:
            _, _, _, y1, _ = _box_metrics(ln)
            page_max_y[ln.page] = max(page_max_y.get(ln.page, 0.0), y1)

    final_lines: list[OcrLine] = []
    blocks_map: dict[str, list[OcrLine]] = {}
    per_page_count: dict[int, int] = {}
    total = len(deduped_kept)
    for idx, line in enumerate(deduped_kept, start=1):
        per_page_count[line.page] = per_page_count.get(line.page, 0) + 1
        lid = f"P{line.page}-L{per_page_count[line.page]:03d}" if multi_page else f"L{idx:03d}"
        max_py = page_max_y.get(line.page, 0.0)
        y_ratio = (
            ((_box_metrics(line)[2] + _box_metrics(line)[3]) / 2.0 / max_py)
            if max_py > 0.0 and line.polygon
            else ((idx - 1) / max(total, 1))
        )
        btype = _classify_block_type(line.text, idx - 1, total, y_ratio=y_ratio)
        final_line = line.model_copy(update={"line_id": lid, "block_id": btype})
        final_lines.append(final_line)
        blocks_map.setdefault(btype, []).append(final_line)

    blocks = [
        LayoutBlock(block_id=btype, block_type=btype, lines=blines)
        for btype, blines in blocks_map.items()
    ]
    tables = _extract_structured_tables(final_lines)
    merged_amounts, table_notices = _detect_and_merge_split_eur_tables(final_lines)
    has_back_ref = any(ln.block_id == "back_page_notice" for ln in final_lines)
    clean_text = "\n".join(line.text for line in final_lines)
    reflowed_text = _reflow_german_paragraphs(final_lines)
    numbered_text = "\n".join(f"[{line.line_id}] {line.text}" for line in final_lines)

    return LayoutResult(
        clean_german_text=clean_text,
        clean_german_reflowed=reflowed_text,
        numbered_german_text=numbered_text,
        lines=final_lines,
        blocks=blocks,
        tables=tables,
        key_values=kv_pairs,
        kv_pairs_structured=kv_structured,
        unresolved_kv_values=unresolved_kv,
        merged_table_amounts=merged_amounts,
        table_notices=[*kv_notices, *dedup_notices, *table_notices],
        margin_metadata=margin_meta,
        dropped_junk=dropped_junk,
        dropped_line_records=dropped_records,
        has_back_page_reference=has_back_ref,
    )
