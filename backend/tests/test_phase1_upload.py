"""Phase 1 tests: health, readiness, magic-byte upload security, SQLite WAL, and pagination."""

from __future__ import annotations

import io
from pathlib import Path

from app.config import Settings
from fastapi.testclient import TestClient
from PIL import Image
from tests.conftest import make_jpeg_with_exif_bytes, make_png_bytes


def test_health_and_readiness(client: TestClient) -> None:
    health = client.get("/api/v1/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    ready = client.get("/api/v1/ready")
    assert ready.status_code == 200
    body = ready.json()
    assert body["status"] == "ready"
    assert body["database"] == "ok"
    assert body["storage"] == "ok"
    assert "llm_api_key" not in str(body)


def test_upload_valid_png_and_strip_jpeg_exif(client: TestClient, test_settings: Settings) -> None:
    png_bytes = make_png_bytes()
    resp = client.post(
        "/api/v1/documents",
        files={"file": ("../evil/brief_2026.png", png_bytes, "image/png")},
    )
    assert resp.status_code == 201
    doc = resp.json()
    assert doc["status"] == "UPLOADED"
    assert doc["mime_type"] == "image/png"
    assert doc["original_filename"] == "brief_2026.png"

    jpeg_bytes = make_jpeg_with_exif_bytes()
    resp_jpg = client.post(
        "/api/v1/documents",
        files={"file": ("photo.jpg", jpeg_bytes, "image/jpeg")},
    )
    assert resp_jpg.status_code == 201
    doc_id = resp_jpg.json()["id"]

    file_resp = client.get(f"/api/v1/documents/{doc_id}/file")
    assert file_resp.status_code == 200
    with Image.open(io.BytesIO(file_resp.content)) as stored_img:
        assert len(stored_img.getexif()) == 0

    del_resp = client.delete(f"/api/v1/documents/{doc_id}")
    assert del_resp.status_code == 204
    assert client.get(f"/api/v1/documents/{doc_id}").status_code == 404
    stored_files = list(Path(test_settings.storage_local_dir).rglob("*.jpg"))
    assert stored_files == []


def test_upload_rejects_spoofed_magic_bytes_oversize_and_js_pdf(
    client: TestClient, test_settings: Settings
) -> None:
    spoof = client.post(
        "/api/v1/documents",
        files={"file": ("fake.png", b"not a real png image payload", "image/png")},
    )
    assert spoof.status_code == 400
    assert spoof.json()["code"] == "UNSUPPORTED_FILE_TYPE"

    empty = client.post(
        "/api/v1/documents",
        files={"file": ("empty.png", b"", "image/png")},
    )
    assert empty.status_code == 400
    assert empty.json()["code"] == "EMPTY_FILE"

    oversized = b"%PDF-1.4\n" + (b"0" * (test_settings.max_upload_bytes + 10))
    big = client.post(
        "/api/v1/documents",
        files={"file": ("huge.pdf", oversized, "application/pdf")},
    )
    assert big.status_code == 413
    assert big.json()["code"] == "PAYLOAD_TOO_LARGE"

    malicious_pdf = b"%PDF-1.7\n1 0 obj\n<< /JavaScript (app.alert(1)) >>\nendobj"
    bad_pdf = client.post(
        "/api/v1/documents",
        files={"file": ("script.pdf", malicious_pdf, "application/pdf")},
    )
    assert bad_pdf.status_code == 400
    assert bad_pdf.json()["code"] == "UNSAFE_PDF_CONTENT"

    corrupt_png = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + (b"\xff" * 20)
    bad_png = client.post(
        "/api/v1/documents",
        files={"file": ("broken.png", corrupt_png, "image/png")},
    )
    assert bad_png.status_code == 400
    assert bad_png.json()["code"] == "CORRUPT_IMAGE"


def test_keyset_cursor_pagination(client: TestClient) -> None:
    ids: list[str] = []
    for idx in range(3):
        resp = client.post(
            "/api/v1/documents",
            files={"file": (f"letter_{idx}.png", make_png_bytes(), "image/png")},
        )
        assert resp.status_code == 201
        ids.append(resp.json()["id"])

    page1 = client.get("/api/v1/documents?limit=2").json()
    assert page1["total_count"] == 3
    assert len(page1["items"]) == 2
    assert page1["next_cursor"] is not None

    page2 = client.get(f"/api/v1/documents?limit=2&cursor={page1['next_cursor']}").json()
    assert len(page2["items"]) == 1
    assert page2["next_cursor"] is None

    seen = [item["id"] for item in page1["items"]] + [item["id"] for item in page2["items"]]
    assert set(seen) == set(ids)
