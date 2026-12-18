"""Stage 4 — Deterministic rule + dictionary German OCR text repair (no LLM)."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from symspellpy import SymSpell, Verbosity

from app.schemas.document import OcrCorrection
from app.services.ocr.base import OcrLine

_SOFT_HYPHEN_WRAP_RE = re.compile(r"([A-Za-zÄÖÜäöüß]{2,})-\n[ \t]*([a-zäöüß]{2,})")
_SZ_MISREAD_B_RE = re.compile(r"([A-Za-zÄÖÜäöü][a-zäöü]+)B([a-zäöü]{2,})")
_ZERO_IN_WORD_RE = re.compile(r"(?<=[a-zäöüß])0(?=[a-zäöüß])")
_ONE_IN_WORD_RE = re.compile(r"(?<=[a-zäöüß])1(?=[a-zäöüß])")
_STREET_NUM_JOIN_RE = re.compile(
    r"\b([A-ZÄÖÜ][a-zäöüß]{4,}(?:pfad|str\.|straße|weg|allee|platz))(\d{1,4})\b", re.I
)
_STRAY_DOT_BETWEEN_WORDS_RE = re.compile(r"\s+[.|]\s+(?=[a-zäöüß])")
_RN_TO_M_CANDIDATES = {
    "Mahnurng": "Mahnung",
    "urn": "um",
    "im": "im",
    "Miteilung": "Mitteilung",
    "miteilung": "mitteilung",
    "Bearbeterin": "Bearbeiter/in",
    "Zulassungsbehorde": "Zulassungsbehörde",
    "Strassenverkehrsamt": "Straßenverkehrsamt",
    "Kraftfahrzeug-Haftpflichtversicherung": "Kraftfahrzeug-Haftpflichtversicherung",
}
_SAFE_UMLAUT_MAP = {
    "uber": "über",
    "fur": "für",
    "gebuhren": "Gebühren",
    "ruckstande": "Rückstände",
    "säumnis": "Säumnis",
    "saumniszuschlag": "Säumniszuschlag",
    "zulassige": "zulässige",
    "hochstgeschwindigkeit": "Höchstgeschwindigkeit",
    "verstosse": "Verstöße",
    "anhörung": "Anhörung",
    "anhorung": "Anhörung",
    "anhorungsbogen": "Anhörungsbogen",
    "fuhrer": "Führer",
    "ausserbetriebsetzung": "Außerbetriebsetzung",
    "auserbetriebsetzung": "Außerbetriebsetzung",
    "vollzugsdienst": "Vollzugsdienst",
}

_PROTECTED_TOKEN_RE = re.compile(
    r"^(?:[A-ZÄÖÜ]{1,3}[-/][A-Z0-9]{1,4}|DE\d{2}[\d\s]*|\d+[\d./,:-]*|"
    r"https?://\S+|www\.\S+|\S+@\S+|§+)$"
)
_LOW_CONF_THRESHOLD = 0.75


@lru_cache(maxsize=1)
def _build_german_symspell(glossary_path_str: str) -> SymSpell:
    """Build deterministic SymSpell dictionary from German official vocabulary + YAML glossary."""
    sym = SymSpell(max_dictionary_edit_distance=2, prefix_length=7)
    seed_words = [
        "Finanzamt",
        "Landratsamt",
        "Straßenverkehrsamt",
        "Rechtsamt",
        "Bußgeldstelle",
        "Bußgeldverfahren",
        "Anhörungsbogen",
        "Anhörung",
        "Ordnungswidrigkeit",
        "Ordnungswidrigkeiten",
        "Umsatzsteuer",
        "Säumniszuschlag",
        "Schuldbetrag",
        "Gesamtbetrag",
        "Fälligkeitstag",
        "Verwendungszweck",
        "Steuernummer",
        "Aktenzeichen",
        "Gläubiger-ID",
        "Vollstreckung",
        "Rückstände",
        "gegenstandslos",
        "innerhalb",
        "Woche",
        "Zugang",
        "Abgabenordnung",
        "Straßenverkehrsordnung",
        "Geschwindigkeit",
        "Höchstgeschwindigkeit",
        "Toleranzabzug",
        "Beweismittel",
        "Kennzeichen",
        "Versicherungsschutz",
        "Außerbetriebsetzung",
        "Versicherungsbestätigung",
        "zurückzusenden",
        "auszusagen",
        "Auskunft",
        "erteilt",
        "Telefon",
        "Telefax",
        "Postfach",
        "Vorwurf",
        "Beschuldigung",
        "Verletzung",
        "Geldbuße",
        "Verpflichtung",
    ]
    for word in seed_words:
        sym.create_dictionary_entry(word, 1000)

    gpath = Path(glossary_path_str) if glossary_path_str else Path()
    yaml_files: list[Path] = []
    if glossary_path_str and gpath.is_dir():
        yaml_files = sorted(gpath.glob("*.yaml"))
    elif glossary_path_str and gpath.is_file():
        yaml_files = [gpath]
    else:
        default_dir = Path(__file__).resolve().parents[3] / "config" / "glossary_de_en"
        if default_dir.is_dir():
            yaml_files = sorted(default_dir.glob("*.yaml"))

    for yf in yaml_files:
        try:
            import yaml

            raw = yaml.safe_load(yf.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for term in raw.get("terms", {}):
                    for part in str(term).replace("/", " ").split():
                        clean_part = re.sub(r"[^A-Za-zÄÖÜäöüß\-]", "", part)
                        if len(clean_part) >= 3:
                            sym.create_dictionary_entry(clean_part, 1200)
        except Exception:
            continue
    return sym


_GLOSSARY_WORD_CACHE: dict[int, set[str]] = {}


def _sym_exact_words(sym: SymSpell) -> set[str]:
    key = id(sym)
    if key not in _GLOSSARY_WORD_CACHE:
        _GLOSSARY_WORD_CACHE[key] = {str(k).lower() for k in sym.words}
    return _GLOSSARY_WORD_CACHE[key]


def _split_compound_glued_word(token: str, sym: SymSpell) -> tuple[str, str | None]:
    """Split glued lowercase+Uppercase compound words like `neueVersicherungsbestätigung`."""
    m = re.match(r"^([a-zäöüß]{2,})([A-ZÄÖÜ][a-zäöüß]{4,})$", token)
    if not m:
        return token, None
    left, right = m.group(1), m.group(2)
    known = _sym_exact_words(sym)
    if right.lower() in known or sym.lookup(right, Verbosity.TOP, max_edit_distance=1):
        return f"{left} {right}", "split glued German compound word from glossary"
    return token, None


def _repair_token_with_reason(token: str, sym: SymSpell) -> tuple[str, str | None]:
    """Repair safe OCR confusions and glossary edit-distance<=2 corruptions without touching IDs."""
    if not token or _PROTECTED_TOKEN_RE.match(token):
        return token, None

    lead_m = re.match(r"^([^A-Za-zÄÖÜäöüß]*)(.*?)([^A-Za-zÄÖÜäöüß]*)$", token)
    if not lead_m:
        return token, None
    prefix, core, suffix = lead_m.group(1), lead_m.group(2), lead_m.group(3)
    if not core or any(ch.isdigit() for ch in core):
        return token, None

    reason: str | None = None
    fixed = _SZ_MISREAD_B_RE.sub(r"\1ß\2", core)
    if fixed != core:
        reason = "ß/B glyph normalization"
    f0 = _ZERO_IN_WORD_RE.sub("o", fixed)
    if f0 != fixed:
        reason = reason or "0/o glyph normalization"
        fixed = f0
    f1 = _ONE_IN_WORD_RE.sub("l", fixed)
    if f1 != fixed:
        reason = reason or "1/l glyph normalization"
        fixed = f1
    if fixed in _RN_TO_M_CANDIDATES:
        fixed = _RN_TO_M_CANDIDATES[fixed]
        reason = reason or "known German spelling/OCR dictionary fix"

    lower_fixed = fixed.lower()
    known_words = _sym_exact_words(sym)
    if lower_fixed in _SAFE_UMLAUT_MAP:
        target = _SAFE_UMLAUT_MAP[lower_fixed]
        if fixed[0].isupper() and target[0].islower():
            target = target[0].upper() + target[1:]
        if target != fixed:
            fixed = target
            reason = reason or "umlaut restoration from glossary"
    elif len(fixed) >= 7 and fixed.isalpha() and lower_fixed not in known_words:
        split_tok, split_reason = _split_compound_glued_word(fixed, sym)
        if split_reason:
            fixed = split_tok
            reason = reason or split_reason
        else:
            suggestions = sym.lookup(
                fixed, Verbosity.TOP, max_edit_distance=2, include_unknown=False
            )
            if suggestions:
                cand = str(suggestions[0].term)
                dist = int(suggestions[0].distance)
                norm_cand = (
                    cand.replace("ä", "a")
                    .replace("ö", "o")
                    .replace("ü", "u")
                    .replace("ß", "ss")
                    .lower()
                )
                is_truncated_glossary = (
                    dist <= 2
                    and len(cand) >= 8
                    and cand.lower().startswith(lower_fixed[:4])
                    and abs(len(cand) - len(fixed)) <= 2
                    and cand[0].isupper() == fixed[0].isupper()
                )
                is_umlaut_match = (
                    dist == 1
                    and cand[0].isupper() == fixed[0].isupper()
                    and norm_cand == lower_fixed.replace("b", "ss")
                )
                if cand.lower() != lower_fixed and (is_umlaut_match or is_truncated_glossary):
                    fixed = cand
                    reason = reason or f"glossary fuzzy repair (edit distance {dist})"

    result = f"{prefix}{fixed}{suffix}"
    return result, (reason if result != token else None)


def _repair_token(token: str, sym: SymSpell) -> str:
    """Repair safe OCR confusions on ordinary German words without touching IDs or names."""
    res, _ = _repair_token_with_reason(token, sym)
    return res


def repair_german_ocr_lines_with_log(
    lines: list[OcrLine],
    glossary_path: Path | None = None,
) -> tuple[list[OcrLine], list[str], list[OcrCorrection]]:
    """Apply deterministic rule + dictionary repairs and record every correction made."""
    sym = _build_german_symspell(str(glossary_path or ""))
    repaired: list[OcrLine] = []
    warnings: list[str] = []
    corrections: list[OcrCorrection] = []

    for line in lines:
        raw_text = line.text
        # Fix missing space before street numbers (e.g. "Musterpfad7" -> "Musterpfad 7")
        text_step = _STREET_NUM_JOIN_RE.sub(r"\1 \2", raw_text)
        if text_step != raw_text:
            corrections.append(
                OcrCorrection(
                    original=raw_text,
                    corrected=text_step,
                    reason="inserted missing space before street number",
                    confidence=line.confidence,
                    line_id=line.line_id,
                )
            )
        # Remove stray OCR speckle dots/pipes between words ("durch eine . neue")
        text_speck = _STRAY_DOT_BETWEEN_WORDS_RE.sub(" ", text_step)
        text_speck = re.sub(r"\s+\|\s+\.\s*$", "", text_speck)
        if text_speck != text_step:
            corrections.append(
                OcrCorrection(
                    original=text_step,
                    corrected=text_speck,
                    reason="removed stray OCR speckle token",
                    confidence=line.confidence,
                    line_id=line.line_id,
                )
            )

        parts = text_speck.split(" | ")
        fixed_parts: list[str] = []
        for part in parts:
            words = part.split(" ")
            fixed_words: list[str] = []
            for w in words:
                fw, reason = _repair_token_with_reason(w, sym)
                if reason:
                    corrections.append(
                        OcrCorrection(
                            original=w,
                            corrected=fw,
                            reason=reason,
                            confidence=line.confidence,
                            line_id=line.line_id,
                        )
                    )
                fixed_words.append(fw)
            fixed_parts.append(" ".join(fixed_words))
        new_text = re.sub(r"\s{2,}", " ", " | ".join(fixed_parts)).strip()
        repaired.append(line.model_copy(update={"text": new_text}))
        if line.confidence < _LOW_CONF_THRESHOLD:
            warnings.append(
                f"Low OCR confidence ({line.confidence:.2f}) on [{line.line_id}]: verify names/IDs."
            )
    return repaired, warnings, corrections


def repair_german_ocr_lines(
    lines: list[OcrLine],
    glossary_path: Path | None = None,
) -> tuple[list[OcrLine], list[str]]:
    """Apply deterministic rule + dictionary repairs per line and flag low-confidence lines."""
    repaired, warnings, _ = repair_german_ocr_lines_with_log(lines, glossary_path=glossary_path)
    return repaired, warnings


def clean_german_ocr(text: str) -> str:
    """String helper normalizing German wraps, soft hyphenation, and lowercase `ß`->`B`."""
    if not text:
        return ""
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = re.sub(r"[ \t]+$", "", cleaned, flags=re.MULTILINE)
    cleaned = _SOFT_HYPHEN_WRAP_RE.sub(r"\1\2", cleaned)
    lines = [
        OcrLine(line_id=f"L{i:03d}", text=ln, confidence=0.95)
        for i, ln in enumerate(cleaned.splitlines(), 1)
    ]
    repaired, _ = repair_german_ocr_lines(lines)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(ln.text for ln in repaired)).strip()


def sort_ocr_boxes_by_rows(lines: list[Any], y_tolerance_px: float | None = None) -> str:
    """Backward-compatible wrapper delegating to Stage 3 layout row reconstruction."""
    from app.services.ocr.layout import reconstruct_layout

    return reconstruct_layout(ocr_boxes=lines).clean_german_text
