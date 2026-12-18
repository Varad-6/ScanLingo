"""Phase 2 (P2) tests: multi-page batch ingest, shadow removal, and generic layout."""

from __future__ import annotations

import io

import numpy as np
from app.services.ingest import (
    assess_text_scope_and_language,
    detect_page_order_number,
    order_multipage_lines,
)
from app.services.ocr.base import OcrLine
from app.services.ocr.layout import reconstruct_layout
from app.services.preprocessor import preprocess_image_bytes
from PIL import Image, ImageDraw


def test_multipage_ordering_dedup_and_page_prefixed_ids() -> None:
    """Order pages via Seite markers, dedup repeated headers, and emit P{p}-L###."""
    page2 = [
        OcrLine(
            line_id="R1",
            text="Musterbehörde Berlin",
            polygon=[[20, 20], [300, 20], [300, 40], [20, 40]],
            page=1,
        ),
        OcrLine(
            line_id="R2",
            text="Seite 2 von 2",
            polygon=[[400, 20], [500, 20], [500, 40], [400, 40]],
            page=1,
        ),
        OcrLine(
            line_id="R3",
            text="Bitte zahlen Sie den Restbetrag.",
            polygon=[[20, 200], [400, 200], [400, 220], [20, 220]],
            page=1,
        ),
    ]
    page1 = [
        OcrLine(
            line_id="R1",
            text="Musterbehörde Berlin",
            polygon=[[20, 20], [300, 20], [300, 40], [20, 40]],
            page=2,
        ),
        OcrLine(
            line_id="R2",
            text="Seite 1 von 2",
            polygon=[[400, 20], [500, 20], [500, 40], [400, 40]],
            page=2,
        ),
        OcrLine(
            line_id="R3",
            text="Sehr geehrte Damen und Herren,",
            polygon=[[20, 180], [350, 180], [350, 200], [20, 200]],
            page=2,
        ),
        OcrLine(
            line_id="R4",
            text="Bitte Rückseite beachten!",
            polygon=[[20, 600], [280, 600], [280, 620], [20, 620]],
            page=2,
        ),
    ]
    assert detect_page_order_number("Seite 2 von 2") == (2, 2)
    ordered = order_multipage_lines([page2, page1])
    layout = reconstruct_layout(raw_lines=ordered)

    assert any(ln.line_id.startswith("P1-L") for ln in layout.lines)
    assert any(ln.line_id.startswith("P2-L") for ln in layout.lines)
    assert sum(1 for ln in layout.lines if "Musterbehörde Berlin" in ln.text) == 1
    assert layout.has_back_page_reference is True
    single = reconstruct_layout(raw_text="Betreff: Testbescheid\nBitte prüfen Sie die Anlage.")
    assert single.lines[0].line_id == "L001"


def test_scope_and_language_detection_positive_and_negative() -> None:
    """Detect blank images and non-German text while passing normal German letters."""
    lang_blank, unreadable_blank, _ = assess_text_scope_and_language("... 12", avg_confidence=0.9)
    assert unreadable_blank is True
    assert lang_blank == "unknown"

    lang_en, unreadable_en, warns_en = assess_text_scope_and_language(
        "Dear customer, please find attached the payment notice for your account.",
        avg_confidence=0.95,
    )
    assert unreadable_en is False
    assert lang_en == "en"
    assert any("non-German" in w for w in warns_en)

    lang_de, unreadable_de, warns_de = assess_text_scope_and_language(
        "Sehr geehrte Damen und Herren, bitte überweisen Sie bis zum 15.05.2026.",
        avg_confidence=0.95,
    )
    assert unreadable_de is False
    assert lang_de == "de"
    assert warns_de == []


def test_layout_vertical_margin_multiline_kv_two_column_split_and_url_hyphen() -> None:
    """Filter vertical margin strips, attach KV continuations, split 2-col boxes, join URLs."""
    raw = [
        OcrLine(
            line_id="R1",
            text="VERTIKAL-CODE-991",
            polygon=[[5, 100], [20, 100], [20, 320], [5, 320]],
        ),
        OcrLine(
            line_id="R2",
            text="Dienstgebäude:",
            polygon=[[420, 60], [520, 60], [520, 78], [420, 78]],
        ),
        OcrLine(
            line_id="R3",
            text="Musterstraße 12",
            polygon=[[540, 60], [700, 60], [700, 78], [540, 78]],
        ),
        OcrLine(
            line_id="R4",
            text="10115 Musterstadt",
            polygon=[[542, 82], [700, 82], [700, 100], [542, 100]],
        ),
        OcrLine(
            line_id="R5",
            text="Login: K-100200",
            polygon=[[40, 420], [220, 420], [220, 440], [40, 440]],
        ),
        OcrLine(
            line_id="R6",
            text="[ ] Option A wählen",
            polygon=[[460, 420], [700, 420], [700, 440], [460, 440]],
        ),
        OcrLine(
            line_id="R7",
            text="PIN: 998811",
            polygon=[[40, 450], [220, 450], [220, 470], [40, 470]],
        ),
        OcrLine(
            line_id="R8",
            text="[ ] Option B wählen",
            polygon=[[460, 450], [700, 450], [700, 470], [460, 470]],
        ),
        OcrLine(
            line_id="R9",
            text="https://portal.behoerde-",
            polygon=[[40, 520], [280, 520], [280, 540], [40, 540]],
        ),
        OcrLine(
            line_id="R10",
            text="beispiel.de/form",
            polygon=[[40, 545], [260, 545], [260, 565], [40, 565]],
        ),
        OcrLine(
            line_id="R11",
            text="Anlagen: Bescheidkopie",
            polygon=[[40, 600], [280, 600], [280, 620], [40, 620]],
        ),
    ]
    res = reconstruct_layout(raw_lines=raw)

    assert "VERTIKAL-CODE-991" not in res.clean_german_text
    assert "VERTIKAL-CODE-991" in res.margin_metadata
    assert "Musterstraße 12 10115 Musterstadt" in res.key_values.get("Dienstgebäude", "")
    login_idx = next(i for i, ln in enumerate(res.lines) if "Login: K-100200" in ln.text)
    pin_idx = next(i for i, ln in enumerate(res.lines) if "PIN: 998811" in ln.text)
    opt_idx = next(i for i, ln in enumerate(res.lines) if "Option A" in ln.text)
    assert login_idx < pin_idx < opt_idx
    assert "https://portal.behoerde-beispiel.de/form" in res.clean_german_text
    assert any(ln.block_id == "enclosures" for ln in res.lines)


def test_shadow_removal_activates_on_uneven_lighting_not_flat_page() -> None:
    """Shadow normalizer engages on uneven gradient lighting and stays off on uniform paper."""
    grad = np.tile(np.linspace(70, 245, 400, dtype="uint8"), (400, 1))
    pil_shadow = Image.fromarray(grad, mode="L").convert("RGB")
    draw = ImageDraw.Draw(pil_shadow)
    draw.text((40, 40), "Rechnung 123,45 EUR", fill=(10, 10, 10))
    buf_s = io.BytesIO()
    pil_shadow.save(buf_s, format="PNG")
    prep_shadow = preprocess_image_bytes(buf_s.getvalue())
    assert prep_shadow.used_opencv is True
    assert prep_shadow.shadow_removed is True

    uniform = np.full((400, 400, 3), 248, dtype="uint8")
    pil_flat = Image.fromarray(uniform, mode="RGB")
    draw_f = ImageDraw.Draw(pil_flat)
    draw_f.text((40, 40), "Mahnung", fill=(15, 15, 15))
    buf_f = io.BytesIO()
    pil_flat.save(buf_f, format="PNG")
    prep_flat = preprocess_image_bytes(buf_f.getvalue())
    assert prep_flat.shadow_removed is False
