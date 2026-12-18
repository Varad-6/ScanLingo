"""Typed application configuration loaded from environment / .env via pydantic-settings."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings with strict .env secret boundary."""

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "ScanLingo"
    app_env: Literal["development", "staging", "production", "test"] = "development"
    log_level: str = "INFO"

    debug_artifacts: bool = Field(
        default=False,
        validation_alias=AliasChoices("DEBUG", "DEBUG_ARTIFACTS"),
    )
    debug_dir: Path = Path("./data/debug")
    mask_sensitive: bool = True
    include_sensitive_in_export: bool = False
    retention_days: int = 30
    postal_days: int = 3
    holiday_region: str = "BW"
    target_language: str = "en"

    api_host: str = "127.0.0.1"
    api_port: int = 8000
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )

    database_url: str = "sqlite:///./data/scanlingo.db"

    storage_backend: Literal["local", "s3"] = "local"
    storage_local_dir: Path = Path("./data/storage")
    max_upload_mb: int = 20
    max_image_pixels: int = 40_000_000
    image_max_edge_px: int = 2400

    worker_concurrency: int = 1

    # OCR engine settings (PaddleOCR default subprocess worker; legacy fallbacks kept cleanly)
    ocr_engine: Literal["auto", "paddleocr", "rapidocr", "tesseract", "german_ocr_vlm", "mock"] = (
        "auto"
    )
    paddle_python_path: Path = Path("./.venv312/Scripts/python.exe")
    paddle_lang: str = "de"
    paddle_enable_orientation: bool = True
    paddle_enable_unwarping: bool = False
    ocr_retry_conf_threshold: float = 0.80
    tesseract_lang: str = "deu"

    # LLM & Translation routing (Local Ollama default; cloud optional escalation when key set)
    llm_mode: Literal["local_only", "hybrid", "cloud_preferred"] = "hybrid"
    llm_provider: Literal[
        "auto", "ollama", "api", "openai", "openai_compatible", "anthropic", "gemini"
    ] = "ollama"
    ollama_base_url: str = Field(
        default="http://127.0.0.1:11434",
        validation_alias=AliasChoices("OLLAMA_HOST", "OLLAMA_BASE_URL"),
    )
    ollama_model: str = Field(
        default="qwen2.5:7b-instruct",
        validation_alias=AliasChoices("LLM_MODEL", "OLLAMA_MODEL"),
    )
    ollama_fallback_model: str = "qwen2.5:3b"
    ollama_vlm_model: str = "Keyvan/german-ocr-3.1"
    ollama_keep_alive: str = "10m"
    ollama_timeout_seconds: float = 240.0
    ollama_num_ctx: int = 8192
    ollama_seed: int = 42

    # Fast / fallback translation path
    fast_mode: bool = False
    opus_mt_model: str = "Helsinki-NLP/opus-mt-de-en"

    # Cloud API provider settings (empty key by default; strictly fail-closed on unmasked PII)
    cloud_enabled: bool = True
    cloud_vision_enabled: bool = False
    cloud_mask_pii: bool = True
    cloud_zero_retention: bool = True
    cloud_max_usd_per_doc: float = 0.10
    cloud_max_tokens_per_doc: int = 40000
    cloud_timeout_s: float = 45.0
    cloud_max_crops_per_doc: int = 6
    escalation_ocr_conf_threshold: float = 0.80
    escalation_claims_drop_ratio: float = 0.30
    escalation_classifier_gap_threshold: float = 1.5
    api_provider_type: Literal["openai", "openai_compatible", "anthropic", "gemini"] = (
        "openai_compatible"
    )
    llm_base_url: str = Field(
        default="https://api.openai.com/v1",
        validation_alias=AliasChoices(
            "LLM_BASE_URL", "llm_base_url", "LLM_API_BASE_URL", "llm_api_base_url"
        ),
    )
    llm_api_key: SecretStr | None = None
    llm_model_text: str = Field(
        default="gpt-4o-mini",
        validation_alias=AliasChoices(
            "LLM_MODEL_TEXT", "llm_model_text", "LLM_API_MODEL", "llm_api_model"
        ),
    )
    llm_model_vision: str = Field(
        default="gpt-4o-mini",
        validation_alias=AliasChoices("LLM_MODEL_VISION", "llm_model_vision"),
    )
    pii_redact_before_external_api: bool = True

    config_dir: Path = Path("../config")
    glossary_path: Path = Path("../config/glossary_de_en")
    prompts_dir: Path = Path("../prompts")

    @property
    def llm_api_base_url(self) -> str:
        """Backward-compatible accessor for cloud base URL."""
        return self.llm_base_url

    @property
    def llm_api_model(self) -> str:
        """Backward-compatible accessor for default cloud text model."""
        return self.llm_model_text

    @property
    def has_cloud_api_key(self) -> bool:
        """True iff a non-empty cloud LLM API key is configured."""
        return bool(self.llm_api_key and self.llm_api_key.get_secret_value().strip())

    def cloud_is_allowed(self, mode_override: str | None = None) -> bool:
        """Return True when cloud escalation is configured, permitted, and PII-safe."""
        effective_mode = mode_override or self.llm_mode
        if effective_mode == "local_only" or not self.cloud_enabled or not self.has_cloud_api_key:
            return False
        return bool(self.cloud_mask_pii and self.pii_redact_before_external_api)

    def validate_cloud_safety(self, *, mode_override: str | None = None) -> None:
        """Fail closed if a cloud key is set while CLOUD_MASK_PII=false."""
        effective_mode = mode_override or self.llm_mode
        if (
            self.has_cloud_api_key
            and effective_mode != "local_only"
            and self.cloud_enabled
            and (not self.cloud_mask_pii or not self.pii_redact_before_external_api)
        ):
            raise CloudSafetyConfigError(
                "Refusing cloud LLM calls: LLM_API_KEY is set while CLOUD_MASK_PII=false "
                "(fail-closed security policy)."
            )

    @property
    def max_upload_bytes(self) -> int:
        """Maximum allowed upload payload size in bytes."""
        return self.max_upload_mb * 1024 * 1024


class CloudSafetyConfigError(RuntimeError):
    """Raised when cloud LLM configuration violates mandatory fail-closed PII policy."""


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
