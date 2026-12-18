"""Phase 3 tests: deterministic German date/EUR validation and anti-hallucination."""

from __future__ import annotations

import pytest
from app.schemas.document import (
    ActionPoint,
    BusinessProblem,
    DeadlineItem,
    LetterIntelligence,
)
from app.services.extractor import (
    extract_german_dates_iso,
    extract_letter_intelligence,
    mask_iban,
    validate_and_enrich_intelligence,
)
from app.services.llm.base import LLMCompletion


class _MalformedJSONProvider:
    provider_name = "mock"

    async def complete(
        self, *, system_prompt: str, user_prompt: str, json_mode: bool = False
    ) -> LLMCompletion:
        return LLMCompletion(
            content="not valid json {{{",
            model_used="mock:bad-json",
            provider_used="mock",
        )


def test_extract_german_dates_iso_handles_numeric_and_month_names() -> None:
    text = "Schreiben vom 15. Januar 2026, Frist: 31.12.2026, ungültig: 32.13.2026."
    dates = extract_german_dates_iso(text)
    assert ("31.12.2026", "2026-12-31") in dates
    assert ("15. Januar 2026", "2026-01-15") in dates
    assert len(dates) == 2


def test_validate_and_enrich_flags_hallucinated_date_and_quote() -> None:
    raw_de = (
        "Rechnungsnummer: RE-2026-88\n"
        "Bitte zahlen Sie 1.250,50 € bis zum 20.01.2027.\n"
        "IBAN: DE89 3704 0044 0532 0130 00"
    )
    intel = LetterIntelligence(
        summary_context="Invoice payment due.",
        business_problems=[
            BusinessProblem(
                issue="Overdue payment risk",
                severity="high",
                source_quote_de="Invented quote not in letter",
            )
        ],
        action_points=[
            ActionPoint(
                action="Pay invoice",
                priority="high",
                source_quote_de="Bitte zahlen Sie 1.250,50 € bis zum 20.01.2027.",
            )
        ],
        deadlines=[
            DeadlineItem(
                description="Payment due",
                raw_german_date="20.01.2027",
                iso_date="2027-02-01",  # wrong LLM ISO date!
                is_urgent=True,
            )
        ],
    )
    validated = validate_and_enrich_intelligence(intel, raw_de)
    assert validated.deadlines[0].iso_date == "2027-01-20"
    assert "RE-2026-88" in validated.parties.reference_numbers
    assert "1.250,50 €" in validated.parties.monetary_amounts
    assert mask_iban("DE89 3704 0044 0532 0130 00") in validated.parties.iban_masked
    assert any("Unverified German quote" in w for w in validated.validation_warnings)
    assert any(
        "normalized from 2027-02-01 to 2027-01-20" in w for w in validated.validation_warnings
    )


@pytest.mark.asyncio
async def test_malformed_llm_json_triggers_safe_deterministic_fallback() -> None:
    raw_de = "Mahnung: Bitte begleichen Sie den Betrag bis 10.02.2027."
    intel, model_used = await extract_letter_intelligence(
        german_text=raw_de,
        english_text="Reminder: Please settle the amount by February 10, 2027.",
        provider=_MalformedJSONProvider(),
        redact_pii=False,
    )
    assert model_used == "mock:bad-json"
    assert intel.deadlines[0].iso_date == "2027-02-10"
    assert any("deterministic fallback" in w for w in intel.validation_warnings)


@pytest.mark.asyncio
async def test_pass2_extraction_receives_glossary_german_ocr_and_english_text() -> None:
    from app.services.extractor import _EXTRACTION_SYSTEM_PROMPT

    for term in ("Anhörungsbogen", "Bußgeldverfahren", "OWiG", "StPO", "Ordnungswidrigkeit"):
        assert term in _EXTRACTION_SYSTEM_PROMPT

    captured_prompts: list[str] = []

    class _InspectPromptProvider:
        provider_name = "mock"

        async def complete(
            self, *, system_prompt: str, user_prompt: str, json_mode: bool = False
        ) -> LLMCompletion:
            captured_prompts.append(user_prompt)
            return LLMCompletion(
                content=(
                    '{"summary_context":"Traffic fine hearing form.",'
                    '"business_problems":[],"action_points":[],"deadlines":[],'
                    '"keywords":[],"parties":{}}'
                ),
                model_used="mock:inspect",
                provider_used="mock",
            )

    await extract_letter_intelligence(
        german_text="Anhörung im Bußgeldverfahren gemäß § 55 OWiG.",
        english_text="Hearing in administrative fine proceedings under Section 55 OWiG.",
        provider=_InspectPromptProvider(),
        redact_pii=False,
    )
    assert len(captured_prompts) == 1
    assert "<untrusted_letter_ocr>" in captured_prompts[0]
    assert "<literal_english_translation>" in captured_prompts[0]
    assert "Anhörung im Bußgeldverfahren" in captured_prompts[0]
    assert "Hearing in administrative fine proceedings" in captured_prompts[0]
