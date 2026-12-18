"""Shared response schemas for health, readiness, and structured errors."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class ErrorResponse(BaseModel):
    """Structured API error envelope (never leaks Python tracebacks)."""

    detail: str
    code: str
    timestamp: datetime


class HealthResponse(BaseModel):
    """Liveness endpoint response."""

    status: Literal["ok"]
    app: str
    timestamp: datetime


class RuntimeCapabilities(BaseModel):
    """Non-secret runtime status surfaced to UI."""

    ocr_engine: str
    llm_provider_mode: str
    llm_mode: str = "hybrid"
    ollama_configured: bool
    api_key_configured: bool
    worker_concurrency: int
    llm_online: bool = False
    llm_model_ready: bool = False
    llm_status_detail: str | None = None
    local_status: Literal["online", "offline"] = "offline"
    cloud_status: Literal["off", "ready", "error"] = "off"
    cloud_provider: str | None = None
    cloud_model_text: str | None = None
    cloud_model_vision: str | None = None
    cloud_vision_enabled: bool = False
    cloud_mask_pii: bool = True
    cloud_max_usd_per_doc: float = 0.10
    cloud_status_detail: str | None = None


class CloudConnectionTestResponse(BaseModel):
    """Sanitized result from testing the configured cloud endpoint."""

    ok: bool
    provider: str
    model: str
    latency_ms: float
    detail: str


class ReadinessResponse(BaseModel):
    """Readiness check validating DB and storage reachability."""

    status: Literal["ready", "degraded"]
    database: Literal["ok", "error"]
    storage: Literal["ok", "error"]
    runtime: RuntimeCapabilities
    timestamp: datetime
