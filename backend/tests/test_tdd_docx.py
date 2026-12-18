"""Verification tests for the team-shareable Technical Design Document (.docx)."""

from __future__ import annotations

import sys
from pathlib import Path

from docx import Document

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts.generate_tdd_docx import build_tdd_docx, render_architecture_diagram_png  # noqa: E402


def test_architecture_diagram_png_renders_valid_image() -> None:
    png_bytes = render_architecture_diagram_png()
    assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    assert len(png_bytes) > 30_000


def test_generate_tdd_docx_contains_all_sections_single_lang_scope_and_diagram(
    tmp_path: Path,
) -> None:
    out_docx = tmp_path / "ScanLingo_TDD_Test.docx"
    written = build_tdd_docx(out_docx)
    assert written.is_file()
    assert written.stat().st_size > 40_000

    parsed = Document(str(written))
    all_paragraphs = "\n".join(p.text for p in parsed.paragraphs)
    all_table_text = "\n".join(
        cell.text for table in parsed.tables for row in table.rows for cell in row.cells
    )
    combined = f"{all_paragraphs}\n{all_table_text}"

    for heading in (
        "1. Document Metadata & Team Approval Sign-Off",
        "2. Executive Summary & Business Problem",
        "3. Language Scope (v1.0 Single Pair & Future Expansion)",
        "4. Requirements & Scope Boundaries",
        "5. High-Level Architecture, Load Balancing & Time Complexity",
        "6. Tech Stack & Verified GitHub Components",
        "7. API Keys, Credentials, Quotas & Cost Architecture",
        "8. Database & 100 GB Storage Management",
        "9. Defense-in-Depth Security & Privacy Layers",
        "10. Stage-Gated Team Review & Next Implementation Phases",
    ):
        assert heading in all_paragraphs

    for expected in (
        "German (de) -> English (en)",
        "Future Multi-Language",
        "ä, ö, ü, ß",
        "Google Gemini / Vertex AI",
        "OpenAI-Compatible API",
        "Local Ollama",
        "100 GB",
        "1,000–2,000",
    ):
        assert expected in combined

    assert len(parsed.inline_shapes) == 1
