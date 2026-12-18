"""Final Phase P7 & P8 tests: corpus label pre-fill, mode/split eval & case threads."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml
from app.schemas.document import (
    DeadlineItem,
    DocumentResponse,
    ExtractionResponse,
    LetterIntelligence,
    PartyMetadata,
)
from app.services.threads import build_case_threads
from fastapi.testclient import TestClient
from scanlingo.cli import prefill_corpus_label
from scanlingo.eval import main as eval_main
from scanlingo.eval import run_eval
from tests.conftest import make_png_bytes


@pytest.mark.asyncio
async def test_p7_label_prefill_leaves_reviewed_false(tmp_path: Path) -> None:
    """`scanlingo label` generates a draft YAML with reviewed=false until user confirms."""
    img = tmp_path / "sample.png"
    img.write_bytes(make_png_bytes(400, 300))
    sha = hashlib.sha256(img.read_bytes()).hexdigest()

    # Patch ocr_engine via Settings default or allow mock in temp workspace
    from unittest.mock import AsyncMock, patch

    from app.services.ocr.base import OcrLine, OCRResult

    mock_ocr = OCRResult(
        text="Finanzamt Test\nDatum: 10.12.2026\nMahnung über 50,00 EUR",
        confidence=0.95,
        engine_used="mock",
        lines=[
            OcrLine(line_id="L001", text="Finanzamt Test"),
            OcrLine(line_id="L002", text="Datum: 10.12.2026"),
            OcrLine(line_id="L003", text="Mahnung über 50,00 EUR"),
        ],
    )
    with patch("scanlingo.cli.run_ocr", new=AsyncMock(return_value=mock_ocr)):
        lbl_path = await prefill_corpus_label(img, root_dir=tmp_path, interactive=False)

    assert lbl_path.is_file()
    data = yaml.safe_load(lbl_path.read_text(encoding="utf-8"))
    assert data["sha256"] == sha
    assert data["reviewed"] is False


def test_p7_eval_modes_splits_and_regression_gate() -> None:
    """Eval supports `--mode` and `--split`, counts reviewed only, and passes regression gate."""
    reg = run_eval("regression", mode="local_only")
    assert reg["overall_field_accuracy"] >= 0.95
    assert reg["leaked_placeholders"] == 0
    assert reg["invented_numbers_in_english"] == 0
    assert eval_main(["--set", "regression", "--mode", "local_only"]) == 0

    hyb = run_eval("dev", mode="hybrid", split="dev")
    assert "delta_vs_local_only" in hyb
    assert hyb["pii_leaks"] == 0


def test_p8_case_threads_group_and_flag_superseded_deadlines(client: TestClient) -> None:
    """Sequential letters sharing sender+case ref group chronologically with superseded flag."""
    now = datetime.now(UTC)

    def _make_doc(doc_id: str, doc_type: str, dt: str, dl: str) -> DocumentResponse:
        return DocumentResponse(
            id=doc_id,
            original_filename=f"{doc_id}.jpg",
            mime_type="image/jpeg",
            sha256_hash="a" * 64,
            file_size_bytes=1024,
            status="READY",
            created_at=now,
            updated_at=now,
            extraction=ExtractionResponse(
                raw_german_text="Bescheid Az. 123-456",
                simple_english_text="Notice Ref 123-456",
                ocr_engine_used="mock",
                ocr_confidence=0.95,
                model_used="mock",
                updated_at=now,
                intelligence=LetterIntelligence(
                    summary_context="Summary",
                    deadlines=[DeadlineItem(description="Due", iso_date=dl, raw_german_date=dl)],
                    parties=PartyMetadata(
                        sender="Municipal Traffic Office",
                        doc_type=doc_type,
                        letter_date_iso=dt,
                        reference_numbers=["123-456"],
                    ),
                ),
            ),
        )

    d1 = _make_doc("doc_1", "warning_fine_payment", "2026-10-01", "2026-10-10")
    d2 = _make_doc("doc_2", "fine_reminder", "2026-10-20", "2026-10-30")
    threads = build_case_threads([d2, d1])
    assert len(threads) == 1
    assert [n.document_id for n in threads[0].documents] == ["doc_1", "doc_2"]
    assert threads[0].documents[0].superseded_by_doc_id == "doc_2"
    assert threads[0].documents[1].escalation_stage == "reminder"

    r = client.get("/api/v1/documents/threads")
    assert r.status_code == 200
    assert "threads" in r.json()
