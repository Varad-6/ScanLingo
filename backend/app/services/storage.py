"""Upload validation, EXIF sanitization, and storage backend abstraction."""

from __future__ import annotations

import hashlib
import io
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from PIL import Image, ImageOps, UnidentifiedImageError

from app.config import Settings

ALLOWED_MIME_EXTENSIONS: dict[str, str] = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "application/pdf": "pdf",
}

_PDF_DANGEROUS_TOKENS = (b"/JavaScript", b"/JS ", b"/JS\n", b"/JS\r", b"/Launch")


class UploadValidationError(Exception):
    """Raised when an uploaded file violates security or format policy."""

    def __init__(self, detail: str, code: str, status_code: int = 400) -> None:
        super().__init__(detail)
        self.detail = detail
        self.code = code
        self.status_code = status_code


@dataclass(frozen=True)
class StoredObject:
    """Result of validating and persisting a binary object."""

    storage_key: str
    sha256_hash: str
    mime_type: str
    file_size_bytes: int
    sanitized_filename: str


class StorageBackend(Protocol):
    """Abstract binary object storage (Local disk in MVP, MinIO/S3 in prod)."""

    def put_bytes(self, storage_key: str, data: bytes) -> None:
        """Persist bytes under storage_key."""
        ...

    def get_bytes(self, storage_key: str) -> bytes:
        """Read bytes for storage_key."""
        ...

    def delete(self, storage_key: str) -> None:
        """Delete object at storage_key if present."""
        ...

    def is_healthy(self) -> bool:
        """Verify storage backend is writable/reachable."""
        ...


class LocalStorageBackend:
    """Local filesystem storage enforcing path-traversal confinement."""

    def __init__(self, root_dir: Path) -> None:
        self._root = root_dir.resolve()
        self._root.mkdir(parents=True, exist_ok=True)

    def _resolve_safe(self, storage_key: str) -> Path:
        candidate = (self._root / storage_key).resolve()
        if not candidate.is_relative_to(self._root):
            raise UploadValidationError(
                "Invalid storage key path.", code="INVALID_STORAGE_KEY", status_code=400
            )
        return candidate

    def put_bytes(self, storage_key: str, data: bytes) -> None:
        target = self._resolve_safe(storage_key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def get_bytes(self, storage_key: str) -> bytes:
        target = self._resolve_safe(storage_key)
        if not target.is_file():
            raise FileNotFoundError(f"Stored object not found: {storage_key}")
        return target.read_bytes()

    def delete(self, storage_key: str) -> None:
        target = self._resolve_safe(storage_key)
        if target.is_file():
            target.unlink()

    def is_healthy(self) -> bool:
        return self._root.is_dir()


def detect_mime_from_magic_bytes(data: bytes) -> str | None:
    """Identify supported file types strictly from magic bytes."""
    if len(data) < 12:
        return None
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    return None


def sanitize_filename(filename: str | None) -> str:
    """Strip directory components and unsafe characters for display metadata."""
    base = Path(filename or "letter").name
    cleaned = re.sub(r"[^A-Za-z0-9._\- ]+", "_", base).strip(" ._")
    return (cleaned or "letter")[:200]


def _strip_exif_and_validate_image(data: bytes, mime_type: str, max_pixels: int) -> bytes:
    """Validate image integrity against decompression bombs and strip EXIF metadata."""
    Image.MAX_IMAGE_PIXELS = max_pixels
    try:
        with Image.open(io.BytesIO(data)) as img:
            img.verify()
        with Image.open(io.BytesIO(data)) as img:
            transposed = ImageOps.exif_transpose(img)
            out = io.BytesIO()
            fmt = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}[mime_type]
            if fmt == "JPEG" and transposed.mode not in ("RGB", "L"):
                transposed = transposed.convert("RGB")
            transposed.save(out, format=fmt)
            return out.getvalue()
    except Image.DecompressionBombError as exc:
        raise UploadValidationError(
            "Image resolution exceeds maximum allowed pixel budget.",
            code="IMAGE_BOMB_REJECTED",
            status_code=400,
        ) from exc
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
        raise UploadValidationError(
            "Uploaded image is corrupted or unreadable.",
            code="CORRUPT_IMAGE",
            status_code=400,
        ) from exc


def _validate_pdf_safety(data: bytes) -> None:
    """Reject PDFs containing embedded JavaScript or Launch actions."""
    for token in _PDF_DANGEROUS_TOKENS:
        if token in data:
            raise UploadValidationError(
                "PDF contains active script or launch actions and was rejected.",
                code="UNSAFE_PDF_CONTENT",
                status_code=400,
            )


def validate_and_store_upload(
    *,
    raw_bytes: bytes,
    original_filename: str | None,
    owner_id: str,
    settings: Settings,
    storage: StorageBackend,
) -> StoredObject:
    """Validate upload magic bytes, size, and safety, then persist under a UUID key."""
    if not raw_bytes:
        raise UploadValidationError("Uploaded file is empty.", code="EMPTY_FILE", status_code=400)

    if len(raw_bytes) > settings.max_upload_bytes:
        raise UploadValidationError(
            f"File exceeds maximum allowed size of {settings.max_upload_mb} MB.",
            code="PAYLOAD_TOO_LARGE",
            status_code=413,
        )

    mime_type = detect_mime_from_magic_bytes(raw_bytes)
    if mime_type is None or mime_type not in ALLOWED_MIME_EXTENSIONS:
        raise UploadValidationError(
            "Unsupported file type. Upload a JPEG, PNG, WebP image or PDF document.",
            code="UNSUPPORTED_FILE_TYPE",
            status_code=400,
        )

    if mime_type == "application/pdf":
        _validate_pdf_safety(raw_bytes)
        clean_bytes = raw_bytes
    else:
        clean_bytes = _strip_exif_and_validate_image(
            raw_bytes, mime_type, settings.max_image_pixels
        )

    now = datetime.now(UTC)
    ext = ALLOWED_MIME_EXTENSIONS[mime_type]
    storage_key = f"raw/{owner_id}/{now:%Y}/{now:%m}/{uuid.uuid4()}.{ext}"
    sha256_hash = hashlib.sha256(clean_bytes).hexdigest()
    storage.put_bytes(storage_key, clean_bytes)

    return StoredObject(
        storage_key=storage_key,
        sha256_hash=sha256_hash,
        mime_type=mime_type,
        file_size_bytes=len(clean_bytes),
        sanitized_filename=sanitize_filename(original_filename),
    )
