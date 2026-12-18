"""Health, readiness, and non-secret LLM runtime capability endpoints."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.dependencies import get_db, get_storage
from app.schemas.common import (
    CloudConnectionTestResponse,
    HealthResponse,
    ReadinessResponse,
    RuntimeCapabilities,
)
from app.services.llm.factory import test_cloud_connection
from app.services.llm.ollama_provider import OllamaProvider
from app.services.storage import StorageBackend

router = APIRouter(tags=["health"])


async def _build_runtime_capabilities(settings: Settings) -> RuntimeCapabilities:
    api_key_set = settings.has_cloud_api_key
    ollama = OllamaProvider(
        base_url=settings.ollama_base_url,
        model=settings.ollama_model,
        keep_alive=settings.ollama_keep_alive,
        timeout_seconds=settings.ollama_timeout_seconds,
    )
    ollama_reachable = await ollama.is_reachable()
    model_ready = await ollama.has_model() if ollama_reachable else False
    local_status: Literal["online", "offline"] = "online" if ollama_reachable else "offline"

    cloud_status: Literal["off", "ready", "error"] = "off"
    cloud_detail = "No cloud key configured (running local-only)"
    if settings.llm_mode == "local_only" or not settings.cloud_enabled:
        cloud_status = "off"
        cloud_detail = "Disabled by LLM_MODE=local_only"
    elif api_key_set:
        if not settings.cloud_mask_pii or not settings.pii_redact_before_external_api:
            cloud_status = "error"
            cloud_detail = "Fail-closed error: CLOUD_MASK_PII=false while API key is present"
        else:
            cloud_status = "ready"
            cloud_detail = f"Ready ({settings.llm_provider}:{settings.llm_model_text}, PII masked)"

    llm_online = ollama_reachable or cloud_status == "ready"
    detail = (
        f"Ollama online ({settings.ollama_model})"
        if model_ready
        else (
            "Ollama reachable (primary model not pulled)"
            if ollama_reachable
            else (
                f"Cloud ready ({settings.llm_model_text})"
                if cloud_status == "ready"
                else (
                    cloud_detail
                    if cloud_status == "error"
                    else "Local Ollama offline; using L1 deterministic / opus-mt fallback"
                )
            )
        )
    )
    return RuntimeCapabilities(
        ocr_engine=settings.ocr_engine,
        llm_provider_mode=settings.llm_provider,
        llm_mode=settings.llm_mode,
        ollama_configured=bool(settings.ollama_base_url),
        api_key_configured=api_key_set,
        worker_concurrency=settings.worker_concurrency,
        llm_online=llm_online,
        llm_model_ready=model_ready,
        llm_status_detail=detail,
        local_status=local_status,
        cloud_status=cloud_status,
        cloud_provider=settings.llm_provider if api_key_set else None,
        cloud_model_text=settings.llm_model_text,
        cloud_model_vision=settings.llm_model_vision,
        cloud_vision_enabled=settings.cloud_vision_enabled,
        cloud_mask_pii=settings.cloud_mask_pii,
        cloud_max_usd_per_doc=settings.cloud_max_usd_per_doc,
        cloud_status_detail=cloud_detail,
    )


@router.get("/health", response_model=HealthResponse)
def health_check(settings: Annotated[Settings, Depends(get_settings)]) -> HealthResponse:
    """Liveness check for load balancers."""
    return HealthResponse(status="ok", app=settings.app_name, timestamp=datetime.now(UTC))


@router.get("/ready", response_model=ReadinessResponse)
async def readiness_check(
    settings: Annotated[Settings, Depends(get_settings)],
    db: Annotated[Session, Depends(get_db)],
    storage: Annotated[StorageBackend, Depends(get_storage)],
) -> ReadinessResponse:
    """Readiness check verifying database, storage, and live local + cloud LLM status."""
    db_ok = True
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        db_ok = False

    storage_ok = storage.is_healthy()
    runtime = await _build_runtime_capabilities(settings)

    return ReadinessResponse(
        status="ready" if (db_ok and storage_ok) else "degraded",
        database="ok" if db_ok else "error",
        storage="ok" if storage_ok else "error",
        runtime=runtime,
        timestamp=datetime.now(UTC),
    )


@router.get("/health/llm", response_model=RuntimeCapabilities)
async def llm_status_check(
    settings: Annotated[Settings, Depends(get_settings)],
) -> RuntimeCapabilities:
    """Return local Ollama and cloud escalation availability badges (never exposes keys)."""
    return await _build_runtime_capabilities(settings)


@router.post("/health/llm/test", response_model=CloudConnectionTestResponse)
async def llm_connection_probe(
    settings: Annotated[Settings, Depends(get_settings)],
) -> CloudConnectionTestResponse:
    """Send a harmless fixed ping to verify cloud provider credentials without PII or keys."""
    result = await test_cloud_connection(settings)
    return CloudConnectionTestResponse.model_validate(result)
