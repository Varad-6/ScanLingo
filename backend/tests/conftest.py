"""Pytest fixtures providing isolated SQLite WAL DB and LocalStorageBackend."""

from __future__ import annotations

import io
from collections.abc import Generator
from pathlib import Path

import pytest
from app.config import Settings, get_settings
from app.db.session import create_db_engine, create_session_factory, get_session, init_db
from app.dependencies import get_db, get_storage
from app.main import create_app
from app.services.storage import LocalStorageBackend
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.orm import Session


@pytest.fixture()
def test_settings(tmp_path: Path) -> Settings:
    """Create isolated settings per test."""
    db_file = tmp_path / "test_scanlingo.db"
    storage_dir = tmp_path / "storage"
    return Settings(
        app_env="test",
        database_url=f"sqlite:///{db_file.as_posix()}",
        storage_local_dir=storage_dir,
        max_upload_mb=1,
        ocr_engine="mock",
        llm_provider="ollama",
    )


@pytest.fixture()
def client(test_settings: Settings) -> Generator[TestClient, None, None]:
    """FastAPI TestClient wired to isolated DB and storage."""
    engine = create_db_engine(test_settings)
    init_db(engine)
    session_factory = create_session_factory(engine)
    storage = LocalStorageBackend(test_settings.storage_local_dir)

    def override_get_db() -> Generator[Session, None, None]:
        yield from get_session(session_factory)

    app = create_app()
    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_storage] = lambda: storage

    with TestClient(app) as tc:
        yield tc

    engine.dispose()


def make_png_bytes(width: int = 120, height: int = 80) -> bytes:
    """Create valid in-memory PNG bytes."""
    img = Image.new("RGB", (width, height), color=(245, 245, 240))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def make_jpeg_with_exif_bytes() -> bytes:
    """Create JPEG with synthetic EXIF MakerNote/Software tag."""
    img = Image.new("RGB", (100, 100), color=(255, 255, 255))
    exif = img.getexif()
    exif[0x010F] = "SensitiveCameraGPS"
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())
    return buf.getvalue()
