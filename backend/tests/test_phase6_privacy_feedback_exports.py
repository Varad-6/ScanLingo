"""Phase 6 (P6) tests: unified PII masking across exports, field feedback & retention purge."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from app.config import Settings
from app.db.models import Document
from app.db.session import create_db_engine, create_session_factory
from app.services.privacy import mask_sensitive_text, scan_pii_leakage
from fastapi.testclient import TestClient
from tests.conftest import make_png_bytes


def test_unified_privacy_masking_and_leak_scanner() -> None:
    """Verify uniform masking of IBANs, PINs, Steuer-IDs, DOBs across outputs & zero leaks."""
    raw = (
        "IBAN: DE50 6600 0000 0067 0015 10 | PIN: 427186 | "
        "Steuer-ID: 12345678911 | Geboren am 22.09.1983"
    )
    assert len(scan_pii_leakage(raw)) == 3
    masked = mask_sensitive_text(raw, include_sensitive=False)
    assert "6600 0000" not in masked
    assert "427186" not in masked
    assert "12345678911" not in masked
    assert "22.09.1983" not in masked and "**.**.1983" in masked
    assert scan_pii_leakage(masked) == []
    assert mask_sensitive_text(raw, include_sensitive=True) == raw


def test_feedback_endpoint_masked_exports_toggle_and_retention_purge(
    client: TestClient, test_settings: Settings
) -> None:
    """Test /feedback JSONL storage, /download masking toggle, and /purge-expired cleanup."""
    up = client.post(
        "/api/v1/documents",
        files={"file": ("letter.png", make_png_bytes(), "image/png")},
    )
    assert up.status_code == 201
    doc_id = up.json()["id"]

    proc = client.post(f"/api/v1/documents/{doc_id}/process", json={"fast_mode": True})
    assert proc.status_code == 200
    body = proc.json()
    assert body["extraction"]["intelligence"]["parties"]["pipeline_level"] in (
        "L1_DETERMINISTIC",
        "L2_LLM",
    )

    fb = client.post(
        f"/api/v1/documents/{doc_id}/feedback",
        json={
            "field_name": "sender",
            "wrong_value": "Finanzamt",
            "right_value": "Finanzamt Mitte",
        },
    )
    assert fb.status_code == 201
    fb_file = test_settings.storage_local_dir.parent / "feedback" / "corrections.jsonl"
    assert fb_file.is_file()
    saved_rec = json.loads(fb_file.read_text(encoding="utf-8").splitlines()[-1])
    assert saved_rec["right_value"] == "Finanzamt Mitte"

    dl_txt = client.get(f"/api/v1/documents/{doc_id}/download?format=english_txt")
    assert dl_txt.status_code == 200
    assert scan_pii_leakage(dl_txt.text) == []

    engine = create_db_engine(test_settings)
    sf = create_session_factory(engine)
    try:
        with sf() as session:
            db_doc = session.get(Document, doc_id)
            assert db_doc is not None
            db_doc.created_at = datetime.now(UTC) - timedelta(days=60)
            session.commit()
    finally:
        engine.dispose()

    purge = client.post("/api/v1/documents/purge-expired")
    assert purge.status_code == 200
    assert purge.json()["deleted_count"] == 1
