"""Phase 7 tests: synthetic corpus, degraded phone-photo preprocessing, eval gates & CLI."""

from __future__ import annotations

from pathlib import Path

from app.services.config_registry import load_config_registry
from app.services.preprocessor import preprocess_image_bytes
from scanlingo.cli import main as cli_main
from scanlingo.cli import scaffold_new_type
from scanlingo.eval import run_eval
from scanlingo.synthetic import generate_synthetic_corpus, render_degraded_phone_photo


def test_synthetic_corpus_eval_gates_and_phone_photo_degradation() -> None:
    """Synthetic harness exceeds >=0.95 F1 gates and degraded photos preprocess cleanly."""
    report = run_eval("synthetic", count=116)
    assert report["classification_accuracy"] >= 0.90
    assert report["deadline_role_accuracy"] >= 0.95
    assert report["min_critical_field_f1"] >= 0.95
    assert report["ocr_fuzz_recovery_rate"] >= 0.95
    assert report["leaked_placeholders"] == 0
    assert report["invented_numbers_in_english"] == 0
    assert report["pii_leaks"] == 0

    sample = generate_synthetic_corpus(count=2, seed=42)[0]
    jpeg_bytes = render_degraded_phone_photo(sample.text, seed=42)
    prep = preprocess_image_bytes(jpeg_bytes)
    assert prep.used_opencv is True
    assert prep.shadow_removed is True
    assert prep.width > 0 and prep.height > 0


def test_cli_new_type_scaffolding_and_registry_reload(tmp_path: Path) -> None:
    """`scanlingo new-type <id>` creates valid YAML, addendum prompt, and pytest stub."""
    yaml_p, add_p, test_p = scaffold_new_type(
        "resident_parking_permit",
        label="Bewohnerparkausweis",
        consult_hint="none",
        root_dir=tmp_path,
    )
    assert yaml_p.is_file()
    assert add_p.is_file()
    assert test_p.is_file()

    load_config_registry.cache_clear()
    try:
        reg = load_config_registry(str(tmp_path / "config"))
        assert "resident_parking_permit" in reg.doc_types
        assert reg.doc_types["resident_parking_permit"].label == "Bewohnerparkausweis"
    finally:
        load_config_registry.cache_clear()

    assert cli_main(["eval", "--set", "regression"]) == 0
