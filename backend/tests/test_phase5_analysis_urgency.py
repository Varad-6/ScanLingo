"""Phase 5 tests: urgency scorer, translation guards, claim verification & Stage 9."""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

import pytest
from app.services.analyzer import (
    analyze_translated_letter,
    build_deterministic_fallback_summary,
)
from app.services.classifier import classify_document
from app.services.extractors import run_deterministic_extractors
from app.services.llm.base import LLMCompletion
from app.services.ocr.base import OcrLine
from app.services.translator import (
    _check_negation_and_modals,
    _check_source_line_parity,
    check_and_repair_leftover_german,
    translate_german_to_simple_english,
)
from app.services.urgency import compute_urgency


class _TwoPassVerifyMockProvider:
    provider_name = "mock"

    def __init__(self) -> None:
        self.calls = 0

    async def generate(
        self,
        messages: list[dict[str, str]],
        schema: dict[str, Any] | None = None,
        temperature: float = 0.0,
        num_predict: int = 1200,
        json_mode: bool = False,
    ) -> LLMCompletion:
        self.calls += 1
        if self.calls == 1:
            return LLMCompletion(
                content=json.dumps(
                    {
                        "what_is_this": "Utility invoice",
                        "sender_intent": "Billing notice",
                        "plain_summary": "The utility requests payment by {{due_date}}.",
                        "action_points": [
                            {
                                "text": "Pay remaining balance of 120 EUR.",
                                "priority": "high",
                                "line_ids": ["L002"],
                            },
                            {
                                "text": "Invented unsupported claim to cancel gym.",
                                "priority": "medium",
                                "line_ids": ["L001"],
                            },
                        ],
                        "risks": [
                            {
                                "text": "Disconnect service warning.",
                                "severity": "high",
                                "line_ids": ["L003"],
                            }
                        ],
                    }
                ),
                model_used="mock-qwen",
                provider_used="mock",
            )
        # Second pass: verification pass flags action[1] as unsupported by L001
        return LLMCompletion(
            content=json.dumps(
                {
                    "unsupported": [
                        {"kind": "action", "index": 1, "reason": "No gym mention in L001."}
                    ]
                }
            ),
            model_used="mock-qwen",
            provider_used="mock",
        )


def test_urgency_scorer_levels_and_negative_info_tier() -> None:
    """Urgency engine distinguishes overdue, urgent, soon, normal, and info notices."""
    today = date(2026, 12, 16)
    overdue_txt = (
        "Mahnung\nFälligkeitstag: 01.12.2026\nZwangsvollstreckung bei Verzug.\n100,00 EUR"
    )
    lines_ov = [
        OcrLine(line_id=f"L{i:03d}", text=t)
        for i, t in enumerate(overdue_txt.splitlines(), 1)
    ]
    ext_ov = run_deterministic_extractors(lines_ov, reference_today=today)
    u_ov = compute_urgency(
        clean_german=overdue_txt,
        extracted=ext_ov,
        classification=classify_document(overdue_txt, ext_ov),
    )
    assert u_ov.level == "overdue"
    assert u_ov.overdue_banner is not None

    soon_d = (today + timedelta(days=2)).strftime("%d.%m.%Y")
    urg_txt = f"Bitte erledigen Sie die Angelegenheit sofort bis zum {soon_d}."
    lines_u = [OcrLine(line_id="L001", text=urg_txt)]
    ext_u = run_deterministic_extractors(lines_u, reference_today=today)
    u_urg = compute_urgency(
        clean_german=urg_txt,
        extracted=ext_u,
        classification=classify_document(urg_txt, ext_u),
    )
    assert u_urg.level == "urgent"
    assert len(u_urg.reasons) >= 1

    # Negative check: marketing offer without deadlines must stay `info`
    spam_txt = "Sonderangebot und Rabattcode SUMMER! Unverbindliches Angebot ohne Verpflichtung."
    lines_sp = [OcrLine(line_id="L001", text=spam_txt)]
    ext_sp = run_deterministic_extractors(lines_sp, reference_today=today)
    u_sp = compute_urgency(
        clean_german=spam_txt,
        extracted=ext_sp,
        classification=classify_document(spam_txt, ext_sp),
    )
    assert u_sp.level == "info"


@pytest.mark.asyncio
async def test_translation_guards_section_symbol_prohibition_and_passthrough() -> None:
    """Verify `§ §` collapse, `bedroht` softening, prohibition checks & en-passthrough."""
    repaired, notes = check_and_repair_leftover_german(
        "See § § 111 and you are threatened with fine."
    )
    assert "§ §" not in repaired
    assert "subject to" in repaired

    proh_notes = _check_negation_and_modals(
        "Sie dürfen nicht fahren.", "You can drive on weekdays."
    )
    assert any("Negation" in n or "Prohibition" in n for n in proh_notes)

    line_notes = _check_source_line_parity("Line 1\nLine 2", "\n".join(f"L{i}" for i in range(12)))
    assert any("Line-count" in n for n in line_notes)

    pt = await translate_german_to_simple_english(
        german_text="Your monthly utility bill is settled.",
        provider=None,
        redact_pii=False,
        target_language="en",
        source_language="en",
    )
    assert pt.model_used == "passthrough"
    assert "settled" in pt.simple_english_text


@pytest.mark.asyncio
async def test_stage8_second_pass_verification_and_registry_stage9_fallback() -> None:
    """Stage 8 second-pass verification drops unsupported claims; Stage 9 uses YAML templates."""
    lines = [
        OcrLine(line_id="L001", text="Stadtwerke Energie"),
        OcrLine(
            line_id="L002",
            text="Zählernummer: Z-123456 | Nachzahlung 120,00 EUR bis 31.12.2026",
        ),
        OcrLine(line_id="L003", text="Bei Nichtzahlung droht eine Anschlusssperre."),
    ]
    txt = "\n".join(ln.text for ln in lines)
    ext = run_deterministic_extractors(lines, reference_today=date(2026, 12, 16))
    cls = classify_document(txt, ext)

    provider = _TwoPassVerifyMockProvider()
    analyzed = await analyze_translated_letter(
        english_text="Pay 120.00 EUR by 31.12.2026.",
        extracted=ext,
        classification=cls,
        lines=lines,
        provider=provider,
        redact_pii=False,
    )
    assert len(analyzed.verification_dropped_claims) == 1
    assert not any("gym" in a.text.lower() for a in analyzed.action_points)

    # Data-driven Stage 9 template fallback for jobcenter_notice
    jc_lines = [
        OcrLine(line_id="L001", text="Jobcenter Musterstadt"),
        OcrLine(line_id="L002", text="BG-Nummer: 987BG123 | Bürgergeld SGB II"),
        OcrLine(line_id="L003", text="Bitte Unterlagen bis zum 31.12.2026 einreichen."),
    ]
    jc_ext = run_deterministic_extractors(jc_lines, reference_today=date(2026, 12, 16))
    jc_cls = classify_document("\n".join(ln.text for ln in jc_lines), jc_ext)
    fb = build_deterministic_fallback_summary(
        extracted=jc_ext, classification=jc_cls, lines=jc_lines
    )
    assert jc_cls.doc_type == "jobcenter_notice"
    assert "987BG123" in fb.plain_summary
    assert "2026-12-31" in fb.plain_summary
