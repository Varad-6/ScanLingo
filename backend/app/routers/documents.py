"""Document upload, listing (keyset cursor), processing, and English download endpoints."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal, cast

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db.models import AuditLog, Document, Extraction, GeneratedFile
from app.dependencies import get_db, get_storage
from app.schemas.document import (
    ActionPoint,
    BusinessProblem,
    DeadlineItem,
    DocumentListResponse,
    DocumentResponse,
    DocumentStatus,
    ExtractionResponse,
    FieldFeedbackRequest,
    FieldFeedbackResponse,
    KeywordItem,
    LetterIntelligence,
    PartyMetadata,
    ProcessDocumentRequest,
    PurgeExpiredResponse,
    SentPayloadResponse,
)
from app.services.exporter import export_english_document
from app.services.llm.factory import LLMUnavailableError
from app.services.pipeline import process_document_pipeline, retry_translation_from_cache
from app.services.storage import StorageBackend, validate_and_store_upload
from app.services.threads import serialize_case_threads

router = APIRouter(prefix="/documents", tags=["documents"])


def _serialize_extraction(ext: Extraction) -> ExtractionResponse:
    problems = [
        BusinessProblem.model_validate(item) for item in json.loads(ext.business_problems_json)
    ]
    actions = [ActionPoint.model_validate(item) for item in json.loads(ext.action_points_json)]
    keywords = [KeywordItem.model_validate(item) for item in json.loads(ext.keywords_json)]
    deadlines = [DeadlineItem.model_validate(item) for item in json.loads(ext.deadlines_json)]
    parties = PartyMetadata.model_validate(json.loads(ext.parties_json))
    warnings = [str(w) for w in json.loads(ext.validation_warnings_json)]
    trans_pending = (
        not ext.simple_english_text.strip()
        or "[translation unavailable]" in ext.simple_english_text
        or "translation_pending" in ext.model_used
    )

    return ExtractionResponse(
        raw_german_text=ext.raw_german_text,
        simple_english_text=ext.simple_english_text,
        intelligence=LetterIntelligence(
            summary_context=ext.summary_context,
            overdue_banner=parties.overdue_banner,
            business_problems=problems,
            action_points=actions,
            deadlines=deadlines,
            keywords=keywords,
            parties=parties,
            validation_warnings=warnings,
            low_confidence_summary=parties.low_confidence_summary,
            low_confidence_line_ids=parties.low_confidence_line_ids,
            translation_pending=trans_pending,
        ),
        ocr_engine_used=ext.ocr_engine_used,
        ocr_confidence=ext.ocr_confidence,
        model_used=ext.model_used,
        updated_at=ext.updated_at,
    )


def _serialize_document(doc: Document) -> DocumentResponse:
    return DocumentResponse(
        id=doc.id,
        original_filename=doc.original_filename,
        mime_type=doc.mime_type,
        sha256_hash=doc.sha256_hash,
        file_size_bytes=doc.file_size_bytes,
        status=cast(DocumentStatus, doc.status),
        error_code=doc.error_code,
        error_detail=doc.error_detail,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
        extraction=_serialize_extraction(doc.extraction) if doc.extraction else None,
    )


def _get_owned_document(db: Session, doc_id: str, owner_id: str = "default") -> Document:
    stmt = select(Document).where(and_(Document.id == doc_id, Document.owner_id == owner_id))
    doc = db.scalar(stmt)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    return doc


@router.post("", response_model=DocumentResponse, status_code=201)
async def upload_document(
    file: Annotated[UploadFile, File(...)],
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[StorageBackend, Depends(get_storage)],
) -> DocumentResponse:
    """Validate magic bytes, size, EXIF, and persist German letter securely."""
    raw_bytes = await file.read(settings.max_upload_bytes + 1)
    stored = validate_and_store_upload(
        raw_bytes=raw_bytes,
        original_filename=file.filename,
        owner_id="default",
        settings=settings,
        storage=storage,
    )

    doc = Document(
        owner_id="default",
        original_filename=stored.sanitized_filename,
        mime_type=stored.mime_type,
        sha256_hash=stored.sha256_hash,
        storage_key=stored.storage_key,
        file_size_bytes=stored.file_size_bytes,
        status="UPLOADED",
    )
    db.add(doc)
    db.flush()
    db.add(
        AuditLog(
            actor_id="default",
            document_id=doc.id,
            action="UPLOAD_CREATED",
            detail=f"mime={stored.mime_type}, bytes={stored.file_size_bytes}",
        )
    )
    db.commit()
    db.refresh(doc)
    return _serialize_document(doc)


@router.get("", response_model=DocumentListResponse)
def list_documents(
    db: Annotated[Session, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    cursor: Annotated[str | None, Query()] = None,
) -> DocumentListResponse:
    """List documents using O(log N + k) keyset cursor pagination."""
    owner_id = "default"
    total_count = (
        db.scalar(select(func.count()).select_from(Document).where(Document.owner_id == owner_id))
        or 0
    )

    stmt = select(Document).where(Document.owner_id == owner_id)
    if cursor:
        if "|" not in cursor:
            raise HTTPException(status_code=400, detail="Invalid pagination cursor.")
        ts_str, cur_id = cursor.split("|", 1)
        try:
            cur_ts = datetime.fromisoformat(ts_str)
        except ValueError as exc:
            raise HTTPException(
                status_code=400, detail="Invalid pagination cursor timestamp."
            ) from exc
        stmt = stmt.where(
            or_(
                Document.created_at < cur_ts,
                and_(Document.created_at == cur_ts, Document.id < cur_id),
            )
        )

    stmt = stmt.order_by(Document.created_at.desc(), Document.id.desc()).limit(limit + 1)
    rows = list(db.scalars(stmt))

    has_more = len(rows) > limit
    page_rows = rows[:limit]
    next_cursor: str | None = None
    if has_more and page_rows:
        last = page_rows[-1]
        next_cursor = f"{last.created_at.isoformat()}|{last.id}"

    return DocumentListResponse(
        items=[_serialize_document(row) for row in page_rows],
        next_cursor=next_cursor,
        total_count=int(total_count),
    )


@router.get("/threads")
def list_case_threads(db: Annotated[Session, Depends(get_db)]) -> dict[str, object]:
    """P8 Case Threads: group processed letters chronologically by sender + case ref."""
    rows = list(
        db.scalars(
            select(Document)
            .where(Document.owner_id == "default")
            .order_by(Document.created_at.desc())
            .limit(100)
        )
    )
    serialized = [_serialize_document(r) for r in rows]
    threads = serialize_case_threads(serialized)
    return {"threads": threads, "count": len(threads)}


@router.get("/{doc_id}", response_model=DocumentResponse)
def get_document(doc_id: str, db: Annotated[Session, Depends(get_db)]) -> DocumentResponse:
    """Fetch a single document and its extraction intelligence."""
    doc = _get_owned_document(db, doc_id)
    return _serialize_document(doc)


@router.get("/{doc_id}/file")
def get_document_file(
    doc_id: str,
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[StorageBackend, Depends(get_storage)],
) -> Response:
    """Stream the sanitized original upload for side-by-side UI inspection."""
    doc = _get_owned_document(db, doc_id)
    try:
        content = storage.get_bytes(doc.storage_key)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Stored file not found.") from exc
    return Response(
        content=content,
        media_type=doc.mime_type,
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.post("/{doc_id}/process", response_model=DocumentResponse)
async def process_document(
    doc_id: str,
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[StorageBackend, Depends(get_storage)],
    body: ProcessDocumentRequest | None = None,
) -> DocumentResponse:
    """Execute German OCR, Simple English translation, and structured intelligence extraction."""
    doc = _get_owned_document(db, doc_id)
    try:
        updated = await process_document_pipeline(
            doc=doc,
            db=db,
            storage=storage,
            settings=settings,
            llm_mode_override=body.llm_mode if body else None,
            ocr_engine_override=body.ocr_engine if body else None,
            fast_mode_override=body.fast_mode if body else None,
            cloud_vision_confirmed=bool(body.cloud_vision_confirmed) if body else False,
            cloud_full_page_confirmed=bool(body.cloud_full_page_confirmed) if body else False,
        )
        return _serialize_document(updated)
    except LLMUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/{doc_id}/sent-payload", response_model=SentPayloadResponse)
def get_sent_payload_audit(
    doc_id: str,
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
) -> SentPayloadResponse:
    """Return masked outbound cloud prompts and blurred crop thumbnails for UI transparency."""
    doc = _get_owned_document(db, doc_id)
    audit_file = settings.storage_local_dir.parent / "audit" / f"{doc.id}_sent_payload.json"
    if not audit_file.is_file():
        return SentPayloadResponse(document_id=doc.id)
    data = json.loads(audit_file.read_text(encoding="utf-8"))
    return SentPayloadResponse(
        document_id=doc.id,
        calls=list(data.get("calls", [])),
        total_tokens=int(data.get("total_tokens", 0)),
        total_cost_usd=float(data.get("total_cost_usd", 0.0)),
    )


@router.post("/{doc_id}/retry-translation", response_model=DocumentResponse)
async def retry_translation(
    doc_id: str,
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
    body: ProcessDocumentRequest | None = None,
) -> DocumentResponse:
    """Re-run translation reusing cached OCR and deterministic extraction without re-OCR."""
    doc = _get_owned_document(db, doc_id)
    try:
        updated = await retry_translation_from_cache(
            doc=doc,
            db=db,
            settings=settings,
            llm_mode_override=body.llm_mode if body else None,
            fast_mode_override=body.fast_mode if body else None,
        )
        return _serialize_document(updated)
    except LLMUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/{doc_id}/download")
def download_english_export(
    doc_id: str,
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[StorageBackend, Depends(get_storage)],
    format: Annotated[
        Literal[
            "english_txt",
            "english_md",
            "english_docx",
            "exact_report_docx",
            "exact_report_pdf",
            "cleaned_german_txt",
            "cleaned_german_docx",
            "exact_json",
        ],
        Query(),
    ] = "english_txt",
    include_sensitive: bool = Query(default=False),
) -> Response:
    """Download Plain-English translation or Exact-Format Correspondence Report."""
    doc = _get_owned_document(db, doc_id)
    serialized = _serialize_document(doc)
    show_sensitive = bool(settings.include_sensitive_in_export or include_sensitive)
    try:
        artifact = export_english_document(serialized, format, include_sensitive=show_sensitive)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    if format in ("exact_report_docx", "exact_report_pdf", "cleaned_german_docx"):
        ext = "pdf" if format == "exact_report_pdf" else "docx"
        gen_key = f"tenants/{doc.owner_id}/generated/{doc.id}/{format}.{ext}"
        storage.put_bytes(gen_key, artifact.content)
        existing_gen = db.scalar(
            select(GeneratedFile).where(
                and_(
                    GeneratedFile.document_id == doc.id,
                    GeneratedFile.format_type == format,
                )
            )
        )
        if existing_gen is None:
            db.add(
                GeneratedFile(
                    document_id=doc.id,
                    format_type=format,
                    storage_key=gen_key,
                    template_version="v1",
                )
            )
        else:
            existing_gen.storage_key = gen_key

    db.add(
        AuditLog(
            actor_id=doc.owner_id,
            document_id=doc.id,
            action="DOWNLOAD_EXPORT",
            detail=f"format={format}",
        )
    )
    db.commit()

    return Response(
        content=artifact.content,
        media_type=artifact.media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{artifact.filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/{doc_id}/feedback", response_model=FieldFeedbackResponse, status_code=201)
def record_field_feedback(
    doc_id: str,
    payload: FieldFeedbackRequest,
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
) -> FieldFeedbackResponse:
    """Save user field correction feedback for review dataset (never auto-trained)."""
    doc = _get_owned_document(db, doc_id)
    feedback_dir = settings.storage_local_dir.parent / "feedback"
    feedback_dir.mkdir(parents=True, exist_ok=True)
    record = {
        "recorded_at": datetime.now(UTC).isoformat(),
        "document_id": doc.id,
        "sha256_hash": doc.sha256_hash,
        "field_name": payload.field_name,
        "wrong_value": payload.wrong_value,
        "right_value": payload.right_value,
    }
    with (feedback_dir / "corrections.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    db.add(
        AuditLog(
            actor_id=doc.owner_id,
            document_id=doc.id,
            action="FIELD_FEEDBACK",
            detail=f"field={payload.field_name}",
        )
    )
    db.commit()
    return FieldFeedbackResponse(recorded=True, document_id=doc.id, field_name=payload.field_name)


@router.post("/purge-expired", response_model=PurgeExpiredResponse)
def purge_expired_documents(
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[StorageBackend, Depends(get_storage)],
) -> PurgeExpiredResponse:
    """Purge uploaded documents older than `RETENTION_DAYS` alongside generated artifacts."""
    cutoff = datetime.now(UTC) - timedelta(days=max(settings.retention_days, 1))
    expired = list(db.scalars(select(Document).where(Document.created_at < cutoff)))
    keys: list[str] = []
    for doc in expired:
        keys.append(doc.storage_key)
        keys.extend(gf.storage_key for gf in doc.generated_files)
        db.delete(doc)
    db.commit()
    for key in keys:
        storage.delete(key)
    return PurgeExpiredResponse(deleted_count=len(expired), retention_days=settings.retention_days)


@router.delete("/{doc_id}", status_code=204)
def delete_document(
    doc_id: str,
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[StorageBackend, Depends(get_storage)],
) -> Response:
    """GDPR purge: delete document record, extractions, generated reports, and binaries."""
    doc = _get_owned_document(db, doc_id)
    keys_to_delete = [doc.storage_key, *[gf.storage_key for gf in doc.generated_files]]
    db.delete(doc)
    db.commit()
    for key in keys_to_delete:
        storage.delete(key)
    return Response(status_code=204)
