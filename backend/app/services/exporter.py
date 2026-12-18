"""English translation & Exact Correspondence Report exporter (.txt, .md, .docx, .pdf)."""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from docx import Document as DocxDocument
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls
from docx.shared import Inches, Pt, RGBColor
from fpdf import FPDF

from app.schemas.document import DocumentResponse
from app.services.privacy import mask_sensitive_text
from app.services.translator import sweep_leaked_placeholders

_INK = RGBColor(0x14, 0x1A, 0x21)
_MUTED = RGBColor(0x47, 0x52, 0x5E)
_PINE = RGBColor(0x1B, 0x4D, 0x3E)
_WHITE = RGBColor(0xFF, 0xFF, 0xFF)
_HEX_PINE = "1B4D3E"
_HEX_PAPER = "F7F6F2"
_HEX_BORDER = "DEDAD0"
_HEX_WARN_BG = "FEF3C7"


@dataclass(frozen=True)
class ExportArtifact:
    """Generated downloadable file payload."""

    filename: str
    media_type: str
    content: bytes


def _safe_stem(original_filename: str) -> str:
    stem = original_filename.rsplit(".", 1)[0] if "." in original_filename else original_filename
    return stem or "scanlingo_letter"


def _clean_text_out(val: str, *, include_sensitive: bool = False) -> str:
    """Enforce final placeholder leak gate and unified privacy masking across exports."""
    cleaned, _ = sweep_leaked_placeholders(val)
    return mask_sensitive_text(cleaned, include_sensitive=include_sensitive)


def _format_bank_line(iban: str, bank_name: str | None, bic: str | None, holder: str | None) -> str:
    details = [p for p in (holder, bank_name, f"BIC {bic}" if bic else None) if p and p != "-"]
    if details:
        return f"{iban} ({', '.join(details)})"
    return iban


def _build_metadata_rows(
    doc: DocumentResponse, *, include_sensitive: bool = False
) -> list[tuple[str, str]]:
    """Build unified reference metadata rows shared across DOCX and PDF correspondence reports."""
    assert doc.extraction is not None
    intel = doc.extraction.intelligence
    parties = intel.parties
    corrected_set = set(parties.ocr_corrected_fields)

    def _mark(field_key: str, val: str) -> str:
        return f"{val} [OCR-corrected]" if field_key in corrected_set else val

    bank_summary = (
        "; ".join(
            _format_bank_line(
                iban,
                parties.bank_names[i] if i < len(parties.bank_names) else None,
                parties.bic_codes[i] if i < len(parties.bic_codes) else None,
                parties.bank_account_holder,
            )
            for i, iban in enumerate(parties.iban_masked)
        )
        if parties.iban_masked
        else "None found in letter"
    )
    office_contact_parts = [p for p in (parties.office, parties.contact_person) if p and p != "-"]
    bank_label = (
        "Authority bank details (no payment requested)"
        if parties.amount_due_eur is None and not parties.monetary_amounts
        else "Masked IBAN(s) & Bank(s)"
    )

    rows: list[tuple[str, str]] = [
        ("Document Type", parties.doc_label or parties.doc_type),
        ("Urgency & Pipeline Level", f"{parties.urgency_level.upper()} · {parties.pipeline_level}"),
        ("Sender / Authority", parties.sender or "None found in letter"),
        (
            "Office / Case Officer",
            " · ".join(office_contact_parts) if office_contact_parts else "None found in letter",
        ),
        ("Recipient", parties.recipient or "None found in letter"),
        ("Recipient Address", parties.recipient_address or "None found in letter"),
        ("Letter Date (ISO)", parties.letter_date_iso or "None found in letter"),
        (
            "Reference IDs (Az / Steuer)",
            ", ".join(parties.reference_numbers)
            if parties.reference_numbers
            else "None found in letter",
        ),
    ]
    if parties.vehicle_details is not None:
        vd = parties.vehicle_details
        vparts = [
            f"Make: {vd.make}" if vd.make else None,
            f"Type: {vd.vehicle_type}" if vd.vehicle_type else None,
            f"Class: {vd.vehicle_class}" if vd.vehicle_class else None,
            f"Plate: {vd.plate}" if vd.plate else None,
        ]
        rows.append(
            ("Vehicle Details", "; ".join(p for p in vparts if p) or "None found in letter")
        )
    elif parties.vehicle_plates:
        rows.append(("Vehicle Plates (Kennzeichen)", ", ".join(parties.vehicle_plates)))

    if parties.opening_hours:
        rows.append(("Opening Hours", parties.opening_hours))
    known_phones = [lp for lp in parties.labeled_phones if lp.role != "unknown"]
    if known_phones:
        ph_txt = "; ".join(f"{lp.label}: {lp.normalized}" for lp in known_phones)
        rows.append(("Telephone & Fax", ph_txt))
    elif parties.phones:
        rows.append(("Telephone", ", ".join(parties.phones)))
    if parties.emails:
        rows.append(("E-Mail(s)", _mark("emails", ", ".join(parties.emails))))
    if parties.urls:
        rows.append(("Website / URL(s)", ", ".join(parties.urls)))
    if parties.requested_documents_by_option and any(
        k != "General" for k in parties.requested_documents_by_option
    ):
        opt_parts = [
            f"{opt} requires: {', '.join(items)}"
            for opt, items in parties.requested_documents_by_option.items()
            if items
        ]
        if opt_parts:
            rows.append(("Requested Documents (by option)", " | ".join(opt_parts)))
    elif parties.requested_documents:
        rows.append(("Requested Documents", "; ".join(parties.requested_documents)))

    if parties.amount_due_eur is not None or parties.monetary_amounts:
        rows.extend(
            [
                (
                    "Payment Reference (Verwendungszweck)",
                    parties.payment_reference or "None found in letter",
                ),
                ("Creditor ID (Gläubiger-ID)", parties.creditor_id or "None found in letter"),
                (
                    "Normalized Monetary Amounts",
                    ", ".join(parties.monetary_amounts)
                    if parties.monetary_amounts
                    else "None found in letter",
                ),
            ]
        )
    rows.append((bank_label, bank_summary))
    if parties.payment_breakdown:
        bd = ", ".join(f"{k}: {v}" for k, v in parties.payment_breakdown.items())
        rows.append(("Payment Audit Breakdown", bd))
    if parties.citations:
        rows.append(("Legal Citations (§)", ", ".join(parties.citations)))
    if parties.portals:
        portal_strs = [
            f"{p.url} (Login: {p.login or 'N/A'}, PIN: {p.pin_masked or 'N/A'})"
            for p in parties.portals
        ]
        rows.append(("Online Service Portal(s)", "; ".join(portal_strs)))
    return [(k, _clean_text_out(v, include_sensitive=include_sensitive)) for k, v in rows]


def _shade_cell(cell: Any, hex_color: str) -> None:
    shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hex_color}"/>')
    cell._tc.get_or_add_tcPr().append(shading)


def _add_report_heading(word_doc: Any, text: str) -> None:
    p = word_doc.add_paragraph()
    p.paragraph_format.space_before = Pt(12)
    p.paragraph_format.space_after = Pt(4)
    p.paragraph_format.keep_with_next = True
    p_pr = p._p.get_or_add_pPr()
    p_bdr = parse_xml(
        f"<w:pBdr {nsdecls('w')}>"
        f'<w:bottom w:val="single" w:sz="6" w:space="3" w:color="{_HEX_PINE}"/>'
        f"</w:pBdr>"
    )
    p_pr.append(p_bdr)
    run = p.add_run(text)
    run.bold = True
    run.font.size = Pt(12.5)
    run.font.color.rgb = _PINE


def _add_report_table(
    word_doc: Any, headers: list[str], rows: list[list[str]], col_widths: list[float]
) -> None:
    tbl = word_doc.add_table(rows=1 + len(rows), cols=len(headers))
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    for c_idx, head in enumerate(headers):
        cell = tbl.rows[0].cells[c_idx]
        cell.width = Inches(col_widths[c_idx])
        _shade_cell(cell, _HEX_PINE)
        run = cell.paragraphs[0].add_run(head)
        run.bold = True
        run.font.size = Pt(9)
        run.font.color.rgb = _WHITE

    for r_idx, row_vals in enumerate(rows):
        bg = _HEX_PAPER if r_idx % 2 == 1 else "FFFFFF"
        for c_idx, val in enumerate(row_vals):
            cell = tbl.rows[r_idx + 1].cells[c_idx]
            cell.width = Inches(col_widths[c_idx])
            _shade_cell(cell, bg)
            run = cell.paragraphs[0].add_run(val)
            run.font.size = Pt(9)
            run.font.color.rgb = _INK


def _render_exact_report_docx(doc: DocumentResponse, *, include_sensitive: bool = False) -> bytes:
    """Render exact-format German Correspondence Triage Report as styled Word (.docx)."""
    assert doc.extraction is not None
    ext_data = doc.extraction
    intel = ext_data.intelligence

    def _co(txt: str) -> str:
        return _clean_text_out(txt, include_sensitive=include_sensitive)

    word_doc = DocxDocument()
    section = word_doc.sections[0]
    section.left_margin = Inches(0.8)
    section.right_margin = Inches(0.8)
    section.top_margin = Inches(0.75)
    section.bottom_margin = Inches(0.75)
    word_doc.styles["Normal"].font.name = "Segoe UI"
    word_doc.styles["Normal"].font.size = Pt(10)

    banner = word_doc.add_paragraph()
    r_kicker = banner.add_run("SCANLINGO EXACT-FORMAT CORRESPONDENCE REPORT (GERMAN -> ENGLISH)\n")
    r_kicker.bold = True
    r_kicker.font.size = Pt(8.5)
    r_kicker.font.color.rgb = _PINE

    r_title = banner.add_run(doc.original_filename)
    r_title.bold = True
    r_title.font.size = Pt(17)
    r_title.font.color.rgb = _INK

    meta_line = word_doc.add_paragraph()
    meta_line.alignment = WD_ALIGN_PARAGRAPH.LEFT
    r_meta = meta_line.add_run(
        f"Document ID: {doc.id} | OCR: {ext_data.ocr_engine_used} "
        f"({ext_data.ocr_confidence:.0%}) | LLM: {ext_data.model_used}"
    )
    r_meta.font.size = Pt(8.8)
    r_meta.font.color.rgb = _MUTED

    if intel.validation_warnings:
        warn_tbl = word_doc.add_table(rows=1, cols=1)
        warn_cell = warn_tbl.cell(0, 0)
        _shade_cell(warn_cell, _HEX_WARN_BG)
        wp = warn_cell.paragraphs[0]
        w_head = wp.add_run("Verification Notices:\n")
        w_head.bold = True
        w_head.font.size = Pt(9.5)
        w_body = wp.add_run("\n".join(f"• {w}" for w in intel.validation_warnings))
        w_body.font.size = Pt(9)

    _add_report_heading(word_doc, "1. Official Letter Metadata & Reference Numbers")
    _add_report_table(
        word_doc,
        ["Extracted Field", "Verified Value"],
        [[k, v] for k, v in _build_metadata_rows(doc, include_sensitive=include_sensitive)],
        [2.2, 4.7],
    )

    _add_report_heading(word_doc, "2. Executive Context & Risks & Consequences")
    if intel.overdue_banner:
        p_ovd = word_doc.add_paragraph()
        r_ovd = p_ovd.add_run(_co(intel.overdue_banner))
        r_ovd.bold = True
    word_doc.add_paragraph(_co(intel.summary_context or "None found in letter."))
    if intel.parties.consult_hint:
        p_hint = word_doc.add_paragraph(_co(intel.parties.consult_hint))
        p_hint.runs[0].italic = True
    if intel.business_problems:
        _add_report_table(
            word_doc,
            ["Severity", "Risks & Consequences", "German Source Quote"],
            [
                [
                    p.severity.upper(),
                    _co(p.issue),
                    _co(
                        f"{p.line_range}: {p.source_quote_de}"
                        if p.line_range and p.source_quote_de
                        else (p.source_quote_de or "None found in letter")
                    ),
                ]
                for p in intel.business_problems
            ],
            [0.9, 3.3, 2.7],
        )

    _add_report_heading(word_doc, "3. Deadlines & Actions")
    if intel.deadlines:
        _add_report_table(
            word_doc,
            ["Type", "Normalized Date / Window", "Original German", "Description"],
            [
                [
                    "Relative" if dl.is_relative else (dl.role or "Explicit"),
                    (
                        f"{dl.iso_date or 'Unclear'} ({dl.days_overdue}d overdue)"
                        if dl.is_overdue and dl.days_overdue
                        else (
                            dl.iso_date or ("See relative phrase" if dl.is_relative else "Unclear")
                        )
                    ),
                    dl.raw_german_date or "None found in letter",
                    dl.description,
                ]
                for dl in intel.deadlines
            ],
            [1.15, 1.55, 1.55, 2.65],
        )
    else:
        word_doc.add_paragraph("No deadlines detected in this correspondence.")

    if intel.action_points:
        action_rows: list[list[str]] = []
        for a in intel.action_points:
            parts = [a.title or a.action]
            for alt in a.alternatives:
                parts.append(f"• {alt}")
            for con in a.constraints:
                parts.append(f"Constraint: {con}")
            action_rows.append(
                [a.priority.upper(), _clean_text_out("\n".join(parts)), a.owner_hint or "Recipient"]
            )
        _add_report_table(
            word_doc,
            ["Priority", "Required Action & Options", "Owner Hint"],
            action_rows,
            [0.9, 4.6, 1.4],
        )

    if intel.keywords:
        _add_report_heading(word_doc, "4. Key Domain Terms (German -> English)")
        _add_report_table(
            word_doc,
            ["German Term", "English Meaning", "Category"],
            [[k.term_de, k.term_en, k.category] for k in intel.keywords],
            [2.4, 3.2, 1.3],
        )

    _add_report_heading(word_doc, "5. Complete Simple English Translation")
    for line in _co(ext_data.simple_english_text).splitlines():
        if line.strip():
            word_doc.add_paragraph(line)

    _add_report_heading(word_doc, "6. German text (OCR, cleaned)")
    for line in _co(ext_data.raw_german_text).splitlines():
        if line.strip():
            p_src = word_doc.add_paragraph()
            r_src = p_src.add_run(line)
            r_src.font.size = Pt(9)
            r_src.font.color.rgb = _MUTED
    if intel.ocr_corrections:
        _add_report_table(
            word_doc,
            ["Original OCR", "Corrected", "Reason", "Confidence"],
            [
                [c.original, c.corrected, c.reason, f"{c.confidence:.0%}"]
                for c in intel.ocr_corrections[:25]
            ],
            [1.6, 1.8, 2.6, 0.9],
        )

    buf = io.BytesIO()
    word_doc.save(buf)
    return buf.getvalue()


def _configure_pdf_fonts(pdf: FPDF) -> str:
    """Register Unicode TTF fonts on Windows so German umlauts & Euro sign render cleanly."""
    regular_candidates = [
        Path(r"C:\Windows\Fonts\segoeui.ttf"),
        Path(r"C:\Windows\Fonts\arial.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    ]
    bold_candidates = [
        Path(r"C:\Windows\Fonts\segoeuib.ttf"),
        Path(r"C:\Windows\Fonts\arialbd.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ]
    reg_font = next((p for p in regular_candidates if p.is_file()), None)
    bold_font = next((p for p in bold_candidates if p.is_file()), None)
    if reg_font is not None:
        pdf.add_font("ScanLingoUI", "", str(reg_font))
        pdf.add_font("ScanLingoUI", "B", str(bold_font or reg_font))
        return "ScanLingoUI"
    return "Helvetica"


def _pdf_safe_text(text: str, font_family: str) -> str:
    if font_family != "Helvetica":
        return text
    return text.replace("€", "EUR").encode("latin-1", "replace").decode("latin-1")


def _render_exact_report_pdf(doc: DocumentResponse, *, include_sensitive: bool = False) -> bytes:
    """Render exact-format German Correspondence Triage Report as selectable UTF-8 PDF."""
    assert doc.extraction is not None
    ext_data = doc.extraction
    intel = ext_data.intelligence

    def _co(txt: str) -> str:
        return _clean_text_out(txt, include_sensitive=include_sensitive)

    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    font_family = _configure_pdf_fonts(pdf)

    def write_h1(title: str) -> None:
        pdf.set_x(pdf.l_margin)
        pdf.ln(3)
        pdf.set_font(font_family, "B", 12)
        pdf.set_text_color(27, 77, 62)
        pdf.cell(0, 7, _pdf_safe_text(title, font_family), new_x="LMARGIN", new_y="NEXT")
        pdf.set_draw_color(27, 77, 62)
        pdf.line(pdf.l_margin, pdf.get_y(), pdf.w - pdf.r_margin, pdf.get_y())
        pdf.ln(2)
        pdf.set_text_color(20, 26, 33)
        pdf.set_x(pdf.l_margin)

    def write_body(text: str, size: int = 9) -> None:
        pdf.set_x(pdf.l_margin)
        pdf.set_font(font_family, "", size)
        pdf.multi_cell(pdf.epw, 5, _pdf_safe_text(text, font_family), new_x="LMARGIN", new_y="NEXT")

    pdf.set_font(font_family, "B", 8)
    pdf.set_text_color(27, 77, 62)
    pdf.cell(
        0,
        5,
        "SCANLINGO EXACT-FORMAT CORRESPONDENCE REPORT (GERMAN -> ENGLISH)",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.set_font(font_family, "B", 16)
    pdf.set_text_color(20, 26, 33)
    pdf.cell(
        0,
        8,
        _pdf_safe_text(doc.original_filename, font_family),
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.set_font(font_family, "", 8)
    pdf.set_text_color(71, 82, 94)
    pdf.cell(
        0,
        5,
        _pdf_safe_text(
            f"Document ID: {doc.id} | OCR: {ext_data.ocr_engine_used} "
            f"({ext_data.ocr_confidence:.0%}) | LLM: {ext_data.model_used}",
            font_family,
        ),
        new_x="LMARGIN",
        new_y="NEXT",
    )

    if intel.validation_warnings:
        pdf.ln(2)
        pdf.set_x(pdf.l_margin)
        pdf.set_fill_color(254, 243, 199)
        pdf.set_font(font_family, "B", 9)
        pdf.set_text_color(146, 64, 14)
        pdf.multi_cell(
            pdf.epw,
            5,
            _pdf_safe_text(
                "Verification Notices:\n" + "\n".join(f"- {w}" for w in intel.validation_warnings),
                font_family,
            ),
            fill=True,
            new_x="LMARGIN",
            new_y="NEXT",
        )

    write_h1("1. Official Letter Metadata & Reference Numbers")
    col1_w = 56.0
    col2_w = max(80.0, pdf.epw - col1_w)
    for label, value in _build_metadata_rows(doc, include_sensitive=include_sensitive):
        pdf.set_x(pdf.l_margin)
        pdf.set_font(font_family, "B", 8)
        pdf.cell(col1_w, 5.5, _pdf_safe_text(label, font_family), new_x="RIGHT", new_y="TOP")
        pdf.set_font(font_family, "", 8)
        pdf.multi_cell(
            col2_w,
            5.5,
            _pdf_safe_text(value, font_family),
            new_x="LMARGIN",
            new_y="NEXT",
        )

    write_h1("2. Executive Context & Risks & Consequences")
    write_body(_co(intel.summary_context or "None found in letter."))
    if intel.parties.consult_hint:
        write_body(_co(intel.parties.consult_hint), size=8)
    for prob in intel.business_problems:
        write_body(
            f"- [{prob.severity.upper()}] {_co(prob.issue)}"
            + (f" (Quote: {_co(prob.source_quote_de)})" if prob.source_quote_de else "")
        )

    write_h1("3. Deadlines & Actions")
    if intel.deadlines:
        for dl in intel.deadlines:
            kind = "Relative" if dl.is_relative else (dl.role or "Explicit")
            when = dl.iso_date or dl.raw_german_date or "TBD"
            write_body(f"- [{kind}] {when} ({dl.raw_german_date or 'None'}): {dl.description}")
    else:
        write_body("No deadlines detected.")

    for act in intel.action_points:
        write_body(f"- Action [{act.priority.upper()}]: {_co(act.title or act.action)}")
        for alt in act.alternatives:
            write_body(f"  * {_co(alt)}")
        for con in act.constraints:
            write_body(f"  ! Constraint: {_co(con)}")

    write_h1("4. Complete Simple English Translation")
    write_body(_co(ext_data.simple_english_text))

    write_h1("5. German text (OCR, cleaned)")
    pdf.set_text_color(71, 82, 94)
    write_body(_co(ext_data.raw_german_text), size=8)

    return bytes(pdf.output())


def export_english_document(
    doc: DocumentResponse,
    fmt: str,
    *,
    include_sensitive: bool = False,
) -> ExportArtifact:
    """Render English download (.txt | .md | .docx) or Exact Report (.docx | .pdf)."""
    if doc.extraction is None:
        raise ValueError("Document has not been processed yet; no English translation available.")

    ext_data = doc.extraction
    intel = ext_data.intelligence
    stem = _safe_stem(doc.original_filename)

    def _co(txt: str) -> str:
        return _clean_text_out(txt, include_sensitive=include_sensitive)

    if fmt == "english_txt":
        lines = [
            f"ScanLingo Plain-English Translation: {doc.original_filename}",
            f"Processed: {ext_data.updated_at.isoformat()} | Engine: {ext_data.ocr_engine_used}",
            "=" * 64,
            "",
            "EXECUTIVE CONTEXT",
            _co(intel.summary_context),
            "",
            "SIMPLE ENGLISH TRANSLATION",
            _co(ext_data.simple_english_text),
            "",
        ]
        if intel.deadlines:
            lines.append("DEADLINES & KEY DATES")
            for dl in intel.deadlines:
                lines.append(
                    f"- [{dl.iso_date or dl.raw_german_date or 'Unspecified'}] {dl.description}"
                )
            lines.append("")
        if intel.action_points:
            lines.append("ACTION POINTS")
            for act in intel.action_points:
                lines.append(f"- ({act.priority.upper()}) {_co(act.title or act.action)}")
            lines.append("")
        return ExportArtifact(
            filename=f"{stem}_english.txt",
            media_type="text/plain; charset=utf-8",
            content="\n".join(lines).encode("utf-8"),
        )

    if fmt == "english_md":
        md_lines = [
            f"# {doc.original_filename} — Plain-English Translation",
            "",
            f"- **OCR Engine:** `{ext_data.ocr_engine_used}` ({ext_data.ocr_confidence:.0%})",
            f"- **Model:** `{ext_data.model_used}`",
            "",
            "## Summary Context",
            _co(intel.summary_context),
            "",
            "## Simple English Translation",
            _co(ext_data.simple_english_text),
            "",
        ]
        if intel.deadlines:
            md_lines.extend(["## Deadlines & Dates", ""])
            for dl in intel.deadlines:
                urgent = " **[URGENT]**" if dl.is_urgent else ""
                md_lines.append(
                    f"- **{dl.iso_date or dl.raw_german_date or 'TBD'}**{urgent}: {dl.description}"
                )
            md_lines.append("")
        if intel.action_points:
            md_lines.extend(["## Action Points", ""])
            for act in intel.action_points:
                md_lines.append(f"- **[{act.priority.upper()}]** {_co(act.title or act.action)}")
            md_lines.append("")
        if intel.business_problems:
            md_lines.extend(["## Risks & Consequences", ""])
            for prob in intel.business_problems:
                md_lines.append(f"- **[{prob.severity.upper()}]** {_co(prob.issue)}")
            md_lines.append("")
        return ExportArtifact(
            filename=f"{stem}_english.md",
            media_type="text/markdown; charset=utf-8",
            content="\n".join(md_lines).encode("utf-8"),
        )

    if fmt == "english_docx":
        word_doc = DocxDocument()
        word_doc.add_heading(f"ScanLingo Translation: {doc.original_filename}", level=1)
        word_doc.add_paragraph(
            f"OCR Engine: {ext_data.ocr_engine_used} | Model: {ext_data.model_used}"
        )
        word_doc.add_heading("Executive Summary", level=2)
        word_doc.add_paragraph(_co(intel.summary_context))

        word_doc.add_heading("Simple English Translation", level=2)
        for para in _co(ext_data.simple_english_text).splitlines():
            if para.strip():
                word_doc.add_paragraph(para)

        if intel.deadlines:
            word_doc.add_heading("Deadlines & Key Dates", level=2)
            for dl in intel.deadlines:
                word_doc.add_paragraph(
                    f"{dl.iso_date or dl.raw_german_date or 'TBD'} — {dl.description}",
                    style="List Bullet",
                )

        if intel.action_points:
            word_doc.add_heading("Action Points", level=2)
            for act in intel.action_points:
                word_doc.add_paragraph(
                    f"[{act.priority.upper()}] {_co(act.action)}",
                    style="List Bullet",
                )

        if intel.business_problems:
            word_doc.add_heading("Business Problems & Risks", level=2)
            for prob in intel.business_problems:
                word_doc.add_paragraph(
                    f"[{prob.severity.upper()}] {_co(prob.issue)}",
                    style="List Bullet",
                )

        buf = io.BytesIO()
        word_doc.save(buf)
        return ExportArtifact(
            filename=f"{stem}_english.docx",
            media_type=("application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
            content=buf.getvalue(),
        )

    if fmt == "exact_report_docx":
        return ExportArtifact(
            filename=f"{stem}_exact_report.docx",
            media_type=("application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
            content=_render_exact_report_docx(doc, include_sensitive=include_sensitive),
        )

    if fmt == "exact_report_pdf":
        return ExportArtifact(
            filename=f"{stem}_exact_report.pdf",
            media_type="application/pdf",
            content=_render_exact_report_pdf(doc, include_sensitive=include_sensitive),
        )

    if fmt == "cleaned_german_txt":
        sections = [
            f"German text (OCR, cleaned): {doc.original_filename}",
            "=" * 64,
            _co(ext_data.raw_german_text),
        ]
        if intel.ocr_corrections:
            sections.extend(
                [
                    "",
                    "CORRECTIONS APPLIED",
                    *[
                        f"- {c.original} -> {c.corrected} ({c.reason}, {c.confidence:.0%})"
                        for c in intel.ocr_corrections
                    ],
                ]
            )
        if intel.german_numbered_appendix:
            sections.extend(
                ["", "APPENDIX: LINE-INDEXED LINES", _co(intel.german_numbered_appendix)]
            )
        return ExportArtifact(
            filename=f"{stem}_german_clean.txt",
            media_type="text/plain; charset=utf-8",
            content="\n".join(sections).encode("utf-8"),
        )

    if fmt == "cleaned_german_docx":
        de_doc = DocxDocument()
        de_doc.add_heading(f"German text (OCR, cleaned): {doc.original_filename}", level=1)
        de_doc.add_paragraph(
            f"Typ: {intel.parties.doc_type} | OCR: {ext_data.ocr_engine_used} "
            f"({ext_data.ocr_confidence:.0%})"
        )
        de_doc.add_heading("German text (OCR, cleaned)", level=2)
        for line in _co(ext_data.raw_german_text).splitlines():
            if line.strip():
                de_doc.add_paragraph(line)
        if intel.ocr_corrections:
            _add_report_heading(de_doc, "Corrections applied")
            _add_report_table(
                de_doc,
                ["Original", "Corrected", "Reason", "Confidence"],
                [
                    [c.original, c.corrected, c.reason, f"{c.confidence:.0%}"]
                    for c in intel.ocr_corrections[:30]
                ],
                [1.6, 1.8, 2.6, 0.9],
            )
        if intel.german_numbered_appendix:
            _add_report_heading(de_doc, "Appendix: Line-Indexed Transcript")
            for ln in _co(intel.german_numbered_appendix).splitlines():
                if ln.strip():
                    p_app = de_doc.add_paragraph(ln)
                    p_app.runs[0].font.size = Pt(8.5)
        buf = io.BytesIO()
        de_doc.save(buf)
        return ExportArtifact(
            filename=f"{stem}_german_clean.docx",
            media_type=("application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
            content=buf.getvalue(),
        )

    if fmt == "exact_json":
        cleaned_json = _co(doc.model_dump_json(indent=2))
        return ExportArtifact(
            filename=f"{stem}_extraction.json",
            media_type="application/json; charset=utf-8",
            content=cleaned_json.encode("utf-8"),
        )

    raise ValueError(f"Unsupported export format: {fmt}")
