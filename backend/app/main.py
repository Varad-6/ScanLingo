"""ScanLingo FastAPI application entry point."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import Settings, get_settings
from app.routers import documents, health
from app.schemas.common import ErrorResponse
from app.services.storage import UploadValidationError


def create_app(settings_override: Settings | None = None) -> FastAPI:
    """Construct configured FastAPI application enforcing fail-closed cloud PII guardrails."""
    settings = settings_override or get_settings()
    settings.validate_cloud_safety()
    app = FastAPI(
        title=settings.app_name,
        version="0.3.0",
        description="German Letter OCR, Simple English Translation & Intelligence API",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization"],
    )

    @app.exception_handler(UploadValidationError)
    async def upload_validation_handler(
        _request: Request, exc: UploadValidationError
    ) -> JSONResponse:
        payload = ErrorResponse(detail=exc.detail, code=exc.code, timestamp=datetime.now(UTC))
        return JSONResponse(status_code=exc.status_code, content=payload.model_dump(mode="json"))

    @app.exception_handler(HTTPException)
    async def http_exception_handler(_request: Request, exc: HTTPException) -> JSONResponse:
        payload = ErrorResponse(
            detail=str(exc.detail),
            code=f"HTTP_{exc.status_code}",
            timestamp=datetime.now(UTC),
        )
        return JSONResponse(status_code=exc.status_code, content=payload.model_dump(mode="json"))

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_request: Request, _exc: Exception) -> JSONResponse:
        payload = ErrorResponse(
            detail="An unexpected internal error occurred.",
            code="INTERNAL_SERVER_ERROR",
            timestamp=datetime.now(UTC),
        )
        return JSONResponse(status_code=500, content=payload.model_dump(mode="json"))

    app.include_router(health.router, prefix="/api/v1")
    app.include_router(documents.router, prefix="/api/v1")
    return app


app = create_app()
