"""Deterministic German calendar dates, context role labeling, and relative deadline parser."""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel

from app.services.config_registry import load_config_registry
from app.services.extractors.common import FieldValue, status_from_confidence
from app.services.ocr.base import OcrLine

DateRole = Literal[
    "payment_due",
    "compliance_deadline",
    "response_deadline",
    "objection_deadline",
    "appointment",
    "validity",
    "effective_date",
    "statement_date",
    "letter_date",
    "event_date",
    "offence_date",
    "birth_date",
    "period",
    "other",
]
_DEADLINE_ROLES: frozenset[str] = frozenset(
    {
        "payment_due",
        "compliance_deadline",
        "response_deadline",
        "objection_deadline",
        "appointment",
    }
)

_FULL_DATE_RE = re.compile(r"(?<![A-Za-z0-9\-/])(\d{1,2})\.(\d{1,2})\.(\d{4})(?![\-/]\d)")
_SHORT_DATE_RE = re.compile(r"(?<![A-Za-z0-9\-/\.])(\d{1,2})\.(\d{1,2})\.(\d{2})(?![\d\-/])")
_DAY_MONTH_RE = re.compile(r"\b(?:bis(?:\s+zum)?|am|vom)\s+(\d{1,2})\.(\d{1,2})\.(?!\d)")
_RANGE_DATE_RE = re.compile(
    r"\bvom\s+(\d{1,2}\.\d{1,2}\.\d{2,4})\s+bis(?:\s+zum)?\s+(\d{1,2}\.\d{1,2}\.\d{2,4})\b",
    re.IGNORECASE,
)
_DEPT_CODE_RE = re.compile(
    r"\b(?:Rechtsamt|Amt|Abt\.?|Az\.?|Aktenzeichen|KontrollNr\.?)\s*[:#]?\s*\d{1,2}\.\d{2}\.\d{2,4}\b",
    re.I,
)
_QUARTER_RE = re.compile(r"\b([1-4])\.\s*Vj\.?\s*(\d{2,4})\b", re.IGNORECASE)
_GERMAN_MONTHS: dict[str, int] = {
    "januar": 1,
    "februar": 2,
    "märz": 3,
    "maerz": 3,
    "april": 4,
    "mai": 5,
    "juni": 6,
    "juli": 7,
    "august": 8,
    "september": 9,
    "oktober": 10,
    "november": 11,
    "dezember": 12,
}
_EN_MONTHS: dict[str, int] = {
    "january": 1,
    "jan": 1,
    "february": 2,
    "feb": 2,
    "march": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "may": 5,
    "june": 6,
    "jun": 6,
    "july": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sep": 9,
    "sept": 9,
    "october": 10,
    "oct": 10,
    "november": 11,
    "nov": 11,
    "december": 12,
    "dec": 12,
}
_EN_MONTH_FIRST_RE = re.compile(
    r"\b(January|Jan\.?|February|Feb\.?|March|Mar\.?|April|Apr\.?|May|June|Jun\.?|July|Jul\.?|"
    r"August|Aug\.?|September|Sept?\.?|October|Oct\.?|November|Nov\.?|December|Dec\.?)"
    r"\s+(\d{1,2})(?:st|nd|rd|th)?[.,]?\s+(\d{4})\b",
    re.IGNORECASE,
)
_EN_DAY_MONTH_YEAR_RE = re.compile(
    r"\b(\d{1,2})(?:st|nd|rd|th)?\s+"
    r"(January|Jan|February|Feb|March|Mar|April|Apr|May|June|Jun|July|Jul|"
    r"August|Aug|September|Sept?|October|Oct|November|Nov|December|Dec)"
    r"\s+(\d{4})\b",
    re.IGNORECASE,
)
_EN_SLASH_DATE_RE = re.compile(r"(?<![A-Za-z0-9/])(\d{1,2})/(\d{1,2})/(\d{4})(?![/\d])")
_LONG_DATE_RE = re.compile(
    r"\b(\d{1,2})\.\s*(Januar|Februar|März|Maerz|April|Mai|Juni|Juli|August|"
    r"September|Oktober|November|Dezember)\s+(\d{4})\b",
    re.IGNORECASE,
)
_REL_DEADLINE_RE = re.compile(
    r"\b((?:innerhalb(?:\s+von)?|binnen)\s+"
    r"(?:(?:ein|eine|einer|einem|einen|zwei|drei|vier|fünf|sechs|sieben|acht|neun|"
    r"zehn|elf|zwölf|vierzehn|fünfzehn|zwanzig|dreißig|\d+)\s+(?:Tag|Tagen|Woche|Wochen|Monat|Monaten))"
    r"(?:\s+(?:ab\s+Zugang|ab\s+Bekanntgabe|ab\s+Zustellung|ab\s+Erhalt|"
    r"ab\s+Datum\s+des\s+Schreibens))?|"
    r"unverzüglich|umgehend|zum\s+Monatsende|"
    r"within\s+(?:a|an|one|two|three|four|1|2|3|4|7|10|14|30|\d+)\s+"
    r"(?:day|days|week|weeks|month|months)"
    r"(?:\s+(?:of|from|after|upon)\s+(?:receipt|service|this\s+letter|date\s+of\s+letter))?)\b",
    re.IGNORECASE,
)


class ExtractedDateFact(BaseModel):
    """Structured date or relative deadline fact with calendar validation and role."""

    raw_text: str
    iso_date: str | None = None
    role: DateRole
    line_id: str | None = None
    confidence: float = 1.0
    is_deadline: bool = False
    is_relative: bool = False
    is_estimated: bool = False
    is_overdue: bool = False
    days_overdue: int | None = None
    days_remaining: int | None = None
    inclusive: bool | None = None
    period_label: str | None = None
    estimation_formula: str | None = None
    shift_note: str | None = None


def _parse_calendar_date(day: int, month: int, year: int) -> str | None:
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def _classify_date_role(line_text: str, preceding_text: str) -> tuple[DateRole, bool | None]:
    ctx = f"{preceding_text} {line_text}".lower()
    low_line = line_text.lower()
    if any(k in ctx for k in ("geboren am", "geb.", "date of birth", "born on")):
        return "birth_date", None
    if any(
        k in ctx
        for k in (
            "kontostand v.",
            "kontostand vom",
            "stand v.",
            "ausdruck lt.",
            "account balance as of",
            "statement date",
            "as of",
        )
    ):
        return "statement_date", None
    if re.search(
        r"\b(?:datum|date|dated|date\s+of\s+issue)\s*(?::|\|)?", low_line
    ) and not re.search(
        r"bis zum|fällig|vor dem|spätestens|widerspruch|einspruch|gültig|"
        r"due|payable|no later than|by\b|before\b|deadline|valid until|"
        r"(?:\b(?:reference\s+to|referring\s+to|pursuant\s+to|in\s+response\s+to|our|your)\b"
        r".{0,30}\bdated(?!\s*:))",
        low_line,
    ):
        return "letter_date", None
    if re.match(
        r"^\s*[A-Za-zÄÖÜäöüß][A-Za-zÄÖÜäöüß\s.\-/]{1,35},\s*(?:den\s+)?"
        r"(?:\d{1,2}\.\d{1,2}\.\d{2,4}|"
        r"(?:january|february|march|april|may|june|july|august|september|october|november|december|"
        r"januar|februar|märz|april|mai|juni|juli|august|september|oktober|november|dezember)"
        r"\s+\d{1,2}[.,]?\s+\d{4}|"
        r"\d{1,2}\.?\s+(?:january|february|march|april|may|june|july|august|september|october|november|december|"
        r"januar|februar|märz|april|mai|juni|juli|august|september|oktober|november|dezember)"
        r"\s+\d{4})\s*[.,;]*$",
        low_line,
    ) and not re.search(
        r"\b(?:bis|fällig|due|pay|payable|geb|born|offence|tatzeit)\b", low_line
    ):
        return "letter_date", None
    if "gültig bis" in ctx or "valid until" in ctx:
        return "validity", True
    if "wirksam ab" in ctx or "ab dem" in ctx or "effective from" in ctx:
        return "effective_date", True
    if "termin" in low_line or ("termin" in ctx and "tatzeit" not in ctx) or "appointment" in ctx:
        return "appointment", True
    if any(
        k in ctx
        for k in ("rechtsbehelfsbelehrung", "widerspruch", "einspruch", "objection", "appeal")
    ):
        return "objection_deadline", True
    if any(
        k in ctx
        for k in (
            "fälligkeitstag",
            "fällig am",
            "zahlbar bis",
            "zahlbar am",
            "payment due",
            "due date",
            "payable by",
            "final payment",
        )
    ):
        return "payment_due", True
    if any(
        k in ctx
        for k in (
            "umsatzsteuer",
            "schuldbetrag",
            "gesamtbetrag",
            "mahngebühr",
            "total claim",
            "outstanding balance",
            "contribution order",
        )
    ):
        return "payment_due", True
    if any(
        k in ctx for k in ("zur last gelegt", "tatzeit", "uhr in", "time of offence")
    ) or re.search(r"\bum\s+\d{1,2}:\d{2}\b", ctx):
        return "offence_date", None
    if any(
        k in low_line
        for k in (
            "stellung nehmen",
            "zurückzusenden",
            "zurücksenden",
            "anhörungsbogen",
            "zeugenfragebogen",
            "hearing form",
            "respond by",
        )
    ):
        incl = not re.search(r"\b(?:vor\s+dem|before|prior\s+to)\b", ctx)
        return "response_deadline", incl
    if re.search(
        r"\b(?:bis\s+spätestens|spätestens(?:\s+bis)?|bis\s+zum|no\s+later\s+than|proof\s+by|pay\s+by)\b",
        ctx,
    ):
        return "compliance_deadline", True
    if re.search(r"\b(?:vor\s+dem|before|prior\s+to)\b", ctx):
        return "compliance_deadline", False
    if any(
        k in ctx for k in ("stellung nehmen", "zurückzusenden", "zurücksenden", "anhörungsbogen")
    ):
        return "response_deadline", True
    if re.search(r"\b(?:datum|dated)\b", ctx) and not re.search(
        r"\b(?:reference\s+to|referring\s+to|pursuant\s+to|in\s+response\s+to|our|your)\b"
        r".{0,30}\bdated(?!\s*:)",
        ctx,
    ):
        return "letter_date", None
    return "event_date", None


def _weekend_holiday_shift_note(iso_str: str | None, region: str = "BW") -> str | None:
    if not iso_str:
        return None
    d = date.fromisoformat(iso_str)
    if d.weekday() == 5:
        return "Deadline date falls on a Saturday (may shift to next business day)."
    if d.weekday() == 6:
        return "Deadline date falls on a Sunday (may shift to next business day)."
    fixed_holidays = {(1, 1), (5, 1), (10, 3), (12, 25), (12, 26)}
    if region.upper() == "BW":
        fixed_holidays |= {(1, 6), (11, 1)}
    if (d.month, d.day) in fixed_holidays:
        return f"Deadline falls on a public holiday ({region}; may shift to next business day)."
    return None


def _days_for_relative_phrase(phrase: str) -> int | None:
    low = phrase.lower().strip()
    if low in ("unverzüglich", "umgehend", "sofort"):
        return 1
    if "monatsende" in low:
        return 30
    reg_words: dict[str, int] = {}
    try:
        raw_words = load_config_registry().phrases.get("number_words", {})
        if isinstance(raw_words, dict):
            reg_words = {str(k).lower(): int(v) for k, v in raw_words.items()}
    except Exception:
        reg_words = {}
    en_words = {
        "a": 1,
        "an": 1,
        "one": 1,
        "two": 2,
        "three": 3,
        "four": 4,
        "seven": 7,
        "fourteen": 14,
    }
    m = re.search(
        r"([a-zäöüß]+|\d+)\s+(tag|tagen|woche|wochen|monat|monaten|day|days|week|weeks|month|months)\b",
        low,
    )
    if not m:
        return None
    tok, unit = m.group(1), m.group(2)
    count = (
        int(tok)
        if tok.isdigit()
        else en_words.get(tok, reg_words.get(tok, 1 if tok.startswith("ein") else 0))
    )
    if count <= 0:
        return None
    if unit.startswith(("tag", "day")):
        return count
    if unit.startswith(("woch", "week")):
        return count * 7
    return count * 30


def extract_dates_and_deadlines(
    lines: list[OcrLine],
    *,
    reference_today: date | None = None,
    postal_days: int = 3,
    holiday_region: str = "BW",
) -> tuple[list[FieldValue], list[str]]:
    """Parse calendar dates + relative deadlines with role classification and OVERDUE detection."""
    today = reference_today or date.today()
    facts: list[FieldValue] = []
    warnings: list[str] = []
    letter_date_iso: str | None = None
    seen_keys: set[tuple[str, str]] = set()

    for idx, line in enumerate(lines):
        prev_txt = lines[idx - 1].text if idx > 0 else ""

        # Explicit date ranges ("vom DD.MM.YYYY bis DD.MM.YYYY") -> period, not deadline
        range_spans: list[tuple[int, int]] = []
        for rng in _RANGE_DATE_RE.finditer(line.text):
            range_spans.append(rng.span())
            raw_rng = rng.group(0).strip()
            key = (raw_rng, "period")
            if key not in seen_keys:
                seen_keys.add(key)
                facts.append(
                    FieldValue(
                        value=ExtractedDateFact(
                            raw_text=raw_rng,
                            role="period",
                            period_label=f"{rng.group(1)} - {rng.group(2)}",
                            line_id=line.line_id,
                            confidence=line.confidence,
                        ).model_dump(),
                        line_id=line.line_id,
                        confidence=line.confidence,
                        status=status_from_confidence(line.confidence),
                        validators_passed=["german_date_range"],
                    )
                )

        # Period syntax like "2.Vj.25" -> Q2 2025
        for qm in _QUARTER_RE.finditer(line.text):
            q = int(qm.group(1))
            yr = int(qm.group(2))
            if yr < 100:
                yr += 2000
            raw_q = qm.group(0).strip()
            key = (raw_q, "period")
            if key not in seen_keys:
                seen_keys.add(key)
                facts.append(
                    FieldValue(
                        value=ExtractedDateFact(
                            raw_text=raw_q,
                            role="period",
                            period_label=f"Q{q} {yr}",
                            line_id=line.line_id,
                            confidence=line.confidence,
                        ).model_dump(),
                        line_id=line.line_id,
                        confidence=line.confidence,
                        status=status_from_confidence(line.confidence),
                        validators_passed=["german_quarter_period"],
                    )
                )

        # Ignore numeric department/unit/reference codes like "Amt 10.02.01"
        dept_spans = [m.span() for m in _DEPT_CODE_RE.finditer(line.text)]

        # Explicit DD.MM.YYYY
        for dm in _FULL_DATE_RE.finditer(line.text):
            d_s, d_e = dm.span()
            if any(r0 <= d_s and d_e <= r1 for r0, r1 in range_spans):
                continue
            raw = dm.group(0)
            iso = _parse_calendar_date(int(dm.group(1)), int(dm.group(2)), int(dm.group(3)))
            if iso is None:
                warnings.append(f"[{line.line_id}] Rejected impossible calendar date '{raw}'.")
                continue
            role, inclusive = _classify_date_role(line.text, prev_txt)
            if role == "letter_date" and letter_date_iso is None:
                letter_date_iso = iso
            is_dl = role in _DEADLINE_ROLES
            parsed_d = date.fromisoformat(iso)
            is_ovd = is_dl and parsed_d < today
            d_over = max(0, (today - parsed_d).days) if is_ovd else None
            d_rem = max(0, (parsed_d - today).days) if (is_dl and not is_ovd) else None
            sh_note = _weekend_holiday_shift_note(iso, region=holiday_region) if is_dl else None
            key = (raw, role)
            if key not in seen_keys:
                seen_keys.add(key)
                facts.append(
                    FieldValue(
                        value=ExtractedDateFact(
                            raw_text=raw,
                            iso_date=iso,
                            role=role,
                            line_id=line.line_id,
                            confidence=line.confidence,
                            is_deadline=is_dl,
                            is_overdue=is_ovd,
                            days_overdue=d_over,
                            days_remaining=d_rem,
                            inclusive=inclusive,
                            shift_note=sh_note,
                        ).model_dump(),
                        line_id=line.line_id,
                        confidence=line.confidence,
                        status=status_from_confidence(line.confidence),
                        validators_passed=["calendar_date_valid"],
                    )
                )

        # Short DD.MM. without year ("bis zum 15.01.") -> anchor to letter_date/today year
        for dmm in _DAY_MONTH_RE.finditer(line.text):
            day_i, mon_i = int(dmm.group(1)), int(dmm.group(2))
            base_yr = int(letter_date_iso[:4]) if letter_date_iso else today.year
            iso = _parse_calendar_date(day_i, mon_i, base_yr)
            if iso is None:
                continue
            raw_dm = f"{day_i:02d}.{mon_i:02d}."
            role, inclusive = _classify_date_role(line.text, prev_txt)
            is_dl = role in _DEADLINE_ROLES
            parsed_d = date.fromisoformat(iso)
            is_ovd = is_dl and parsed_d < today
            d_over = max(0, (today - parsed_d).days) if is_ovd else None
            d_rem = max(0, (parsed_d - today).days) if (is_dl and not is_ovd) else None
            key = (raw_dm, role)
            if key not in seen_keys:
                seen_keys.add(key)
                facts.append(
                    FieldValue(
                        value=ExtractedDateFact(
                            raw_text=raw_dm,
                            iso_date=iso,
                            role=role,
                            line_id=line.line_id,
                            confidence=line.confidence,
                            is_deadline=is_dl,
                            is_estimated=True,
                            is_overdue=is_ovd,
                            days_overdue=d_over,
                            days_remaining=d_rem,
                            inclusive=inclusive,
                            estimation_formula=f"year inferred from {base_yr}",
                        ).model_dump(),
                        line_id=line.line_id,
                        confidence=line.confidence,
                        status=status_from_confidence(line.confidence),
                        validators_passed=["day_month_inferred_year"],
                    )
                )

        # Explicit DD.MM.YY (skipping department/range spans)
        for sm in _SHORT_DATE_RE.finditer(line.text):
            s_start, s_end = sm.span()
            if any(d0 <= s_start and s_end <= d1 for d0, d1 in [*dept_spans, *range_spans]):
                continue
            raw = sm.group(0)
            yy = int(sm.group(3))
            year = 2000 + yy if yy <= 79 else 1900 + yy
            iso = _parse_calendar_date(int(sm.group(1)), int(sm.group(2)), year)
            if iso is None:
                warnings.append(f"[{line.line_id}] Rejected invalid short date or code '{raw}'.")
                continue
            role, inclusive = _classify_date_role(line.text, prev_txt)
            if role == "letter_date" and letter_date_iso is None:
                letter_date_iso = iso
            is_dl = role in _DEADLINE_ROLES
            parsed_d = date.fromisoformat(iso)
            is_ovd = is_dl and parsed_d < today
            d_over = max(0, (today - parsed_d).days) if is_ovd else None
            d_rem = max(0, (parsed_d - today).days) if (is_dl and not is_ovd) else None
            key = (raw, role)
            if key not in seen_keys:
                seen_keys.add(key)
                facts.append(
                    FieldValue(
                        value=ExtractedDateFact(
                            raw_text=raw,
                            iso_date=iso,
                            role=role,
                            line_id=line.line_id,
                            confidence=line.confidence,
                            is_deadline=is_dl,
                            is_overdue=is_ovd,
                            days_overdue=d_over,
                            days_remaining=d_rem,
                            inclusive=inclusive,
                        ).model_dump(),
                        line_id=line.line_id,
                        confidence=line.confidence,
                        status=status_from_confidence(line.confidence),
                        validators_passed=["calendar_short_date_valid"],
                    )
                )

        # Long month-name dates
        for lm in _LONG_DATE_RE.finditer(line.text):
            raw = lm.group(0)
            month = _GERMAN_MONTHS.get(lm.group(2).lower(), 0)
            iso = _parse_calendar_date(int(lm.group(1)), month, int(lm.group(3)))
            if iso is None:
                warnings.append(f"[{line.line_id}] Rejected invalid German long date '{raw}'.")
                continue
            role, inclusive = _classify_date_role(line.text, prev_txt)
            if role == "letter_date" and letter_date_iso is None:
                letter_date_iso = iso
            is_dl = role in _DEADLINE_ROLES
            parsed_d = date.fromisoformat(iso)
            is_ovd = is_dl and parsed_d < today
            d_over = max(0, (today - parsed_d).days) if is_ovd else None
            d_rem = max(0, (parsed_d - today).days) if (is_dl and not is_ovd) else None
            key = (raw, role)
            if key not in seen_keys:
                seen_keys.add(key)
                facts.append(
                    FieldValue(
                        value=ExtractedDateFact(
                            raw_text=raw,
                            iso_date=iso,
                            role=role,
                            line_id=line.line_id,
                            confidence=line.confidence,
                            is_deadline=is_dl,
                            is_overdue=is_ovd,
                            days_overdue=d_over,
                            days_remaining=d_rem,
                            inclusive=inclusive,
                        ).model_dump(),
                        line_id=line.line_id,
                        confidence=line.confidence,
                        status=status_from_confidence(line.confidence),
                        validators_passed=["calendar_long_date_valid"],
                    )
                )

        # English long month-first ("October 16, 2026") & day-first ("16 October 2026")
        for pat in (_EN_MONTH_FIRST_RE, _EN_DAY_MONTH_YEAR_RE):
            is_month_first = pat is _EN_MONTH_FIRST_RE
            for em in pat.finditer(line.text):
                raw = em.group(0)
                if is_month_first:
                    m_tok = em.group(1).rstrip(".").lower()
                    d_i = int(em.group(2))
                else:
                    d_i = int(em.group(1))
                    m_tok = em.group(2).rstrip(".").lower()
                y_i = int(em.group(3))
                mon_i = _EN_MONTHS.get(m_tok, 0)
                iso = _parse_calendar_date(d_i, mon_i, y_i)
                if iso is None:
                    warnings.append(f"[{line.line_id}] Rejected invalid English date '{raw}'.")
                    continue
                role, inclusive = _classify_date_role(line.text, prev_txt)
                if role == "letter_date" and letter_date_iso is None:
                    letter_date_iso = iso
                is_dl = role in _DEADLINE_ROLES
                parsed_d = date.fromisoformat(iso)
                is_ovd = is_dl and parsed_d < today
                d_over = max(0, (today - parsed_d).days) if is_ovd else None
                d_rem = max(0, (parsed_d - today).days) if (is_dl and not is_ovd) else None
                key = (raw, role)
                if key not in seen_keys:
                    seen_keys.add(key)
                    facts.append(
                        FieldValue(
                            value=ExtractedDateFact(
                                raw_text=raw,
                                iso_date=iso,
                                role=role,
                                line_id=line.line_id,
                                confidence=line.confidence,
                                is_deadline=is_dl,
                                is_overdue=is_ovd,
                                days_overdue=d_over,
                                days_remaining=d_rem,
                                inclusive=inclusive,
                            ).model_dump(),
                            line_id=line.line_id,
                            confidence=line.confidence,
                            status=status_from_confidence(line.confidence),
                            validators_passed=["english_date_valid"],
                        )
                    )

        # English slash dates ("10/16/2026" vs "16/10/2026") with day/month disambiguation
        en_slash_hint = bool(
            _EN_MONTH_FIRST_RE.search(" ".join(ln.text for ln in lines[:12]))
            or re.search(
                r"\b(?:due\s+date|payment|account|notice|dated|receipt)\b",
                " ".join(ln.text for ln in lines[:12]),
                re.I,
            )
        )
        for sm_en in _EN_SLASH_DATE_RE.finditer(line.text):
            p1, p2, yr = int(sm_en.group(1)), int(sm_en.group(2)), int(sm_en.group(3))
            raw = sm_en.group(0)
            if p1 > 12:
                day_i, mon_i = p1, p2
            elif p2 > 12 or en_slash_hint:
                mon_i, day_i = p1, p2
            else:
                day_i, mon_i = p1, p2
            iso = _parse_calendar_date(day_i, mon_i, yr)
            if iso is None:
                continue
            role, inclusive = _classify_date_role(line.text, prev_txt)
            if role == "letter_date" and letter_date_iso is None:
                letter_date_iso = iso
            is_dl = role in _DEADLINE_ROLES
            parsed_d = date.fromisoformat(iso)
            is_ovd = is_dl and parsed_d < today
            d_over = max(0, (today - parsed_d).days) if is_ovd else None
            d_rem = max(0, (parsed_d - today).days) if (is_dl and not is_ovd) else None
            key = (raw, role)
            if key not in seen_keys:
                seen_keys.add(key)
                facts.append(
                    FieldValue(
                        value=ExtractedDateFact(
                            raw_text=raw,
                            iso_date=iso,
                            role=role,
                            line_id=line.line_id,
                            confidence=line.confidence,
                            is_deadline=is_dl,
                            is_overdue=is_ovd,
                            days_overdue=d_over,
                            days_remaining=d_rem,
                            inclusive=inclusive,
                        ).model_dump(),
                        line_id=line.line_id,
                        confidence=line.confidence,
                        status=status_from_confidence(line.confidence),
                        validators_passed=["slash_date_disambiguated"],
                    )
                )

    # Fallback anchor date for relative deadlines if explicit Datum wasn't tagged letter_date
    if letter_date_iso is None:
        for f in facts:
            val = f.value
            if (
                isinstance(val, dict)
                and val.get("role") == "statement_date"
                and val.get("iso_date")
            ):
                letter_date_iso = str(val["iso_date"])
                break

    # Relative deadlines pass
    for line in lines:
        for rm in _REL_DEADLINE_RE.finditer(line.text):
            raw_rel = re.sub(r"\s+", " ", rm.group(1)).strip()
            days_delta = _days_for_relative_phrase(raw_rel)
            est_iso: str | None = None
            is_est = False
            is_ovd = False
            d_over = None
            d_rem = None
            formula: str | None = None
            if days_delta is not None and letter_date_iso is not None:
                anchor = date.fromisoformat(letter_date_iso)
                low_rel = raw_rel.lower()
                receipt_anchors = (
                    "ab zugang",
                    "ab bekanntgabe",
                    "ab zustellung",
                    "ab erhalt",
                    "from receipt",
                    "after receipt",
                    "upon receipt",
                    "of service",
                )
                if any(a in low_rel for a in receipt_anchors):
                    est_date = anchor + timedelta(days=postal_days + days_delta)
                    formula = (
                        f"{letter_date_iso} + {postal_days}d postal assumption + {days_delta}d"
                    )
                else:
                    est_date = anchor + timedelta(days=days_delta)
                    formula = f"{letter_date_iso} + {days_delta}d"
                est_iso = est_date.isoformat()
                is_est = True
                is_ovd = est_date < today
                d_over = max(0, (today - est_date).days) if is_ovd else None
                d_rem = max(0, (est_date - today).days) if not is_ovd else None

            if is_est and est_iso:
                warnings.append(
                    f"[{line.line_id}] Estimated deadline {est_iso} from '{raw_rel}' ({formula})."
                )
            rel_role: DateRole = (
                "response_deadline"
                if any(
                    k in line.text.lower() for k in ("anhörungsbogen", "zurückzusenden", "stellung")
                )
                else (
                    "objection_deadline"
                    if any(k in line.text.lower() for k in ("widerspruch", "einspruch"))
                    else "compliance_deadline"
                )
            )
            key = (raw_rel.lower(), rel_role)
            if key not in seen_keys:
                seen_keys.add(key)
                facts.append(
                    FieldValue(
                        value=ExtractedDateFact(
                            raw_text=raw_rel,
                            iso_date=est_iso,
                            role=rel_role,
                            line_id=line.line_id,
                            confidence=line.confidence,
                            is_deadline=True,
                            is_relative=True,
                            is_estimated=is_est,
                            is_overdue=is_ovd,
                            days_overdue=d_over,
                            days_remaining=d_rem,
                            inclusive=True,
                            estimation_formula=formula,
                            shift_note=_weekend_holiday_shift_note(est_iso, region=holiday_region),
                        ).model_dump(),
                        line_id=line.line_id,
                        confidence=line.confidence,
                        status=status_from_confidence(line.confidence),
                        validators_passed=["relative_deadline_parser"],
                    )
                )

    return facts, warnings
