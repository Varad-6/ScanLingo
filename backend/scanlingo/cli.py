"""CLI subcommands for ScanLingo (`eval`, `label`, and `new-type <id>` scaffolding)."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import yaml
from app.config import Settings
from app.services.analyzer import build_deterministic_fallback_summary
from app.services.classifier import classify_document
from app.services.extractors import run_deterministic_extractors
from app.services.ocr.factory import run_ocr
from app.services.ocr.layout import reconstruct_layout
from app.services.ocr.text_cleaner import repair_german_ocr_lines_with_log

from scanlingo.eval import main as eval_main

_REPO_ROOT = Path(__file__).resolve().parents[2]


def scaffold_new_type(
    type_id: str,
    *,
    label: str = "",
    consult_hint: str = "none",
    root_dir: Path | None = None,
) -> tuple[Path, Path, Path]:
    """Create `/config/doc_types/<id>.yaml`, addendum prompt, and pytest stub without code edits."""
    clean_id = type_id.strip().lower().replace("-", "_")
    base = root_dir or _REPO_ROOT
    doc_types_dir = base / "config" / "doc_types"
    addenda_dir = base / "prompts" / "addenda"
    tests_dir = base / "backend" / "tests"
    doc_types_dir.mkdir(parents=True, exist_ok=True)
    addenda_dir.mkdir(parents=True, exist_ok=True)
    tests_dir.mkdir(parents=True, exist_ok=True)

    human_label = label.strip() or clean_id.replace("_", " ").title()
    yaml_path = doc_types_dir / f"{clean_id}.yaml"
    addendum_path = addenda_dir / f"{clean_id}.md"
    test_path = tests_dir / f"test_custom_{clean_id}.py"

    yaml_payload = {
        "id": clean_id,
        "label": human_label,
        "match": {
            "any": [{"term": human_label, "w": 4.0}],
            "none": [],
        },
        "required_fields": ["sender", "letter_date"],
        "validators": ["iban_mod97"],
        "risk_triggers": [],
        "action_template": "review_informational_or_refund",
        "consult_hint": consult_hint,
        "guidance": f"Official notice ({human_label}). Review dates and reference numbers.",
        "llm_focus": f"Summarize key obligations and dates for {human_label}.",
    }
    yaml_path.write_text(
        yaml.safe_dump(yaml_payload, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    addendum_path.write_text(
        f"# Prompt Addendum: {human_label} (`{clean_id}`)\n\n"
        f"Focus on key obligations, deadlines, and reference IDs for {human_label}.\n",
        encoding="utf-8",
    )
    test_path.write_text(
        f'"""Auto-generated test stub for custom doc type `{clean_id}`."""\n\n'
        "from __future__ import annotations\n\n"
        "from app.services.config_registry import load_config_registry\n\n\n"
        f"def test_doc_type_{clean_id}_registered() -> None:\n"
        f'    reg = load_config_registry(r"{doc_types_dir.parent.as_posix()}")\n'
        f'    assert "{clean_id}" in reg.doc_types\n',
        encoding="utf-8",
    )
    return yaml_path, addendum_path, test_path


async def prefill_corpus_label(
    image_path: Path,
    *,
    root_dir: Path | None = None,
    interactive: bool = False,
) -> Path:
    """Pre-fill `/tests/corpus/labels/<sha16>.yaml` (`reviewed: false` until confirmed)."""
    base = root_dir or _REPO_ROOT
    labels_dir = base / "tests" / "corpus" / "labels"
    labels_dir.mkdir(parents=True, exist_ok=True)
    raw_bytes = image_path.read_bytes()
    sha = hashlib.sha256(raw_bytes).hexdigest()
    mime = "application/pdf" if image_path.suffix.lower() == ".pdf" else "image/jpeg"

    settings = Settings()
    ocr_res = await run_ocr(file_bytes=raw_bytes, mime_type=mime, settings=settings)
    layout = reconstruct_layout(
        raw_lines=ocr_res.lines or None,
        raw_text=None if ocr_res.lines else ocr_res.text,
        image_bytes=raw_bytes,
    )
    repaired, _, _ = repair_german_ocr_lines_with_log(
        layout.lines, glossary_path=settings.glossary_path
    )
    ext = run_deterministic_extractors(
        repaired,
        margin_metadata=layout.margin_metadata,
        key_values=layout.key_values,
        postal_days=settings.postal_days,
        holiday_region=settings.holiday_region,
    )
    cls = classify_document(layout.clean_german_text, ext)
    fb = build_deterministic_fallback_summary(extracted=ext, classification=cls, lines=repaired)

    draft: dict[str, Any] = {
        "sha256": sha,
        "filename": image_path.name,
        "reviewed": False,
        "doc_type": cls.doc_type,
        "source_language": ocr_res.detected_language,
        "orientation_angle": ocr_res.orientation_angle,
        "ocr_confidence": ocr_res.confidence,
        "sender": ext.parties.sender.value if ext.parties.sender else None,
        "dates": [d.value for d in ext.dates if isinstance(d.value, dict)],
        "amounts": [m.value for m in ext.money.items if isinstance(m.value, dict)],
        "ibans": [b.value for b in ext.ibans if isinstance(b.value, dict)],
        "bics": [
            str(b.value.get("bic"))
            for b in ext.ibans
            if isinstance(b.value, dict) and b.value.get("bic")
        ],
        "references": [str(az.value) for az in ext.identifiers.aktenzeichen],
        "qr_payloads": ocr_res.qr_payloads,
        "contacts": {
            "person": ext.parties.contact_person.value if ext.parties.contact_person else None,
            "phones": ext.traffic_and_citations.phones,
            "emails": ext.traffic_and_citations.emails,
        },
        "actions": [a.text for a in fb.action_points],
        "constraints": fb.constraints,
        "conditions": [c.model_dump() for c in fb.conditions],
        "no_action_required": fb.no_action_required,
        "raw_ocr_text": layout.clean_german_text,
    }

    out_path = labels_dir / f"{sha[:16]}.yaml"
    if interactive and sys.stdin.isatty():
        print(json.dumps(draft, indent=2, ensure_ascii=False))
        ans = input("Accept pre-filled fields and mark reviewed: true? [y/N]: ").strip().lower()
        draft["reviewed"] = ans in ("y", "yes")

    out_path.write_text(
        yaml.safe_dump(draft, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    return out_path


def main(argv: list[str] | None = None) -> int:
    """Dispatch `scanlingo` subcommands (`new-type`, `label`, `eval`)."""
    parser = argparse.ArgumentParser(prog="scanlingo", description="ScanLingo developer CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_new = sub.add_parser("new-type", help="Scaffold a new doc_type YAML, addendum, and test")
    p_new.add_argument("type_id", help="Snake_case document type identifier (e.g. customs_duty)")
    p_new.add_argument("--label", default="", help="Human-readable document type label")
    p_new.add_argument("--hint", default="none", help="Consult hint key from risk_rules.yaml")
    p_new.add_argument("--root", default="", help="Optional workspace root override")

    p_lbl = sub.add_parser("label", help="Pre-fill a corpus ground-truth YAML for manual review")
    p_lbl.add_argument("image", help="Path to letter image or PDF")
    p_lbl.add_argument("--root", default="", help="Optional workspace root override")
    p_lbl.add_argument("--interactive", action="store_true", help="Prompt interactively to review")

    p_eval = sub.add_parser("eval", help="Run ScanLingo evaluation harness")
    p_eval.add_argument(
        "--set",
        dest="dataset",
        choices=("regression", "dev", "test", "all", "synthetic"),
        default="regression",
    )
    p_eval.add_argument(
        "--mode",
        choices=("local_only", "hybrid", "cloud_preferred"),
        default="local_only",
    )
    p_eval.add_argument(
        "--split",
        choices=("dev", "test", "all"),
        default="",
    )
    p_eval.add_argument("--count", type=int, default=520)

    args = parser.parse_args(argv)
    if args.cmd == "new-type":
        root_opt = Path(args.root) if args.root else None
        yp, ap, tp = scaffold_new_type(
            args.type_id, label=args.label, consult_hint=args.hint, root_dir=root_opt
        )
        print(f"Created:\n- {yp}\n- {ap}\n- {tp}")
        return 0
    if args.cmd == "label":
        import asyncio

        root_opt = Path(args.root) if args.root else None
        out = asyncio.run(
            prefill_corpus_label(
                Path(args.image), root_dir=root_opt, interactive=bool(args.interactive)
            )
        )
        print(f"Wrote pre-filled draft label (reviewed=false unless confirmed): {out}")
        return 0
    if args.cmd == "eval":
        eval_argv = [
            "--set",
            str(args.dataset),
            "--mode",
            str(args.mode),
            "--count",
            str(args.count),
        ]
        if args.split:
            eval_argv.extend(["--split", str(args.split)])
        return eval_main(eval_argv)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
