"""SQLAlchemy ORM models for ScanLingo."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


def _utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(UTC)


def _new_uuid() -> str:
    """Generate string UUID primary key."""
    return str(uuid.uuid4())


class Document(Base):
    """Uploaded German letter metadata and storage reference."""

    __tablename__ = "documents"
    __table_args__ = (Index("ix_documents_owner_created_id", "owner_id", "created_at", "id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    owner_id: Mapped[str] = mapped_column(String(64), default="default", index=True)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    sha256_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="UPLOADED", nullable=False, index=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now
    )

    extraction: Mapped[Extraction | None] = relationship(
        back_populates="document", cascade="all, delete-orphan", uselist=False
    )
    generated_files: Mapped[list[GeneratedFile]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )
    audit_logs: Mapped[list[AuditLog]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )


class Extraction(Base):
    """German OCR text, Simple English translation, and structured intelligence."""

    __tablename__ = "extractions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    document_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    raw_german_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    simple_english_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    summary_context: Mapped[str] = mapped_column(Text, default="", nullable=False)
    business_problems_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    action_points_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    keywords_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    deadlines_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    parties_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    validation_warnings_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    ocr_engine_used: Mapped[str] = mapped_column(String(64), default="unknown", nullable=False)
    ocr_confidence: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    model_used: Mapped[str] = mapped_column(String(128), default="unknown", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now
    )

    document: Mapped[Document] = relationship(back_populates="extraction")


class GeneratedFile(Base):
    """Exported English or exact-format generated documents stored in object storage."""

    __tablename__ = "generated_files"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    document_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    format_type: Mapped[str] = mapped_column(String(32), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    template_version: Mapped[str] = mapped_column(String(32), default="v1", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)

    document: Mapped[Document] = relationship(back_populates="generated_files")


class AuditLog(Base):
    """Security and lifecycle audit log for document operations."""

    __tablename__ = "audit_logs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    actor_id: Mapped[str] = mapped_column(String(64), default="default", nullable=False)
    document_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=True, index=True
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    detail: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now)

    document: Mapped[Document | None] = relationship(back_populates="audit_logs")
