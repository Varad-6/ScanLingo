"""Phase 1 Anti-Overfitting Lint & Config Registry Sanity Tests."""

from __future__ import annotations

import re
from pathlib import Path

from app.services.config_registry import load_config_registry

REPO_ROOT = Path(__file__).resolve().parents[2]
SCAN_DIRS = [
    REPO_ROOT / "backend" / "app",
    REPO_ROOT / "backend" / "scanlingo",
    REPO_ROOT / "prompts",
    REPO_ROOT / "config",
    REPO_ROOT / "frontend" / "src",
]
SCAN_EXTS = {".py", ".md", ".yaml", ".yml", ".ts", ".tsx"}

BANNED_SAMPLE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("Heidelberg", re.compile(r"Heidelberg", re.I)),
    ("Walldorf", re.compile(r"Walldorf", re.I)),
    ("Wiesloch", re.compile(r"Wiesloch", re.I)),
    ("Karlsruhe", re.compile(r"Karlsruhe", re.I)),
    ("Stuttgart", re.compile(r"Stuttgart", re.I)),
    ("Pattanaik", re.compile(r"Pattanaik", re.I)),
    ("Balaram", re.compile(r"Balaram", re.I)),
    ("Mainzern", re.compile(r"Mainzern", re.I)),
    ("Adelsförsterpfad", re.compile(r"Adelsf[öo]rsterpfad", re.I)),
    ("Nabarangpur", re.compile(r"Nabarangpur", re.I)),
    ("Odisha", re.compile(r"Odisha", re.I)),
    ("HD-RP", re.compile(r"HD-RP", re.I)),
    ("HD KT", re.compile(r"HD\s*KT", re.I)),
    ("Ekici", re.compile(r"Ekici", re.I)),
    ("Schreiber", re.compile(r"Schreiber", re.I)),
    ("Ostrowski", re.compile(r"Ostrowski", re.I)),
    ("TraffiStar", re.compile(r"TraffiStar", re.I)),
    ("32326", re.compile(r"\b32326\b")),
    ("505.66", re.compile(r"505\.66")),
    ("329326", re.compile(r"329326")),
    ("DE20FA", re.compile(r"DE20FA")),
    ("DE50", re.compile(r"DE50")),
    ("DE30", re.compile(r"DE30")),
    ("DE10", re.compile(r"DE10")),
    ("MARKDEF", re.compile(r"MARKDEF")),
    ("SOLADES", re.compile(r"SOLADES")),
    ("fv-bwl", re.compile(r"fv-bwl", re.I)),
    ("owiportal", re.compile(r"owiportal", re.I)),
    ("08226000", re.compile(r"08226000")),
    ("rhein-neckar", re.compile(r"rhein-neckar", re.I)),
    ("41.03", re.compile(r"41\.03")),
    ("30.02.01", re.compile(r"30\.02\.01")),
    ("Zi. 143", re.compile(r"Zi\.?\s*143", re.I)),
    ("940", re.compile(r"\b940\b")),
    ("949", re.compile(r"\b949\b")),
    ("OPEL", re.compile(r"\bOPEL\b")),
    ("AAU", re.compile(r"\bAAU\b")),
    ("427186", re.compile(r"427186")),
    ("ollugsdienst", re.compile(r"ollugsdienst", re.I)),
]


def test_anti_overfitting_no_banned_sample_strings_in_code_prompts_or_config() -> None:
    """Fail immediately if any sample city, person, plate, ID, or amount leaks into code/config."""
    violations: list[str] = []
    for base in SCAN_DIRS:
        if not base.is_dir():
            continue
        for fp in sorted(base.rglob("*")):
            if not fp.is_file() or fp.suffix.lower() not in SCAN_EXTS:
                continue
            rel = fp.relative_to(REPO_ROOT).as_posix()
            text = fp.read_text(encoding="utf-8", errors="ignore")
            for label, pat in BANNED_SAMPLE_PATTERNS:
                m = pat.search(text)
                if m:
                    violations.append(
                        f"{rel} matched banned sample token '{label}': '{m.group(0)}'"
                    )
    assert not violations, "Anti-overfitting lint failed:\n" + "\n".join(violations)


def test_config_registry_loads_valid_yamls_and_statutes() -> None:
    """Ensure `/config/` YAML registry parses cleanly with all core statutes & templates."""
    reg = load_config_registry(str(REPO_ROOT / "config"))
    assert {"tax_reminder", "fine_hearing", "vehicle_registration", "other"} <= set(
        reg.doc_types.keys()
    )
    assert "AO" in reg.statutes and "BGB" in reg.statutes and "OWiG" in reg.statutes
    assert "aktenzeichen" in reg.canonical_labels
    assert "inclusive" in reg.phrases.get("prepositions", {})
    assert "enforcement" in reg.risk_triggers
    assert "pay_by_deadline_with_reference" in reg.action_templates
