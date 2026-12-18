"""YAML-backed German official correspondence glossary & prompt loader."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel


class GlossaryEntry(BaseModel):
    """Authoritative German-to-English official term entry."""

    term_de: str
    term_en: str
    category: str = "general"


class LoadedPrompt(BaseModel):
    """Versioned prompt loaded from prompts/*.md."""

    version: str
    body: str


_DEFAULT_GLOSSARY_DIR = Path(__file__).resolve().parents[3] / "config" / "glossary_de_en"
_DEFAULT_GLOSSARY_PATH = Path(__file__).resolve().parents[3] / "data" / "glossary_de_en.yaml"
_DEFAULT_PROMPTS_DIR = Path(__file__).resolve().parents[3] / "prompts"


@lru_cache(maxsize=4)
def load_glossary_entries(glossary_path_str: str = "") -> list[GlossaryEntry]:
    """Load glossary entries cleanly from a file or multi-domain `/config/glossary_de_en/` dir."""
    target = Path(glossary_path_str) if glossary_path_str else _DEFAULT_GLOSSARY_DIR
    files: list[Path] = []
    if target.is_dir():
        files = sorted(target.glob("*.yaml"))
    elif target.is_file():
        files = [target]
    elif _DEFAULT_GLOSSARY_DIR.is_dir():
        files = sorted(_DEFAULT_GLOSSARY_DIR.glob("*.yaml"))
    elif _DEFAULT_GLOSSARY_PATH.is_file():
        files = [_DEFAULT_GLOSSARY_PATH]

    entries: list[GlossaryEntry] = []
    seen_lower: set[str] = set()
    for fp in files:
        raw = yaml.safe_load(fp.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            continue
        terms = raw.get("terms", {})
        if not isinstance(terms, dict):
            continue
        for term_de, meta in terms.items():
            if isinstance(meta, dict):
                low = str(term_de).lower()
                if low not in seen_lower:
                    seen_lower.add(low)
                    entries.append(
                        GlossaryEntry(
                            term_de=str(term_de),
                            term_en=str(meta.get("en", "")),
                            category=str(meta.get("category", "general")),
                        )
                    )
    return entries


def match_glossary_terms(text: str, glossary_path: Path | None = None) -> list[GlossaryEntry]:
    """Return every authoritative glossary entry appearing inside text (longest first)."""
    entries = load_glossary_entries(str(glossary_path) if glossary_path else "")
    matched: list[GlossaryEntry] = []
    seen_lower: set[str] = set()
    # Sort longer terms first so multi-word terms like 'Anhörung im Bußgeldverfahren' hit first
    for entry in sorted(entries, key=lambda e: len(e.term_de), reverse=True):
        pattern = re.compile(r"(?<!\w)" + re.escape(entry.term_de) + r"(?!\w)", re.IGNORECASE)
        if pattern.search(text):
            low = entry.term_de.lower()
            if low not in seen_lower:
                seen_lower.add(low)
                matched.append(entry)
    return matched


def filter_and_dedupe_keywords(
    hits: list[GlossaryEntry], *, max_items: int = 12
) -> list[GlossaryEntry]:
    """Apply `/config/` keyword stoplist and whole-word containment dedup (keep shorter root B)."""
    from app.services.config_registry import load_config_registry

    stop_raw = load_config_registry().phrases.get("keyword_stoplist", [])
    stoplist = {str(s).strip().lower() for s in stop_raw if str(s).strip()}
    filtered: list[GlossaryEntry] = []
    seen_roots: set[str] = set()
    for g in hits:
        low_t = g.term_de.strip().lower()
        if low_t in stoplist or len(low_t) < 2:
            continue
        root = low_t.rstrip("en").rstrip("s")
        if root in seen_roots:
            continue
        seen_roots.add(root)
        filtered.append(g)

    # Containment dedup: if term A contains term B as a whole word (and B is in filtered), keep B
    all_terms_low = {g.term_de.strip().lower() for g in filtered}
    deduped: list[GlossaryEntry] = []
    for entry in filtered:
        a_term = entry.term_de.strip()
        a_low = a_term.lower()
        contained_shorter = any(
            b_low != a_low
            and len(b_low) < len(a_low)
            and re.search(rf"(?<!\w){re.escape(b_low)}(?!\w)", a_low, re.I)
            for b_low in all_terms_low
        )
        if contained_shorter:
            continue
        deduped.append(entry)
        if len(deduped) >= max_items:
            break
    return deduped


def format_relevant_glossary_prompt(text: str, glossary_path: Path | None = None) -> str:
    """Render ONLY glossary entries that appear in the chunk for compact prompt grounding."""
    hits = match_glossary_terms(text, glossary_path=glossary_path)
    if not hits:
        return ""
    lines = [f"- {h.term_de} = {h.term_en}" for h in hits]
    return "Glossary (only terms found in this text):\n" + "\n".join(lines)


@lru_cache(maxsize=8)
def load_versioned_prompt(filename: str, prompts_dir_str: str = "") -> LoadedPrompt:
    """Load markdown prompt with explicit `version:` header from prompts/*.md."""
    base = Path(prompts_dir_str) if prompts_dir_str else _DEFAULT_PROMPTS_DIR
    path = base / filename
    if not path.is_file():
        path = _DEFAULT_PROMPTS_DIR / filename
    raw = path.read_text(encoding="utf-8")
    if "\n---\n" in raw:
        hdr, body = raw.split("\n---\n", 1)
        m = re.search(r"version:\s*([^\s\n]+)", hdr)
        ver = m.group(1).strip() if m else filename
        return LoadedPrompt(version=ver, body=body.strip())
    return LoadedPrompt(version=filename, body=raw.strip())


GERMAN_LEGAL_GLOSSARY_TEXT = "\n".join(
    f"- {e.term_de}: {e.term_en}" for e in load_glossary_entries()
)
