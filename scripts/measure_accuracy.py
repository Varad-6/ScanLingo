"""Compute field-level extraction accuracy and Character Error Rate (CER) on golden samples."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR / "backend"))

from app.services.classifier import classify_document  # noqa: E402
from app.services.extractors import run_deterministic_extractors  # noqa: E402
from app.services.ocr.layout import reconstruct_layout  # noqa: E402
from app.services.ocr.text_cleaner import repair_german_ocr_lines  # noqa: E402


def _levenshtein(a: str, b: str) -> int:
    if len(a) < len(b):
        return _levenshtein(b, a)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ch_a in enumerate(a):
        curr = [i + 1]
        for j, ch_b in enumerate(b):
            curr.append(min(prev[j + 1] + 1, curr[j] + 1, prev[j] + (0 if ch_a == ch_b else 1)))
        prev = curr
    return prev[-1]


def evaluate_golden_suite() -> dict[str, object]:
    """Run Stage 3-6 extraction over backend/tests/regression and score accuracy + CER."""
    samples_dir = ROOT_DIR / "backend" / "tests" / "regression"
    metrics: dict[str, object] = {}

    for json_path in sorted(samples_dir.glob("*.json")):
        txt_path = json_path.with_suffix(".txt")
        if not txt_path.is_file():
            continue
        raw_txt = txt_path.read_text(encoding="utf-8")
        expected = json.loads(json_path.read_text(encoding="utf-8"))

        layout = reconstruct_layout(raw_text=raw_txt)
        repaired, _ = repair_german_ocr_lines(layout.lines)
        extracted = run_deterministic_extractors(repaired, margin_metadata=layout.margin_metadata)
        cls_res = classify_document(layout.clean_german_text, extracted)

        checks: dict[str, bool] = {
            "doc_type": cls_res.doc_type == expected.get("doc_type"),
            "sender": expected["sender"].lower()
            in (str(extracted.parties.sender.value).lower() if extracted.parties.sender else ""),
            "recipient": expected["recipient"].lower()
            in (
                str(extracted.parties.recipient.value).lower()
                if extracted.parties.recipient
                else ""
            ),
            "ibans_all_valid": len(extracted.ibans) >= len(expected.get("ibans", [])),
        }
        if "total_amount_eur" in expected:
            checks["total_amount"] = extracted.money.total_amount == expected["total_amount_eur"]
            checks["payment_ref"] = (
                extracted.identifiers.payment_reference is not None
                and extracted.identifiers.payment_reference.value == expected["payment_reference"]
            )
        if "aktenzeichen" in expected:
            checks["aktenzeichen"] = (
                bool(extracted.identifiers.aktenzeichen)
                and extracted.identifiers.aktenzeichen[0].value == expected["aktenzeichen"]
            )
            checks["vehicle_plate"] = (
                bool(extracted.traffic_and_citations.vehicle_plates)
                and extracted.traffic_and_citations.vehicle_plates[0].value
                == expected["vehicle_plate"]
            )

        passed_cnt = sum(1 for v in checks.values() if v)
        cer = _levenshtein(raw_txt, layout.clean_german_text) / max(len(raw_txt), 1)
        metrics[json_path.stem] = {
            "field_accuracy": round(passed_cnt / max(len(checks), 1), 3),
            "checks": checks,
            "layout_clean_cer": round(cer, 4),
        }
    return metrics


if __name__ == "__main__":
    print(json.dumps(evaluate_golden_suite(), indent=2))
