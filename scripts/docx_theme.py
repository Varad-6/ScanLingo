"""Shared ScanLingo Word (.docx) styling helpers matching our editorial pine/paper aesthetic."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from docx import Document
from docx.document import Document as DocxDocument
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Inches, Pt, RGBColor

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


def set_cell_shading(cell: Any, hex_color: str) -> None:
    """Apply solid background fill to a docx table cell."""
    shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hex_color}"/>')
    cell._tc.get_or_add_tcPr().append(shading)


def set_cell_margins(
    cell: Any, top: int = 85, bottom: int = 85, left: int = 120, right: int = 120
) -> None:
    """Apply explicit internal padding (in dxa twips) to a docx table cell."""
    tc_pr = cell._tc.get_or_add_tcPr()
    tc_mar = OxmlElement("w:tcMar")
    for side, val in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
        node = OxmlElement(f"w:{side}")
        node.set(qn("w:w"), str(val))
        node.set(qn("w:type"), "dxa")
        tc_mar.append(node)
    tc_pr.append(tc_mar)


def set_table_borders(table: Any, border_hex: str = HEX_BORDER) -> None:
    """Set consistent light hairline borders across all edges of a table."""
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


def set_row_flags(row: Any, is_header: bool = False) -> None:
    """Prevent mid-row page splits and repeat header rows cleanly across page breaks."""
    tr_pr = row._tr.get_or_add_trPr()
    tr_pr.append(OxmlElement("w:cantSplit"))
    if is_header:
        tr_pr.append(OxmlElement("w:tblHeader"))


def add_page_number_fields(paragraph: Any) -> None:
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


def configure_base_doc(header_title: str, footer_label: str) -> DocxDocument:
    """Create an initialized US-Letter Word document with ScanLingo headers and footers."""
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
    hdr_run = hdr_p.add_run(header_title)
    hdr_run.font.size = Pt(8.5)
    hdr_run.font.color.rgb = MUTED

    ftr_tbl = section.footer.add_table(rows=1, cols=2, width=Inches(6.8))
    ftr_tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    p_left = ftr_tbl.cell(0, 0).paragraphs[0]
    p_left.alignment = WD_ALIGN_PARAGRAPH.LEFT
    r_left = p_left.add_run(footer_label)
    r_left.font.size = Pt(8.5)
    r_left.font.color.rgb = MUTED
    p_right = ftr_tbl.cell(0, 1).paragraphs[0]
    p_right.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    add_page_number_fields(p_right)
    return doc


def add_title_banner(doc: DocxDocument, category_tag: str, title: str, subtitle: str) -> None:
    """Render clean document title block with category tag and pine accent divider."""
    p_tag = doc.add_paragraph()
    p_tag.paragraph_format.space_before = Pt(2)
    p_tag.paragraph_format.space_after = Pt(2)
    r_tag = p_tag.add_run(category_tag.upper())
    r_tag.bold = True
    r_tag.font.size = Pt(9)
    r_tag.font.color.rgb = PINE

    p_title = doc.add_paragraph()
    p_title.paragraph_format.space_before = Pt(0)
    p_title.paragraph_format.space_after = Pt(4)
    r_title = p_title.add_run(title)
    r_title.bold = True
    r_title.font.size = Pt(21)
    r_title.font.color.rgb = INK

    p_sub = doc.add_paragraph()
    p_sub.paragraph_format.space_before = Pt(0)
    p_sub.paragraph_format.space_after = Pt(10)
    r_sub = p_sub.add_run(subtitle)
    r_sub.font.size = Pt(10.5)
    r_sub.font.color.rgb = MUTED


def add_heading_1(doc: DocxDocument, text: str) -> None:
    """Add major section heading with bottom pine underline."""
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


def add_heading_2(doc: DocxDocument, text: str) -> None:
    """Add sub-section heading."""
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(11)
    p.paragraph_format.space_after = Pt(4)
    p.paragraph_format.keep_with_next = True
    run = p.add_run(text)
    run.bold = True
    run.font.size = Pt(11.5)
    run.font.color.rgb = INK


def add_body(doc: DocxDocument, text: str) -> None:
    """Add left-aligned body paragraph with comfortable line spacing."""
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(6)
    p.paragraph_format.line_spacing = 1.15
    run = p.add_run(text)
    run.font.size = Pt(10)
    run.font.color.rgb = INK


def add_bullet(doc: DocxDocument, lead: str, rest: str) -> None:
    """Add bulleted item with bold lead-in phrase."""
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


def add_callout(doc: DocxDocument, title: str, body: str, warn: bool = False) -> None:
    """Add shaded callout box (pine tint for notes/info, amber tint for warnings)."""
    tbl = doc.add_table(rows=1, cols=1)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    cell = tbl.cell(0, 0)
    cell.width = Inches(6.8)
    set_cell_shading(cell, HEX_WARN_BG if warn else HEX_TINT)
    set_cell_margins(cell, top=110, bottom=110, left=160, right=160)
    set_table_borders(tbl, HEX_WARN_BORDER if warn else HEX_PINE)
    set_row_flags(tbl.rows[0], is_header=False)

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


def add_styled_table(
    doc: DocxDocument,
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    col_widths: Sequence[float],
    right_align_cols: set[int] | None = None,
    center_align_cols: set[int] | None = None,
) -> None:
    """Add bordered, zebra-striped table with repeating header row."""
    right_cols = right_align_cols or set()
    center_cols = center_align_cols or set()
    tbl = doc.add_table(rows=1 + len(rows), cols=len(headers))
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    set_table_borders(tbl, HEX_BORDER)

    hdr_row = tbl.rows[0]
    set_row_flags(hdr_row, is_header=True)
    for c_idx, title in enumerate(headers):
        cell = hdr_row.cells[c_idx]
        cell.width = Inches(col_widths[c_idx])
        cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
        set_cell_shading(cell, HEX_PINE)
        set_cell_margins(cell, top=90, bottom=90, left=100, right=100)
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
        set_row_flags(row, is_header=False)
        bg = HEX_PAPER if r_idx % 2 == 1 else "FFFFFF"
        for c_idx, val in enumerate(row_vals):
            cell = row.cells[c_idx]
            cell.width = Inches(col_widths[c_idx])
            cell.vertical_alignment = WD_ALIGN_VERTICAL.TOP
            set_cell_shading(cell, bg)
            set_cell_margins(cell, top=75, bottom=75, left=100, right=100)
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
