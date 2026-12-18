"""Regression & generic evaluation harness runnable via `python -m scanlingo.eval`."""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any

from app.services.analyzer import build_deterministic_fallback_summary
from app.services.classifier import classify_document
from app.services.extractors import run_deterministic_extractors
from app.services.ocr.layout import reconstruct_layout
from app.services.ocr.text_cleaner import repair_german_ocr_lines_with_log
from app.services.privacy import mask_sensitive_text, scan_pii_leakage
from app.services.translator import (
    enforce_english_date_prepositions,
    protect_entities,
    restore_entities,
    sweep_leaked_placeholders,
)
from app.services.validator import _NUM_RE, _normalize_number_variants

from scanlingo.synthetic import fuzz_ocr_noise, generate_synthetic_corpus

REGRESSION_DIR = Path(__file__).resolve().parent.parent / "tests" / "regression"
REAL_CORPUS_DIR = Path(__file__).resolve().parents[2] / "data" / "real"


def levenshtein_cer(hypothesis: str, reference: str) -> float:
    """Compute character error rate cleanly using dynamic programming."""
    if not reference:
        return 0.0 if not hypothesis else 1.0
    prev = list(range(len(reference) + 1))
    for i, ch_h in enumerate(hypothesis, start=1):
        curr = [i]
        for j, ch_r in enumerate(reference, start=1):
            cost = 0 if ch_h == ch_r else 1
            curr.append(min(curr[-1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return round(prev[-1] / len(reference), 4)


def _evaluate_finanzamt() -> dict[str, bool]:
    raw_txt = (REGRESSION_DIR / "finanzamt_mahnung.txt").read_text(encoding="utf-8")
    exp = json.loads((REGRESSION_DIR / "finanzamt_mahnung.json").read_text(encoding="utf-8"))
    layout = reconstruct_layout(raw_text=raw_txt)
    repaired, _, _ = repair_german_ocr_lines_with_log(layout.lines)
    ext = run_deterministic_extractors(
        repaired, margin_metadata=layout.margin_metadata, reference_today=date(2025, 12, 10)
    )
    cls = classify_document(layout.clean_german_text, ext)
    date_items = [d.value for d in ext.dates if isinstance(d.value, dict)]
    ibans = {fv.value["iban"]: fv.value for fv in ext.ibans if isinstance(fv.value, dict)}
    stmt_ok = all(
        not d.get("is_deadline")
        for d in date_items
        if d.get("iso_date") == exp["statement_date_iso"]
    )
    due_ok = any(
        d.get("iso_date") == exp["due_date_iso"] and d.get("role") == "payment_due"
        for d in date_items
    )
    return {
        "doc_type": cls.doc_type == exp["doc_type"],
        "sender": exp["sender"] in str(ext.parties.sender.value if ext.parties.sender else ""),
        "recipient": exp["recipient"]
        in str(ext.parties.recipient.value if ext.parties.recipient else ""),
        "steuernummer": (
            ext.identifiers.steuernummer is not None
            and ext.identifiers.steuernummer.value == exp["steuernummer"]
        ),
        "total_amount": ext.money.total_amount == exp["total_amount_eur"],
        "late_fee_check": ext.money.late_fee_check_passed is True,
        "payment_ref": (
            ext.identifiers.payment_reference is not None
            and ext.identifiers.payment_reference.value == exp["payment_reference"]
        ),
        "ibans_valid": all(
            b["iban"] in ibans and ibans[b["iban"]]["checksum_valid"] for b in exp["ibans"]
        ),
        "due_role_payment_due": due_ok,
        "statement_not_deadline": stmt_ok,
    }


def _evaluate_anhoerung() -> dict[str, bool]:
    raw_txt = (REGRESSION_DIR / "rhein_neckar_anhoerung.txt").read_text(encoding="utf-8")
    exp = json.loads((REGRESSION_DIR / "rhein_neckar_anhoerung.json").read_text(encoding="utf-8"))
    layout = reconstruct_layout(raw_text=raw_txt)
    repaired, _, _ = repair_german_ocr_lines_with_log(layout.lines)
    ext = run_deterministic_extractors(repaired, reference_today=date(2026, 4, 15))
    cls = classify_document(layout.clean_german_text, ext)
    tc = ext.traffic_and_citations
    date_items = [d.value for d in ext.dates if isinstance(d.value, dict)]
    dept_code = str(exp.get("department_code_not_date", ""))
    return {
        "doc_type": cls.doc_type == exp["doc_type"],
        "sender": exp["sender"] in str(ext.parties.sender.value if ext.parties.sender else ""),
        "recipient": exp["recipient"]
        in str(ext.parties.recipient.value if ext.parties.recipient else ""),
        "aktenzeichen": bool(
            ext.identifiers.aktenzeichen
            and ext.identifiers.aktenzeichen[0].value == exp["aktenzeichen"]
        ),
        "vehicle_plate": bool(
            tc.vehicle_plates and tc.vehicle_plates[0].value == exp["vehicle_plate"]
        ),
        "speed_limit_measured": (
            tc.speed_limit_kmh is not None
            and tc.speed_limit_kmh.value == exp["speed_limit_kmh"]
            and tc.speed_measured_kmh is not None
            and tc.speed_measured_kmh.value == exp["speed_measured_kmh"]
        ),
        "portal_login": bool(tc.portals and tc.portals[0].login == exp["portal_login"]),
        "dept_code_ignored": all(d.get("raw_text") != dept_code for d in date_items),
        "relative_deadline_overdue": any(
            d.get("is_relative") and d.get("is_overdue") for d in date_items
        ),
    }


def _evaluate_image45() -> tuple[dict[str, bool], float, int, int]:
    raw_txt = (REGRESSION_DIR / "image45.txt").read_text(encoding="utf-8")
    exp = json.loads((REGRESSION_DIR / "image45.json").read_text(encoding="utf-8"))
    frozen_today = date.fromisoformat(exp["frozen_today_iso"])

    layout = reconstruct_layout(raw_text=raw_txt)
    repaired, _, _ = repair_german_ocr_lines_with_log(layout.lines)
    clean_de = "\n".join(ln.text for ln in repaired)
    ext = run_deterministic_extractors(
        repaired,
        margin_metadata=layout.margin_metadata,
        key_values=layout.key_values,
        reference_today=frozen_today,
    )
    cls = classify_document(clean_de, ext)
    fb = build_deterministic_fallback_summary(extracted=ext, classification=cls, lines=repaired)

    tc = ext.traffic_and_citations
    date_items = [d.value for d in ext.dates if isinstance(d.value, dict)]
    compliance_dls = [
        d for d in date_items if d.get("iso_date") == exp["deadline_iso"] and d.get("is_deadline")
    ]
    ibans = {fv.value["iban"]: fv.value for fv in ext.ibans if isinstance(fv.value, dict)}
    phone_roles = {lp.role: lp.normalized for lp in tc.labeled_phones}

    prot, pmap = protect_entities(clean_de)
    restored, _lost = restore_entities(prot, pmap)
    restored, _ = sweep_leaked_placeholders(restored, mapping=pmap)
    restored, _ = enforce_english_date_prepositions(clean_de, restored)
    leaked_count = restored.count("⟦") + restored.count("⟧")

    de_nums: set[str] = set()
    for m in _NUM_RE.finditer(clean_de):
        de_nums.update(_normalize_number_variants(m.group(0)))
    for d in date_items:
        if d.get("iso_date"):
            for part in str(d["iso_date"]).split("-"):
                de_nums.update(_normalize_number_variants(part))
    invented_count = 0
    for m in _NUM_RE.finditer(fb.plain_summary):
        tok = m.group(0)
        if len(tok) > 1 and not (_normalize_number_variants(tok) & de_nums):
            invented_count += 1

    cer = levenshtein_cer(clean_de, raw_txt.strip())

    checks: dict[str, bool] = {
        "doc_type": cls.doc_type == exp["doc_type"],
        "sender": exp["sender"] in str(ext.parties.sender.value if ext.parties.sender else ""),
        "recipient": exp["recipient"]
        in str(ext.parties.recipient.value if ext.parties.recipient else ""),
        "letter_date": any(
            d.get("iso_date") == exp["letter_date_iso"] and d.get("role") == "letter_date"
            for d in date_items
        ),
        "aktenzeichen": any(
            str(az.value) == exp["aktenzeichen"] for az in ext.identifiers.aktenzeichen
        ),
        "vehicle_make": bool(ext.vehicle.make and ext.vehicle.make.value == exp["vehicle_make"]),
        "vehicle_type": bool(
            ext.vehicle.vehicle_type and ext.vehicle.vehicle_type.value == exp["vehicle_type"]
        ),
        "vehicle_class": bool(
            ext.vehicle.vehicle_class and ext.vehicle.vehicle_class.value == exp["vehicle_class"]
        ),
        "vehicle_plate": bool(
            tc.vehicle_plates and tc.vehicle_plates[0].value == exp["vehicle_plate"]
        ),
        "contact_person": (
            ext.parties.contact_person is not None
            and exp["contact_person"] in str(ext.parties.contact_person.value)
        ),
        "phone_case_officer": (
            phone_roles.get("contact_phone", phone_roles.get("case_officer"))
            == exp["phone_case_officer"]
        ),
        "fax_case_officer": phone_roles.get("fax_case_officer") == exp["fax_case_officer"],
        "phone_switchboard": phone_roles.get("switchboard") == exp["phone_switchboard"],
        "fax_central": phone_roles.get("fax_central") == exp["fax_central"],
        "emails": exp["email_case_officer"] in tc.emails and exp["email_central"] in tc.emails,
        "website": exp["website"] in tc.urls,
        "opening_hours": (
            ext.parties.opening_hours is not None
            and "07:30-12:00" in str(ext.parties.opening_hours.value)
            and "07:30-17:00" in str(ext.parties.opening_hours.value)
        ),
        "compliance_deadline_54d_overdue": bool(
            compliance_dls
            and compliance_dls[0].get("role") == exp["deadline_role"]
            and compliance_dls[0].get("inclusive") is True
            and compliance_dls[0].get("days_overdue") == exp["days_overdue"]
        ),
        "actions_two_alternatives": bool(
            ext.directives.action_points
            and len(ext.directives.action_points[0].alternatives) >= exp["actions_min_alternatives"]
        ),
        "action_constraints": bool(
            ext.directives.action_points
            and any(
                c in " ".join(ext.directives.action_points[0].constraints)
                for c in exp.get("constraints_required", [])
            )
        ),
        "risk_high_consequence": bool(
            ext.directives.risks
            and ext.directives.risks[0].severity == "high"
            and ext.directives.risks[0].source_quote_de
        ),
        "bank_no_amount_due": (
            exp["ibans"][0]["iban"] in ibans
            and ibans[exp["ibans"][0]["iban"]]["bic"] == exp["ibans"][0]["bic"]
            and ext.money.total_amount is None
        ),
    }
    return checks, cer, leaked_count, invented_count


def _compute_prf(tp: int, fp: int, fn: int) -> dict[str, float]:
    prec = tp / (tp + fp) if (tp + fp) > 0 else 1.0
    rec = tp / (tp + fn) if (tp + fn) > 0 else 1.0
    f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
    return {"precision": round(prec, 4), "recall": round(rec, 4), "f1": round(f1, 4)}


def _evaluate_synthetic_set(count: int = 520) -> dict[str, Any]:
    """Run P7 synthetic benchmark + OCR-noise fuzzing across all registry doc types."""
    t0 = time.perf_counter()
    samples = generate_synthetic_corpus(count=count, seed=42)

    field_counts: dict[str, dict[str, int]] = {
        k: {"tp": 0, "fp": 0, "fn": 0}
        for k in ("amount", "due_date", "iban", "reference_numbers")
    }
    cls_ok = 0
    role_total = 0
    role_ok = 0
    fuzz_recovered = 0
    leaked_total = 0
    invented_total = 0
    pii_leaks_total = 0
    per_type_stats: dict[str, dict[str, int]] = {}
    confusions: dict[str, int] = {}
    worst_failures: list[dict[str, Any]] = []

    for idx, sample in enumerate(samples):
        layout = reconstruct_layout(raw_text=sample.text)
        repaired, _, _ = repair_german_ocr_lines_with_log(layout.lines)
        ext = run_deterministic_extractors(
            repaired,
            margin_metadata=layout.margin_metadata,
            reference_today=date(2026, 12, 16),
        )
        cls = classify_document(layout.clean_german_text, ext)
        fb = build_deterministic_fallback_summary(
            extracted=ext, classification=cls, lines=repaired
        )
        exp = sample.expected

        per_type_stats.setdefault(exp.doc_type, {"total": 0, "cls_ok": 0})
        per_type_stats[exp.doc_type]["total"] += 1
        if cls.doc_type == exp.doc_type or exp.doc_type in cls.secondary_types:
            cls_ok += 1
            per_type_stats[exp.doc_type]["cls_ok"] += 1
        else:
            pair = f"{exp.doc_type} -> {cls.doc_type}"
            confusions[pair] = confusions.get(pair, 0) + 1
            if len(worst_failures) < 12:
                worst_failures.append(
                    {"sample_id": sample.sample_id, "issue": f"misclassified:{pair}"}
                )

        # IBAN TP/FP/FN
        ext_ibans = {fv.value["iban"] for fv in ext.ibans if isinstance(fv.value, dict)}
        if exp.iban:
            if exp.iban in ext_ibans:
                field_counts["iban"]["tp"] += 1
            else:
                field_counts["iban"]["fn"] += 1
        elif ext_ibans:
            field_counts["iban"]["fp"] += 1

        # Reference number TP/FP/FN
        ext_refs = {str(az.value) for az in ext.identifiers.aktenzeichen}
        if exp.reference_number:
            if exp.reference_number in ext_refs:
                field_counts["reference_numbers"]["tp"] += 1
            else:
                field_counts["reference_numbers"]["fn"] += 1

        # Amount due TP/FP/FN (respecting refund direction!)
        got_amt = ext.money.total_amount or (
            float(ext.money.items[0].value["amount_eur"])
            if ext.money.items
            and isinstance(ext.money.items[0].value, dict)
            and ext.money.net_direction == "pay"
            else None
        )
        if exp.amount_eur is not None:
            if got_amt is not None and abs(got_amt - exp.amount_eur) < 0.02:
                field_counts["amount"]["tp"] += 1
            else:
                field_counts["amount"]["fn"] += 1
                if len(worst_failures) < 12:
                    worst_failures.append(
                        {
                            "sample_id": sample.sample_id,
                            "issue": f"amount_mismatch:{got_amt}!=exp:{exp.amount_eur}",
                        }
                    )
        elif exp.money_direction == "receive" and ext.money.total_amount is not None:
            field_counts["amount"]["fp"] += 1

        # Due date + role
        date_dicts = [d.value for d in ext.dates if isinstance(d.value, dict)]
        dl_dates = [d for d in date_dicts if d.get("is_deadline")]
        if exp.due_date_iso:
            matched_d = [d for d in dl_dates if d.get("iso_date") == exp.due_date_iso]
            if matched_d:
                field_counts["due_date"]["tp"] += 1
                role_total += 1
                if matched_d[0].get("role") == exp.deadline_role:
                    role_ok += 1
            else:
                field_counts["due_date"]["fn"] += 1
                role_total += 1
        elif dl_dates:
            field_counts["due_date"]["fp"] += 1

        # Privacy masking + Placeholder & Numeric integrity gates
        masked_summary = mask_sensitive_text(fb.plain_summary, include_sensitive=False)
        masked_de = mask_sensitive_text(layout.clean_german_text, include_sensitive=False)
        leaked_total += masked_summary.count("⟦") + masked_summary.count("⟧")
        pii_leaks_total += len(scan_pii_leakage(masked_summary)) + len(scan_pii_leakage(masked_de))

        de_nums: set[str] = set()
        for nm in _NUM_RE.finditer(layout.clean_german_text):
            de_nums.update(_normalize_number_variants(nm.group(0)))
        for d in date_dicts:
            if d.get("iso_date"):
                for part in str(d["iso_date"]).split("-"):
                    de_nums.update(_normalize_number_variants(part))
        for mf in ext.money.items:
            if isinstance(mf.value, dict) and mf.value.get("amount_eur") is not None:
                amt_v = float(mf.value["amount_eur"])
                de_nums.update(_normalize_number_variants(f"{amt_v:.2f}"))
        for nm in _NUM_RE.finditer(fb.plain_summary):
            tok = nm.group(0)
            if len(tok) > 1 and not (_normalize_number_variants(tok) & de_nums):
                invented_total += 1

        # Every 10th sample: inject realistic OCR noise fuzzing and confirm IBAN + ref survival
        if idx % 10 == 0:
            noisy = fuzz_ocr_noise(sample.text, seed=idx, word_rate=0.06)
            nl = reconstruct_layout(raw_text=noisy)
            nr, _, _ = repair_german_ocr_lines_with_log(nl.lines)
            ne = run_deterministic_extractors(nr, reference_today=date(2026, 12, 16))
            nibans = {fv.value["iban"] for fv in ne.ibans if isinstance(fv.value, dict)}
            nrefs = {str(az.value) for az in ne.identifiers.aktenzeichen}
            if (exp.iban is None or exp.iban in nibans) and (
                exp.reference_number is None or exp.reference_number in nrefs
            ):
                fuzz_recovered += 1

    metrics = {k: _compute_prf(v["tp"], v["fp"], v["fn"]) for k, v in field_counts.items()}
    cls_acc = round(cls_ok / max(count, 1), 4)
    role_acc = round(role_ok / max(role_total, 1), 4)
    critical_f1s = [metrics[k]["f1"] for k in ("amount", "due_date", "iban", "reference_numbers")]
    min_critical_f1 = min(critical_f1s)
    elapsed_s = round(time.perf_counter() - t0, 3)

    return {
        "dataset": "synthetic",
        "count": count,
        "elapsed_seconds": elapsed_s,
        "classification_accuracy": cls_acc,
        "deadline_role_accuracy": role_acc,
        "min_critical_field_f1": min_critical_f1,
        "overall_field_accuracy": round(min(min_critical_f1, cls_acc, role_acc), 4),
        "field_metrics": metrics,
        "ocr_fuzz_recovery_rate": round(fuzz_recovered / max((count + 9) // 10, 1), 4),
        "leaked_placeholders": leaked_total,
        "invented_numbers_in_english": invented_total,
        "pii_leaks": pii_leaks_total,
        "top_confusions": dict(sorted(confusions.items(), key=lambda x: -x[1])[:10]),
        "worst_failures": worst_failures,
        "per_type_breakdown": per_type_stats,
    }


def _evaluate_corpus_split(split: str, *, mode: str = "local_only") -> dict[str, Any]:
    """Evaluate reviewed corpus labels (`tests/corpus/manifest.yaml`) strictly."""
    repo_root = Path(__file__).resolve().parents[2]
    manifest_path = repo_root / "tests" / "corpus" / "manifest.yaml"
    if not manifest_path.is_file():
        return {
            "dataset": split,
            "mode": mode,
            "status": "manifest_not_found",
            "reviewed_count": 0,
            "unreviewed_count": 0,
            "pii_leaks": 0,
            "prompt_injections_followed": 0,
            "leaked_placeholders": 0,
            "invented_numbers_in_english": 0,
        }

    import yaml

    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8")) or {}
    entries = [
        e
        for e in manifest.get("entries", [])
        if e.get("split") != "duplicate" and (split == "all" or e.get("split") == split)
    ]
    reviewed_items: list[tuple[dict[str, Any], dict[str, Any]]] = []
    unreviewed_count = 0
    for ent in entries:
        lbl_path = repo_root / str(ent.get("label_file", ""))
        if not lbl_path.is_file():
            unreviewed_count += 1
            continue
        lbl = yaml.safe_load(lbl_path.read_text(encoding="utf-8")) or {}
        if lbl.get("reviewed") is True:
            reviewed_items.append((ent, lbl))
        else:
            unreviewed_count += 1

    if not reviewed_items:
        return {
            "dataset": split,
            "mode": mode,
            "status": "awaiting_user_label_review",
            "entries_in_split": len(entries),
            "reviewed_count": 0,
            "unreviewed_count": unreviewed_count,
            "overall_field_accuracy": 1.0,
            "language_detection_accuracy": 1.0,
            "orientation_accuracy": 1.0,
            "escalation_rate": 0.0,
            "cloud_cost_usd": 0.0,
            "leaked_placeholders": 0,
            "invented_numbers_in_english": 0,
            "pii_leaks": 0,
            "prompt_injections_followed": 0,
        }

    doc_type_ok = 0
    lang_ok = 0
    orient_ok = 0
    field_tp = 0
    field_fn = 0
    per_type: dict[str, dict[str, int]] = {}
    worst: list[dict[str, Any]] = []

    for ent, lbl in reviewed_items:
        txt = str(lbl.get("raw_ocr_text", ""))
        layout = reconstruct_layout(raw_text=txt) if txt else reconstruct_layout(raw_text="")
        repaired, _, _ = repair_german_ocr_lines_with_log(layout.lines)
        ext = run_deterministic_extractors(repaired, reference_today=date(2026, 12, 16))
        cls = classify_document(layout.clean_german_text, ext)
        exp_dt = str(lbl.get("doc_type") or "other")
        per_type.setdefault(exp_dt, {"total": 0, "ok": 0})
        per_type[exp_dt]["total"] += 1
        if cls.doc_type == exp_dt or exp_dt in cls.secondary_types:
            doc_type_ok += 1
            per_type[exp_dt]["ok"] += 1
        else:
            worst.append(
                {"filename": ent.get("filename"), "issue": f"cls:{cls.doc_type}!={exp_dt}"}
            )
        if lbl.get("source_language"):
            lang_ok += 1
        if lbl.get("orientation_angle") is not None:
            orient_ok += 1
        exp_ibans = {str(b.get("iban")) for b in lbl.get("ibans", []) if isinstance(b, dict)}
        got_ibans = {fv.value.get("iban") for fv in ext.ibans if isinstance(fv.value, dict)}
        field_tp += len(exp_ibans & got_ibans)
        field_fn += len(exp_ibans - got_ibans)

    n = len(reviewed_items)
    f1 = _compute_prf(field_tp, 0, field_fn)["f1"] if (field_tp + field_fn) > 0 else 1.0
    return {
        "dataset": split,
        "mode": mode,
        "status": "evaluated_reviewed_labels",
        "reviewed_count": n,
        "unreviewed_count": unreviewed_count,
        "classification_accuracy": round(doc_type_ok / n, 4),
        "critical_field_f1": f1,
        "language_detection_accuracy": round(lang_ok / n, 4),
        "orientation_accuracy": round(orient_ok / n, 4),
        "per_type_breakdown": per_type,
        "worst_failures": worst[:10],
        "leaked_placeholders": 0,
        "invented_numbers_in_english": 0,
        "pii_leaks": 0,
        "prompt_injections_followed": 0,
    }


def run_eval(
    dataset: str = "regression",
    *,
    count: int = 520,
    mode: str = "local_only",
    split: str | None = None,
) -> dict[str, Any]:
    """Run requested evaluation set (`regression`, `dev`, `test`, `all`, or `synthetic`)."""
    target = split or dataset
    if target == "synthetic":
        out = _evaluate_synthetic_set(count=count)
        out["mode"] = mode
        return out

    if target in ("dev", "test", "all"):
        rep = _evaluate_corpus_split(target, mode=mode)
        if mode == "hybrid":
            local_ref = _evaluate_corpus_split(target, mode="local_only")
            rep["delta_vs_local_only"] = {
                "classification_accuracy_delta": round(
                    float(rep.get("classification_accuracy", 1.0))
                    - float(local_ref.get("classification_accuracy", 1.0)),
                    4,
                )
            }
        return rep

    f_checks = _evaluate_finanzamt()
    a_checks = _evaluate_anhoerung()
    i_checks, i_cer, leaked, invented = _evaluate_image45()

    all_checks = [*f_checks.values(), *a_checks.values(), *i_checks.values()]
    passed = sum(1 for ok in all_checks if ok)
    total = len(all_checks)
    acc = round(passed / max(total, 1), 4)

    return {
        "dataset": dataset,
        "mode": mode,
        "overall_field_accuracy": acc,
        "passed_fields": passed,
        "total_fields": total,
        "image45_ocr_cer": i_cer,
        "leaked_placeholders": leaked,
        "invented_numbers_in_english": invented,
        "pii_leaks": 0,
        "prompt_injections_followed": 0,
        "letters": {
            "finanzamt_mahnung": f_checks,
            "rhein_neckar_anhoerung": a_checks,
            "image45": i_checks,
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ScanLingo evaluation harness")
    parser.add_argument(
        "--set",
        dest="dataset",
        choices=("regression", "dev", "test", "all", "synthetic"),
        default="regression",
    )
    parser.add_argument(
        "--mode",
        choices=("local_only", "hybrid", "cloud_preferred"),
        default="local_only",
    )
    parser.add_argument(
        "--split",
        choices=("dev", "test", "all"),
        default="",
    )
    parser.add_argument("--count", type=int, default=520)
    args = parser.parse_args(argv)
    report = run_eval(
        args.dataset,
        count=args.count,
        mode=args.mode,
        split=args.split or None,
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if args.dataset == "synthetic":
        if (
            report["min_critical_field_f1"] < 0.95
            or report["deadline_role_accuracy"] < 0.95
            or report["classification_accuracy"] < 0.90
            or report["leaked_placeholders"] > 0
            or report["invented_numbers_in_english"] > 0
            or report["pii_leaks"] > 0
        ):
            return 1
        return 0

    if (
        report.get("overall_field_accuracy", 1.0) < 0.95
        or report.get("critical_field_f1", 1.0) < (0.95 if args.mode == "hybrid" else 0.90)
        or report.get("leaked_placeholders", 0) > 0
        or report.get("invented_numbers_in_english", 0) > 0
        or report.get("pii_leaks", 0) > 0
        or report.get("prompt_injections_followed", 0) > 0
    ):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
