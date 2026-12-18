"""Generate ScanLingo's team-shareable Technical Design & Plan Approval Word (.docx)."""

from __future__ import annotations

import io
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from docx import Document
from docx.document import Document as DocxDocument
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Inches, Pt, RGBColor
from PIL import Image, ImageDraw, ImageFont

INK = RGBColor(0x14, 0x1A, 0x21)
MUTED = RGBColor(0x47, 0x52, 0x5E)
PINE = RGBColor(0x1B, 0x4D, 0x3E)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
WARN_INK = RGBColor(0x92, 0x40, 0x0E)

HEX_PINE = "1B4D3E"
HEX_TINT = "E8F1EE"
HEX_PAPER = "F7F6F2"
HEX_BORDER = "DEDAD0"
HEX_WARN_BG = "FEF3C7"
HEX_WARN_BORDER = "D97706"


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\arialbd.ttf"]
        if bold
        else [r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\arial.ttf"]
    )
    for font_path in candidates:
        if Path(font_path).is_file():
            return ImageFont.truetype(font_path, size=size)
    return ImageFont.load_default()


def render_architecture_diagram_png() -> bytes:
    """Render a crisp orthogonal flowchart with diamonds, cylinders, and zero overlaps."""
    w, h = 2400, 1740
    bg = "#F7F6F2"
    img = Image.new("RGB", (w, h), bg)
    draw = ImageDraw.Draw(img)

    font_title = _load_font(36, bold=True)
    font_sub = _load_font(22, bold=False)
    font_head = _load_font(24, bold=True)
    font_body = _load_font(20, bold=False)
    font_diam = _load_font(21, bold=True)
    font_lbl = _load_font(18, bold=True)

    def draw_centered_lines(
        cx: int, start_y: int, lines: Sequence[str], font: Any, fill: str, line_h: int = 27
    ) -> None:
        y_curr = start_y
        for line in lines:
            bbox = draw.textbbox((0, 0), line, font=font)
            tw = bbox[2] - bbox[0]
            draw.text((cx - tw // 2, y_curr), line, fill=fill, font=font)
            y_curr += line_h

    def draw_pill(box: tuple[int, int, int, int], title: str, subtitle: str) -> None:
        x1, y1, x2, y2 = box
        radius = (y2 - y1) // 2
        draw.rounded_rectangle(
            [x1, y1, x2, y2], radius=radius, fill="#1B4D3E", outline="#143B2F", width=3
        )
        cx = (x1 + x2) // 2
        draw_centered_lines(cx, y1 + 16, [title], font_head, "#FFFFFF")
        draw_centered_lines(cx, y1 + 50, [subtitle], font_body, "#E8F1EE")

    def draw_rect_box(
        box: tuple[int, int, int, int],
        title: str,
        lines: Sequence[str],
        fill: str = "#FFFFFF",
        outline: str = "#1B4D3E",
        title_color: str = "#1B4D3E",
    ) -> None:
        x1, y1, x2, y2 = box
        draw.rounded_rectangle([x1, y1, x2, y2], radius=14, fill=fill, outline=outline, width=3)
        draw.text((x1 + 20, y1 + 14), title, fill=title_color, font=font_head)
        y_curr = y1 + 52
        for line in lines:
            draw.text((x1 + 20, y_curr), line, fill="#141A21", font=font_body)
            y_curr += 28

    def draw_diamond(cx: int, cy: int, hw: int, hh: int, lines: Sequence[str]) -> None:
        pts = [(cx, cy - hh), (cx + hw, cy), (cx, cy + hh), (cx - hw, cy)]
        draw.polygon(pts, fill="#E8F1EE", outline="#1B4D3E")
        draw.line([*pts, pts[0]], fill="#1B4D3E", width=4)
        total_h = len(lines) * 26
        draw_centered_lines(cx, cy - total_h // 2 - 2, lines, font_diam, "#141A21", line_h=26)

    def draw_cylinder(box: tuple[int, int, int, int], title: str, lines: Sequence[str]) -> None:
        x1, y1, x2, y2 = box
        cap_h = 38
        draw.ellipse([x1, y2 - cap_h, x2, y2], fill="#FFFFFF", outline=None)
        draw.rectangle([x1, y1 + cap_h // 2, x2, y2 - cap_h // 2], fill="#FFFFFF")
        draw.arc([x1, y2 - cap_h, x2, y2], start=0, end=180, fill="#1B4D3E", width=3)
        draw.line([(x1, y1 + cap_h // 2), (x1, y2 - cap_h // 2)], fill="#1B4D3E", width=3)
        draw.line([(x2, y1 + cap_h // 2), (x2, y2 - cap_h // 2)], fill="#1B4D3E", width=3)
        draw.ellipse([x1, y1, x2, y1 + cap_h], fill="#E8F1EE", outline="#1B4D3E", width=3)
        draw.text((x1 + 24, y1 + cap_h + 14), title, fill="#1B4D3E", font=font_head)
        y_curr = y1 + cap_h + 54
        for line in lines:
            draw.text((x1 + 24, y_curr), line, fill="#141A21", font=font_body)
            y_curr += 30

    def draw_orthogonal(
        pts: Sequence[tuple[int, int]],
        label: str = "",
        label_pos: tuple[int, int] | None = None,
        color: str = "#1B4D3E",
        halo: bool = False,
    ) -> None:
        if halo:
            draw.line(list(pts), fill=bg, width=14)
        draw.line(list(pts), fill=color, width=4)
        x1, y1 = pts[-2]
        x2, y2 = pts[-1]
        if abs(y2 - y1) >= abs(x2 - x1):
            if y2 > y1:
                draw.polygon([(x2, y2), (x2 - 9, y2 - 15), (x2 + 9, y2 - 15)], fill=color)
            else:
                draw.polygon([(x2, y2), (x2 - 9, y2 + 15), (x2 + 9, y2 + 15)], fill=color)
        elif x2 > x1:
            draw.polygon([(x2, y2), (x2 - 15, y2 - 9), (x2 - 15, y2 + 9)], fill=color)
        else:
            draw.polygon([(x2, y2), (x2 + 15, y2 - 9), (x2 + 15, y2 + 9)], fill=color)

        if label and label_pos:
            lx, ly = label_pos
            bbox = draw.textbbox((0, 0), label, font=font_lbl)
            tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
            pad_x, pad_y = 10, 5
            draw.rounded_rectangle(
                [
                    lx - tw // 2 - pad_x,
                    ly - th // 2 - pad_y,
                    lx + tw // 2 + pad_x,
                    ly + th // 2 + pad_y,
                ],
                radius=6,
                fill=bg,
                outline="#DEDAD0",
                width=2,
            )
            draw.text((lx - tw // 2, ly - th // 2 - 2), label, fill=color, font=font_lbl)

    # Header
    draw.text(
        (70, 24),
        "ScanLingo — End-to-End Architecture & Data Flow (German -> English)",
        fill="#141A21",
        font=font_title,
    )
    draw.text(
        (70, 70),
        "Target Scale: ~100 GB Data | 1,000-2,000 Concurrent Users | "
        "16 GB Local Dev Compatible | Future Phase: Multi-Language",
        fill="#47525E",
        font=font_sub,
    )

    # ROW 1: User -> LB -> Diamond(Rate/Auth) -> Reject 429/401
    draw_pill((80, 145, 430, 235), "User Upload / Web", "German Letter Photo or PDF")
    draw_rect_box(
        (540, 130, 1140, 250),
        "1. L7 Load Balancer (Nginx / Envoy)",
        [
            "TLS 1.3 + HSTS + CSP + 20 MB Body Cap",
            "least_conn Routing O(1) | Health /api/v1/ready",
        ],
        fill="#E8F1EE",
    )
    draw_diamond(1465, 190, 185, 68, ["Rate Limit (O(1))", "& Auth OK?"])
    draw_rect_box(
        (1810, 140, 2290, 240),
        "Reject: HTTP 429 / 401",
        ["Drop flood or invalid auth before API"],
        fill="#FEE2E2",
        outline="#B91C1C",
        title_color="#991B1B",
    )

    # ROW 2: Frontend -> FastAPI -> Diamond(Magic Bytes) -> Reject 400/413
    draw_rect_box(
        (80, 345, 550, 495),
        "2A. Next.js UI (3-4 Replicas)",
        [
            "Operate UI: German OCR & English",
            "Download English (.txt / .md / .docx)",
            "Calls FastAPI via HTTPS REST / SSE",
        ],
    )
    draw_rect_box(
        (730, 345, 1340, 495),
        "2B. FastAPI API Pool (4-8 Workers)",
        [
            "Stream Upload 64 KB + SHA-256 O(N)",
            "Return 202 Accepted < 50 ms",
            "Stream SSE via Redis Pub/Sub",
        ],
    )
    draw_diamond(1670, 420, 190, 72, ["Magic Bytes", "& PDF Safe?"])
    draw_rect_box(
        (1980, 365, 2320, 475),
        "Reject: 400 / 413",
        ["Spoofed MIME, Bomb, JS-PDF"],
        fill="#FEE2E2",
        outline="#B91C1C",
        title_color="#991B1B",
    )

    # ROW 3: Redis Queue -> OpenCV & German OCR -> Diamond(AI Mode) -> Local Ollama / Cloud API
    draw_rect_box(
        (80, 620, 550, 775),
        "3A. Redis Queue & Pub/Sub",
        [
            "ARQ Job Queue (O(1) Enqueue)",
            "SSE Progress Events (No Pinning)",
            "Token-Bucket Counters O(1)",
        ],
    )
    draw_rect_box(
        (680, 620, 1240, 775),
        "3B. OpenCV + German OCR",
        [
            "Deskew, CLAHE, EXIF Strip, 2048px Cap",
            "PyMuPDF / RapidOCR / Tesseract deu",
            "Optional: Keyvan/german-ocr-3.1 VLM",
        ],
    )
    draw_diamond(1530, 697, 175, 72, ["AI Mode:", "Ollama vs API?"])
    draw_rect_box(
        (1820, 580, 2290, 675),
        "Local Ollama (Zero API Key)",
        ["qwen2.5:3b | 16 GB RAM Safe | $0 Cost"],
        fill="#E8F1EE",
    )
    draw_rect_box(
        (1820, 720, 2290, 815),
        "Cloud API (Gemini / OpenAI)",
        ["Project/Org Key + PII Redact Masker"],
        fill="#FFFFFF",
    )

    # ROW 4: User End Pill <- Exporter <- Diamond(Validation) <- Translate/Extract | Warning below
    draw_pill((80, 965, 510, 1065), "User Downloads & Triage", "English Doc + Actions + Deadlines")
    draw_rect_box(
        (660, 945, 1140, 1085),
        "4C. English & Doc Exporter",
        [
            "Render UTF-8 .txt / .md / .docx",
            "Phase 4: Exact Template PDF/DOCX",
        ],
    )
    draw_diamond(1440, 1015, 180, 70, ["Quote & Date", "Valid?"])
    draw_rect_box(
        (1740, 945, 2290, 1085),
        "4A. Translate & Extract JSON",
        [
            "German -> Simple English (temp=0)",
            "Actions, Deadlines, Keywords, Risks",
        ],
    )
    draw_rect_box(
        (1240, 1135, 1640, 1220),
        "Flag Warning Notice",
        ["Surface verify badge in UI"],
        fill="#FEF3C7",
        outline="#D97706",
        title_color="#92400E",
    )

    # ROW 5: Cylinders (Metadata DB & Binary Object Storage)
    draw_cylinder(
        (80, 1280, 1140, 1595),
        "5A. Metadata Database (~7 GB of 100 GB)",
        [
            "Dev / 16 GB Local: SQLite in WAL Mode (PRAGMA journal_mode=WAL)",
            "Prod (1,000-2,000 Users): PostgreSQL 16 Primary + Read Replica",
            "PgBouncer Pool (2,000 app conns -> 80-120 DB conns)",
            "Monthly RANGE Partitions + Keyset Cursor O(log N + k)",
            "GIN Indexes on Keywords & Full-Text Search",
        ],
    )
    draw_cylinder(
        (1260, 1280, 2290, 1595),
        "5B. Binary Object Storage (~93 GB of 100 GB)",
        [
            "Dev / 16 GB Local: UUID-Keyed Local Volume (LocalStorageBackend)",
            "Prod (100 GB): MinIO Distributed S3 (4+ Node Erasure Coding)",
            "Raw Scans (~85 GB) + Exported DOCX/PDF (~8 GB)",
            "Server-Side Encryption (SSE-KMS) + Lifecycle TTL Purge",
            "O(1) RAM 64 KB Streaming & Pre-Signed Downloads",
        ],
    )

    # Footer Scope Banner
    draw.rounded_rectangle(
        [80, 1635, 2290, 1705], radius=12, fill="#FFFFFF", outline="#47525E", width=2
    )
    draw_centered_lines(
        1185,
        1654,
        [
            "Active Scope (v1.0): German (de) -> English (en)   |   "
            "Future Expansion: Multi-Language Selector (Arabic RTL, Spanish, Polish, Top 20)"
        ],
        font_head,
        "#141A21",
    )

    # --- ORTHOGONAL ROUTING (Vertical DB corridor first, then horizontal with clean halos) ---
    # FastAPI -> Metadata DB along open corridor x=610 (zero box collisions)
    draw_orthogonal(
        [(730, 455), (610, 455), (610, 1280)],
        label="Cursor Read",
        label_pos=(610, 865),
        color="#47525E",
    )

    # Row 1 horizontal
    draw_orthogonal([(430, 190), (540, 190)], label="HTTPS", label_pos=(485, 165))
    draw_orthogonal([(1140, 190), (1280, 190)], label="Verify", label_pos=(1210, 165))
    draw_orthogonal([(1650, 190), (1810, 190)], label="NO", label_pos=(1730, 165), color="#B91C1C")

    # Row 1 Diamond YES -> Row 2 Frontend & FastAPI via gutter y=292
    draw.line([(1465, 258), (1465, 292)], fill="#1B4D3E", width=4)
    draw.line([(315, 292), (1465, 292)], fill="#1B4D3E", width=4)
    draw_orthogonal([(315, 292), (315, 345)], label="YES: /* UI", label_pos=(315, 292))
    draw_orthogonal([(1035, 292), (1035, 345)], label="YES: /api/v1/*", label_pos=(1035, 292))

    # Row 2 horizontal (Next.js -> FastAPI -> Magic Diamond -> Reject)
    draw_orthogonal([(550, 395), (730, 395)], label="REST / SSE", label_pos=(640, 368), halo=True)
    draw_orthogonal([(1340, 420), (1480, 420)], label="Validate", label_pos=(1410, 395))
    draw_orthogonal(
        [(1860, 420), (1980, 420)], label="FAIL", label_pos=(1920, 395), color="#B91C1C"
    )

    # Row 2 Magic Diamond PASS -> gutter y=535 -> Left to Redis & Right to Object Storage
    draw.line([(1670, 492), (1670, 535)], fill="#1B4D3E", width=4)
    draw.line([(315, 535), (2355, 535)], fill="#1B4D3E", width=4)
    draw_orthogonal(
        [(315, 535), (315, 620)], label="PASS: Enqueue O(1)", label_pos=(315, 535), halo=True
    )
    draw_orthogonal(
        [(2355, 535), (2355, 1435), (2290, 1435)],
        label="Store Raw UUID",
        label_pos=(2030, 535),
    )

    # Row 3 horizontal (Redis -> OpenCV -> AI Diamond -> Local / API)
    draw_orthogonal([(550, 697), (680, 697)], label="Pop Job", label_pos=(615, 670), halo=True)
    draw_orthogonal([(1240, 697), (1355, 697)], label="OCR Text", label_pos=(1297, 670))
    draw.line([(1705, 697), (1760, 697)], fill="#1B4D3E", width=4)
    draw.line([(1760, 627), (1760, 767)], fill="#1B4D3E", width=4)
    draw_orthogonal([(1760, 627), (1820, 627)], label="Local", label_pos=(1760, 595))
    draw_orthogonal([(1760, 767), (1820, 767)], label="API", label_pos=(1760, 800))

    # Row 3 Local/API -> Row 4 Translate & Extract JSON (gutter x=2320)
    draw.line([(2290, 627), (2320, 627), (2320, 865)], fill="#1B4D3E", width=4)
    draw.line([(2290, 767), (2320, 767)], fill="#1B4D3E", width=4)
    draw_orthogonal(
        [(2320, 865), (2015, 865), (2015, 945)], label="LLM Output", label_pos=(2165, 865)
    )

    # Row 4 S-curve right-to-left (Translate -> Valid? -> Exporter -> User)
    draw_orthogonal([(1740, 1015), (1620, 1015)], label="Verify", label_pos=(1680, 988))
    draw_orthogonal([(1260, 1015), (1140, 1015)], label="PASS", label_pos=(1200, 988))
    draw_orthogonal([(660, 1015), (510, 1015)], label="Deliver", label_pos=(585, 988), halo=True)
    draw_orthogonal(
        [(1440, 1085), (1440, 1135)], label="MISMATCH", label_pos=(1525, 1108), color="#B45309"
    )

    # Row 4 Exporter -> Metadata DB & Binary Object Storage
    draw_orthogonal([(900, 1085), (900, 1280)], label="Save JSON & Status", label_pos=(900, 1190))
    draw_orthogonal(
        [(1020, 1085), (1020, 1248), (1775, 1248), (1775, 1280)],
        label="Put DOCX / TXT",
        label_pos=(1410, 1248),
    )

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _set_cell_shading(cell: Any, hex_color: str) -> None:
    shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hex_color}"/>')
    cell._tc.get_or_add_tcPr().append(shading)


def _set_cell_margins(
    cell: Any, top: int = 85, bottom: int = 85, left: int = 120, right: int = 120
) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    tc_mar = OxmlElement("w:tcMar")
    for side, val in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
        node = OxmlElement(f"w:{side}")
        node.set(qn("w:w"), str(val))
        node.set(qn("w:type"), "dxa")
        tc_mar.append(node)
    tc_pr.append(tc_mar)


def _set_table_borders(table: Any, border_hex: str = HEX_BORDER) -> None:
    tbl_pr = table._tbl.tblPr
    borders = parse_xml(
        f"<w:tblBorders {nsdecls('w')}>"
        f'<w:top w:val="single" w:sz="6" w:space="0" w:color="{border_hex}"/>'
        f'<w:bottom w:val="single" w:sz="6" w:space="0" w:color="{border_hex}"/>'
        f'<w:left w:val="single" w:sz="4" w:space="0" w:color="{border_hex}"/>'
        f'<w:right w:val="single" w:sz="4" w:space="0" w:color="{border_hex}"/>'
        f'<w:insideH w:val="single" w:sz="4" w:space="0" w:color="{border_hex}"/>'
        f'<w:insideV w:val="single" w:sz="4" w:space="0" w:color="{border_hex}"/>'
        f"</w:tblBorders>"
    )
    tbl_pr.append(borders)


def _set_row_flags(row: Any, is_header: bool = False) -> None:
    tr_pr = row._tr.get_or_add_trPr()
    tr_pr.append(OxmlElement("w:cantSplit"))
    if is_header:
        tr_pr.append(OxmlElement("w:tblHeader"))


def _add_page_number_fields(paragraph: Any) -> None:
    """Append 'Page X of Y' fields cleanly into a footer paragraph."""
    r1 = paragraph.add_run("Page ")
    r1.font.size = Pt(8.5)
    r1.font.color.rgb = MUTED

    for field_name, suffix in (("PAGE", " of "), ("NUMPAGES", "")):
        fld_begin = OxmlElement("w:fldChar")
        fld_begin.set(qn("w:fldCharType"), "begin")
        instr = OxmlElement("w:instrText")
        instr.set(qn("xml:space"), "preserve")
        instr.text = f" {field_name} "
        fld_sep = OxmlElement("w:fldChar")
        fld_sep.set(qn("w:fldCharType"), "separate")
        fld_end = OxmlElement("w:fldChar")
        fld_end.set(qn("w:fldCharType"), "end")

        r_fld = paragraph.add_run()
        r_fld.font.size = Pt(8.5)
        r_fld.font.color.rgb = MUTED
        r_fld._r.append(fld_begin)
        r_fld._r.append(instr)
        r_fld._r.append(fld_sep)
        r_fld._r.append(fld_end)
        if suffix:
            r_suf = paragraph.add_run(suffix)
            r_suf.font.size = Pt(8.5)
            r_suf.font.color.rgb = MUTED


def _add_heading_1(doc: DocxDocument, text: str) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(16)
    p.paragraph_format.space_after = Pt(6)
    p.paragraph_format.keep_with_next = True
    p_pr = p._p.get_or_add_pPr()
    p_bdr = parse_xml(
        f"<w:pBdr {nsdecls('w')}>"
        f'<w:bottom w:val="single" w:sz="8" w:space="4" w:color="{HEX_PINE}"/>'
        f"</w:pBdr>"
    )
    p_pr.append(p_bdr)
    run = p.add_run(text)
    run.bold = True
    run.font.size = Pt(14)
    run.font.color.rgb = PINE


def _add_heading_2(doc: DocxDocument, text: str) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(11)
    p.paragraph_format.space_after = Pt(4)
    p.paragraph_format.keep_with_next = True
    run = p.add_run(text)
    run.bold = True
    run.font.size = Pt(11.5)
    run.font.color.rgb = INK


def _add_body(doc: DocxDocument, text: str) -> None:
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(6)
    p.paragraph_format.line_spacing = 1.15
    run = p.add_run(text)
    run.font.size = Pt(10)
    run.font.color.rgb = INK


def _add_bullet(doc: DocxDocument, lead: str, rest: str) -> None:
    p = doc.add_paragraph(style="List Bullet")
    p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    p.paragraph_format.space_before = Pt(1)
    p.paragraph_format.space_after = Pt(3)
    p.paragraph_format.line_spacing = 1.12
    r_lead = p.add_run(lead)
    r_lead.bold = True
    r_lead.font.size = Pt(10)
    r_lead.font.color.rgb = INK
    r_rest = p.add_run(rest)
    r_rest.font.size = Pt(10)
    r_rest.font.color.rgb = INK


def _add_callout(doc: DocxDocument, title: str, body: str, warn: bool = False) -> None:
    tbl = doc.add_table(rows=1, cols=1)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    cell = tbl.cell(0, 0)
    cell.width = Inches(6.8)
    _set_cell_shading(cell, HEX_WARN_BG if warn else HEX_TINT)
    _set_cell_margins(cell, top=110, bottom=110, left=160, right=160)
    _set_table_borders(tbl, HEX_WARN_BORDER if warn else HEX_PINE)
    _set_row_flags(tbl.rows[0], is_header=False)

    p = cell.paragraphs[0]
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(3)
    r_t = p.add_run(title + "\n")
    r_t.bold = True
    r_t.font.size = Pt(10)
    r_t.font.color.rgb = WARN_INK if warn else PINE
    r_b = p.add_run(body)
    r_b.font.size = Pt(9.5)
    r_b.font.color.rgb = INK

    spacer = doc.add_paragraph()
    spacer.paragraph_format.space_before = Pt(0)
    spacer.paragraph_format.space_after = Pt(4)


def _add_styled_table(
    doc: DocxDocument,
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    col_widths: Sequence[float],
    right_align_cols: set[int] | None = None,
    center_align_cols: set[int] | None = None,
) -> None:
    right_cols = right_align_cols or set()
    center_cols = center_align_cols or set()
    tbl = doc.add_table(rows=1 + len(rows), cols=len(headers))
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    _set_table_borders(tbl, HEX_BORDER)

    hdr_row = tbl.rows[0]
    _set_row_flags(hdr_row, is_header=True)
    for c_idx, title in enumerate(headers):
        cell = hdr_row.cells[c_idx]
        cell.width = Inches(col_widths[c_idx])
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        _set_cell_shading(cell, HEX_PINE)
        _set_cell_margins(cell, top=90, bottom=90, left=100, right=100)
        p = cell.paragraphs[0]
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(0)
        if c_idx in right_cols:
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        elif c_idx in center_cols:
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        else:
            p.alignment = WD_ALIGN_PARAGRAPH.LEFT
        run = p.add_run(title)
        run.bold = True
        run.font.size = Pt(9)
        run.font.color.rgb = WHITE

    for r_idx, row_vals in enumerate(rows):
        row = tbl.rows[r_idx + 1]
        _set_row_flags(row, is_header=False)
        bg = HEX_PAPER if r_idx % 2 == 1 else "FFFFFF"
        for c_idx, val in enumerate(row_vals):
            cell = row.cells[c_idx]
            cell.width = Inches(col_widths[c_idx])
            cell.vertical_alignment = WD_ALIGN_VERTICAL.TOP
            _set_cell_shading(cell, bg)
            _set_cell_margins(cell, top=75, bottom=75, left=100, right=100)
            p = cell.paragraphs[0]
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.line_spacing = 1.1
            if c_idx in right_cols:
                p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            elif c_idx in center_cols:
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            else:
                p.alignment = WD_ALIGN_PARAGRAPH.LEFT
            run = p.add_run(val)
            run.font.size = Pt(8.8)
            run.font.color.rgb = INK

    spacer = doc.add_paragraph()
    spacer.paragraph_format.space_before = Pt(0)
    spacer.paragraph_format.space_after = Pt(4)


def build_tdd_docx(output_path: Path) -> Path:
    """Build and write the ScanLingo Technical Design & Plan Approval .docx file."""
    doc = Document()

    section = doc.sections[0]
    section.page_width = Inches(8.5)
    section.page_height = Inches(11.0)
    section.left_margin = Inches(0.85)
    section.right_margin = Inches(0.85)
    section.top_margin = Inches(0.8)
    section.bottom_margin = Inches(0.8)
    section.different_first_page_header_footer = True

    normal_style = doc.styles["Normal"]
    normal_style.font.name = "Segoe UI"
    normal_style.font.size = Pt(10)
    normal_style.font.color.rgb = INK

    hdr_p = section.header.paragraphs[0]
    hdr_p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    hdr_run = hdr_p.add_run("ScanLingo — Technical Design & Plan Approval Document (v1.0-RC2)")
    hdr_run.font.size = Pt(8.5)
    hdr_run.font.color.rgb = MUTED

    ftr_tbl = section.footer.add_table(rows=1, cols=2, width=Inches(6.8))
    ftr_tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    p_left = ftr_tbl.cell(0, 0).paragraphs[0]
    p_left.alignment = WD_ALIGN_PARAGRAPH.LEFT
    r_left = p_left.add_run("SCANLINGO-TDD-001 | Internal Engineering & Stakeholder Review")
    r_left.font.size = Pt(8.5)
    r_left.font.color.rgb = MUTED
    p_right = ftr_tbl.cell(0, 1).paragraphs[0]
    p_right.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    _add_page_number_fields(p_right)

    p_title = doc.add_paragraph()
    p_title.paragraph_format.space_before = Pt(4)
    p_title.paragraph_format.space_after = Pt(4)
    r_title = p_title.add_run("ScanLingo — Technical Design & Plan Approval Document")
    r_title.bold = True
    r_title.font.size = Pt(20)
    r_title.font.color.rgb = PINE

    p_sub = doc.add_paragraph()
    p_sub.paragraph_format.space_after = Pt(10)
    r_sub = p_sub.add_run(
        "German Correspondence OCR, Plain-English Translation, "
        "Structured Intelligence Extraction & Scalable Enterprise Architecture"
    )
    r_sub.font.size = Pt(11.5)
    r_sub.font.color.rgb = MUTED

    _add_heading_1(doc, "1. Document Metadata & Team Approval Sign-Off")
    _add_styled_table(
        doc,
        headers=("Attribute", "Specification"),
        rows=(
            (
                "Document ID / Version",
                "SCANLINGO-TDD-001 | v1.0-RC2 (Pending Team Plan Approval)",
            ),
            (
                "Active Language Scope",
                "1 Language Pair: German (de) -> English (en); Multi-Lang later",
            ),
            ("Target Scale", "~100 GB Active Data  |  1,000–2,000 Concurrent Users"),
            ("Workstation Profile", "16 GB RAM Safe Mode (1 worker, 2048px Image Cap)"),
            ("Application Stack", "Python 3.12+ (FastAPI, SQLAlchemy 2.0) + Next.js (TS)"),
            ("Database & Storage", "SQLite WAL (Dev) -> PostgreSQL 16 + PgBouncer + MinIO"),
            ("AI / OCR Posture", "Dual-Mode: Local Ollama + RapidOCR OR Cloud API Key"),
            (
                "Repository Status",
                "Local workspace initialized (Phases 1-3 done); Git unbound",
            ),
        ),
        col_widths=(2.1, 4.7),
    )

    _add_heading_2(doc, "Team Sign-Off Matrix")
    _add_styled_table(
        doc,
        headers=("Role", "Reviewer", "Review Scope", "Decision", "Notes / Signature"),
        rows=(
            ("Solution Lead", "[Assign Lead]", "Architecture, LB, Complexity", "[ ] Approved", ""),
            (
                "Backend & Data Lead",
                "[Assign DBA]",
                "FastAPI, 100 GB Postgres & MinIO",
                "[ ] Approved",
                "",
            ),
            (
                "Security Lead",
                "[Assign Sec]",
                "Upload Firewall, API Keys, GDPR",
                "[ ] Approved",
                "",
            ),
            (
                "Frontend & UX Lead",
                "[Assign UX]",
                "Operate UI, Downloads, A11y",
                "[ ] Approved",
                "",
            ),
            (
                "Product Owner",
                "[Assign PO]",
                "German Letter Scope & Templates",
                "[ ] Approved",
                "",
            ),
        ),
        col_widths=(1.5, 1.15, 1.85, 0.95, 1.35),
        center_align_cols={3},
    )

    _add_heading_1(doc, "2. Executive Summary & Business Problem")
    _add_body(
        doc,
        "Physical German business letters, tax notices (Finanzamt), health/insurance letters "
        "(Krankenkasse), supplier invoices, and legal notices arrive daily on desks. Manually "
        "reading dense bureaucratic German, translating it into plain English, extracting "
        "deadlines and action points, and assembling formatted reports is slow and risks costly "
        "missed deadlines.",
    )
    _add_bullet(
        doc,
        "1. Hardened Upload / Camera Capture: ",
        "Users snap a desk photo or upload JPEG, PNG, WebP, or PDF (max 20 MB), validated via "
        "magic bytes with automatic EXIF GPS stripping.",
    )
    _add_bullet(
        doc,
        "2. Image Rescue & German OCR: ",
        "OpenCV corrects orientation, skew, lighting contrast, and 2048px size cap; OCR extracts "
        "German text (ä, ö, ü, ß, DD.MM.YYYY dates, EUR amounts, reference numbers).",
    )
    _add_bullet(
        doc,
        "3. Simple English Translation + Download: ",
        "Translates German into clear, everyday English and exposes one-click Download English "
        "buttons (.txt, .md, .docx).",
    )
    _add_bullet(
        doc,
        "4. Structured Intelligence Extraction: ",
        "Extracts context summary, action points, deadlines, keywords, business problems/risks, "
        "and parties/references/amounts anchored to verbatim German source quotes.",
    )
    _add_bullet(
        doc,
        "5. Exact-Format Deliverable Generation (Phase 4): ",
        "Populates the organization's exact approved .docx / .pdf report template.",
    )

    _add_heading_1(doc, "3. Language Scope (v1.0 Single Pair & Future Expansion)")
    _add_callout(
        doc,
        "Current Release Scope: Strictly German (de) -> English (en)",
        "v1.0 focuses solely on German-to-English accuracy (äöüß, DD.MM.YYYY -> ISO dates, "
        "German EUR currency 1.250,50 €, masked IBANs, Aktenzeichen/Rechnungsnummer). "
        "Multi-language expansion (upfront Source->Target selector adding Arabic RTL, Spanish, "
        "Polish, French, and Top 20 languages via PaddleOCR/Surya/Argos) is deferred to a "
        "subsequent phase once v1.0 templates and scaling are signed off.",
    )

    _add_heading_1(doc, "4. Requirements & Scope Boundaries")
    _add_styled_table(
        doc,
        headers=("Track", "Status", "Included Capabilities"),
        rows=(
            (
                "Phases 1–3 Baseline",
                "Implemented",
                "FastAPI /api/v1/ REST API, SQLite WAL + UUID local storage, magic-byte/EXIF/"
                "PDF-JS upload firewall, OpenCV 2048px rescue, Dual Ollama/API LLM, English "
                ".txt/.md/.docx download, deterministic German validator, Next.js UI + E2E.",
            ),
            (
                "Phase 4 (Doc Templates)",
                "Awaiting Samples",
                "Exact-format .docx/.pdf generator (docxtpl + WeasyPrint) matching user templates.",
            ),
            (
                "Phase 5 (Prod Scale)",
                "Next (On Approval)",
                "Argon2id + HttpOnly JWT auth/RBAC, Nginx/Envoy L7 LB, Redis + ARQ workers, "
                "PostgreSQL 16 + PgBouncer + MinIO S3 production deployment.",
            ),
            (
                "Future Multi-Language",
                "Deferred",
                "Upfront Source->Target selector (Arabic RTL, Spanish, Polish, Top 20).",
            ),
        ),
        col_widths=(1.45, 1.15, 4.2),
        center_align_cols={1},
    )

    _add_heading_2(doc, "Non-Functional Requirements (Scale, RAM & Accuracy)")
    _add_styled_table(
        doc,
        headers=("NFR", "Metric", "Target Threshold", "Enforcement Mechanism"),
        rows=(
            (
                "NFR-01",
                "Concurrency",
                "1,000–2,000 active (~400–800 req/s)",
                "L7 LB + PgBouncer + ARQ",
            ),
            (
                "NFR-02",
                "Storage Volume",
                "~100 GB (~85 GB raw, ~8 GB docs)",
                "MinIO S3 + Postgres partitions",
            ),
            (
                "NFR-03",
                "HTTP Latency",
                "< 50 ms upload ack; < 100 ms reads",
                "Async offload + keyset cursors",
            ),
            (
                "NFR-04",
                "16 GB Local RAM",
                "Zero OOM on dev workstation",
                "2048px cap, 1 worker, 60s TTL",
            ),
            (
                "NFR-05",
                "Accuracy Trust",
                "Zero invented deadlines/amounts",
                "temp=0, null-guess, quote check",
            ),
            (
                "NFR-06",
                "Security / GDPR",
                "Zero secret leaks; full purge",
                "SecretStr, RLS, DELETE purge",
            ),
        ),
        col_widths=(0.75, 1.2, 2.35, 2.5),
    )

    _add_heading_1(doc, "5. High-Level Architecture, Load Balancing & Time Complexity")
    _add_body(
        doc,
        "The flowchart below shows the exact orthogonal data flow across L7 Load Balancing, "
        "Upload Firewall diamonds, Redis queueing, OpenCV/OCR, Dual AI Routing (Local Ollama vs. "
        "Cloud API Key), deterministic validation, and 100 GB PostgreSQL + MinIO persistence.",
    )

    diag_bytes = render_architecture_diagram_png()
    p_img = doc.add_paragraph()
    p_img.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_img.paragraph_format.space_before = Pt(4)
    p_img.paragraph_format.space_after = Pt(6)
    p_img.add_run().add_picture(io.BytesIO(diag_bytes), width=Inches(6.75))

    _add_heading_2(doc, "Algorithmic Time & Space Complexity Matrix")
    _add_styled_table(
        doc,
        headers=(
            "Operation",
            "Time Complexity",
            "Memory Complexity",
            "Production Scaling Guarantee",
        ),
        rows=(
            (
                "Edge Rate Limit (Redis Lua)",
                "O(1)",
                "O(U_active) < 1 MB",
                "Blocks bursts pre-FastAPI",
            ),
            (
                "Streaming Upload + SHA-256",
                "O(N_bytes)",
                "O(1) (64 KB buf)",
                "No whole-file RAM buffer",
            ),
            (
                "Keyset Document Pagination",
                "O(log N + k)",
                "O(k) (k <= 50)",
                "Composite idx; no OFFSET",
            ),
            ("Full-Text Search", "O(m log N)", "O(k)", "PostgreSQL GIN tsvector/JSONB"),
            (
                "OpenCV Deskew & Cleanup",
                "O(W * H) <= 2048^2",
                "O(1) (~16 MB)",
                "Caps 48 MP photos cleanly",
            ),
            (
                "Worker Queue (M/M/c)",
                "O(L*S) + O(T)",
                "O(1) per worker",
                "24-32 slots keep wait < 2s",
            ),
            (
                "Artifact Download Stream",
                "O(N_bytes)",
                "O(1) (64 KB buf)",
                "Flat API RAM on exports",
            ),
        ),
        col_widths=(1.85, 1.25, 1.35, 2.35),
        center_align_cols={1, 2},
    )

    _add_heading_1(doc, "6. Tech Stack & Verified GitHub Components")
    _add_styled_table(
        doc,
        headers=("Layer", "Selected Technologies", "GitHub / Reference Ecosystem"),
        rows=(
            (
                "Frontend UI",
                "Next.js 15, React 19, TypeScript strict",
                "Decoupled REST/SSE; Impeccable",
            ),
            (
                "Backend API",
                "Python 3.12+, FastAPI, Pydantic v2",
                "real-time-translation (modular split)",
            ),
            (
                "Image Rescue",
                "OpenCV (CLAHE/deskew) + Pillow",
                "anzalks/loctran (dual-pass contrast)",
            ),
            (
                "German OCR",
                "RapidOCR, Tesseract deu, PyMuPDF, VLM",
                "Keyvanhardani/german-ocr, docling",
            ),
            ("Translation/NLP", "Local Ollama (qwen2.5:3b) + Cloud API", "clusterzx/paperless-ai"),
            ("Doc Rendering", "python-docx / docxtpl + WeasyPrint", "UTF-8 .txt, .md, .docx, .pdf"),
            (
                "Data & Infra",
                "SQLite WAL -> Postgres 16 + MinIO + LB",
                "Zero-rewrite SQLAlchemy + Storage",
            ),
        ),
        col_widths=(1.2, 2.75, 2.85),
    )

    _add_heading_1(doc, "7. API Keys, Credentials, Quotas & Cost Architecture")
    _add_body(
        doc,
        "ScanLingo supports three runtime profiles via .env (pydantic-settings SecretStr). "
        "API keys are never committed to source control, never logged, and never sent to React.",
    )
    _add_styled_table(
        doc,
        headers=(
            "Provider Mode",
            "Required Env / Key Config",
            "Rate Limits & Quotas",
            "Privacy & Cost",
        ),
        rows=(
            (
                "1. Local Ollama (Zero Key)",
                "LLM_PROVIDER=ollama\nOLLAMA_BASE_URL\n"
                "OLLAMA_MODEL=qwen2.5:3b\nOLLAMA_KEEP_ALIVE=60s",
                "Bounded by RAM/GPU only (1 worker on 16 GB dev; N GPU workers in prod)",
                "$0 per-token cost; 100% on-prem residency (strict GDPR)",
            ),
            (
                "2. Google Gemini / Vertex AI",
                "LLM_PROVIDER=api\nAPI_PROVIDER_TYPE=gemini\n"
                "LLM_API_KEY=<project_key>\nLLM_API_MODEL=gemini-2.5-flash",
                "RPM, TPM & RPD enforced per GCP Project (shared across keys); paid tier for prod",
                "Vertex AI / paid GCP excludes training; IAM, VPC-SC, CMEK",
            ),
            (
                "3. OpenAI-Compatible API",
                "LLM_PROVIDER=api\nAPI_PROVIDER_TYPE=openai_compatible\n"
                "LLM_API_BASE_URL\nLLM_API_KEY=<project_sk>",
                "Org & Project-scoped keys; paid spend tiers with hard budget caps",
                "Zero data retention on API/Enterprise; SOC 2; per-token",
            ),
        ),
        col_widths=(1.35, 1.95, 1.75, 1.75),
    )
    _add_callout(
        doc,
        "Mandatory API Key Governance Controls",
        "1) Separate Dev, Staging, and Production keys with spend alerts and rotation. "
        "2) Enable PII_REDACT_BEFORE_EXTERNAL_API=true to mask IBANs, emails, and tax IDs "
        "before calling external Cloud APIs. 3) Workers apply jittered backoff on HTTP 429.",
        warn=True,
    )

    _add_heading_1(doc, "8. Database & 100 GB Storage Management")
    _add_callout(
        doc,
        "Architectural Guardrail: SQLite vs. Multi-Replica Load Balancers",
        "SQLite WAL is strictly scoped to local dev and single-node deployments. Under a "
        "multi-node load balancer with 1,000-2,000 concurrent users and 100 GB of data, "
        "replicas cannot share a SQLite file over network storage, and storing raw images "
        "as SQLite BLOBs causes vacuum bloat. Changing DATABASE_URL and STORAGE_BACKEND "
        "switches cleanly to PostgreSQL + MinIO.",
        warn=True,
    )
    _add_bullet(
        doc,
        "PostgreSQL 16 + PgBouncer (~7 GB Metadata & Indexes): ",
        "PgBouncer transaction pooling multiplexes 2,000 app connections to 80-120 DB connections. "
        "Read queries route to a Streaming Read Replica. Monthly RANGE partitions on documents and "
        "audit_logs enable O(1) partition drops, backed by pgBackRest continuous WAL archiving.",
    )
    _add_bullet(
        doc,
        "MinIO Distributed S3 (~93 GB Raw Scans & Exported Docs): ",
        "4+ node erasure coding with SSE-KMS encryption, randomized UUID keys "
        "(tenants/{owner}/raw/{yyyy}/{mm}/{uuid}.bin), and lifecycle TTL rules.",
    )

    _add_heading_1(doc, "9. Defense-in-Depth Security & Privacy Layers")
    _add_styled_table(
        doc,
        headers=("Layer", "Threats Mitigated", "Enforced Controls"),
        rows=(
            (
                "1. Edge / WAF",
                "DDoS, Slowloris, brute force",
                "TLS 1.3, HSTS, CORS, CSP, Redis O(1) rate limit",
            ),
            (
                "2. Upload Firewall",
                "Polyglots, bombs, PDF JS, GPS",
                "Magic bytes, MAX_IMAGE_PIXELS, PDF /JS block, EXIF strip",
            ),
            (
                "3. Identity & Isolation",
                "Unauthorized access, IDOR",
                "Argon2id, HttpOnly Secure cookies, owner_id + RLS",
            ),
            (
                "4. AI & XSS Defense",
                "Prompt injection, stored XSS",
                "<untrusted_letter_ocr> delimiters, Pydantic, escaping",
            ),
            (
                "5. Audit & GDPR",
                "Unmonitored access, retention",
                "Immutable audit_logs; DELETE purges DB + S3 binaries",
            ),
        ),
        col_widths=(1.4, 1.85, 3.55),
    )

    _add_heading_1(doc, "10. Stage-Gated Team Review & Next Implementation Phases")
    _add_styled_table(
        doc,
        headers=("Stage / Phase", "Scope & Objectives", "Exit Gate for Progression"),
        rows=(
            (
                "Review Stage 1: Baseline",
                "Distribute SCANLINGO-TDD-001 (.docx & .md) to engineering, security, and product",
                "Stakeholders have v1.0-RC2 access",
            ),
            (
                "Review Stage 2: Audit",
                "Validate 100 GB LB/DB/MinIO sizing, API key tier, and German->English scope",
                "Review comments logged and triaged",
            ),
            (
                "Review Stage 3: Sign-Off",
                "Lock v1.0, confirm API key posture, collect German samples & exact template",
                "Signed approval table in Section 1",
            ),
            (
                "Next: Phase 4 (Doc Gen)",
                "Implement exact-format .docx / .pdf template renderer matching user samples",
                "Zero unrendered tags; UTF-8 ok",
            ),
            (
                "Next: Phase 5 (Prod Scale)",
                "Deploy Auth/RBAC, Nginx LB, Redis + ARQ workers, Postgres 16 + MinIO stack",
                "Security, load & E2E VERDICT: PASS",
            ),
            (
                "Future: Multi-Language",
                "Expand to upfront Source->Target selector (Arabic RTL, Spanish, Polish, Top 20)",
                "Multi-script OCR & RTL E2E green",
            ),
        ),
        col_widths=(1.75, 3.05, 2.0),
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(output_path))
    return output_path


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    target = root / "docs" / "ScanLingo_Technical_Design_Document.docx"
    written = build_tdd_docx(target)
    print(f"Generated {written} ({written.stat().st_size} bytes)")
