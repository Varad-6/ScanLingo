"""Routing factory choosing Local Ollama (default) or Cloud API with fail-closed PII masking."""

from __future__ import annotations

import hashlib
import logging
import time
from typing import Any

from app.config import CloudSafetyConfigError, Settings
from app.services.llm.base import (
    LLMCompletion,
    LLMProvider,
    ReversiblePiiMasker,
    scan_outbound_pii_leaks,
)
from app.services.llm.cloud_providers import (
    AnthropicProvider,
    GeminiProvider,
    OpenAICompatibleProvider,
)
from app.services.llm.ollama_provider import OllamaProvider
from app.services.llm.runtime import (
    DocBudgetTracker,
    LLMUsage,
    StageExecutionRecord,
    get_global_stage_cache,
    redact_secrets_in_text,
)

logger = logging.getLogger(__name__)


class LLMUnavailableError(RuntimeError):
    """Raised when local Ollama is down and cloud API is disabled or missing a key."""


class SafeCloudWithFallbackProvider:
    """Wraps a cloud LLMProvider with fail-closed PII masking, cache, budget & Ollama fallback."""

    provider_name = "cloud_with_local_fallback"

    def __init__(
        self,
        *,
        cloud: LLMProvider,
        local: OllamaProvider | None,
        mask_pii: bool,
        extra_secrets: list[str] | None = None,
        person_names: list[str] | None = None,
        addresses: list[str] | None = None,
        references: list[str] | None = None,
        plates: list[str] | None = None,
        phones: list[str] | None = None,
        logins: list[str] | None = None,
        budget_tracker: DocBudgetTracker | None = None,
        sent_audit_log: list[dict[str, Any]] | None = None,
    ) -> None:
        if not mask_pii:
            raise CloudSafetyConfigError(
                "Refusing cloud call initialization: CLOUD_MASK_PII=false (fail-closed)."
            )
        self._cloud = cloud
        self._local = local
        self._mask_pii = mask_pii
        self._extra_secrets = extra_secrets or []
        self._person_names = person_names or []
        self._addresses = addresses or []
        self._references = references or []
        self._plates = plates or []
        self._phones = phones or []
        self._logins = logins or []
        self._budget = budget_tracker
        self._sent_audit_log = sent_audit_log if sent_audit_log is not None else []

    async def generate(
        self,
        messages: list[dict[str, Any]],
        schema: dict[str, Any] | None = None,
        images: list[bytes | str] | None = None,
        **opts: Any,
    ) -> LLMCompletion:
        if not self._mask_pii:
            raise CloudSafetyConfigError("Cloud call blocked: PII masking disabled.")

        masker = ReversiblePiiMasker(
            self._extra_secrets,
            person_names=self._person_names,
            addresses=self._addresses,
            references=self._references,
            plates=self._plates,
            phones=self._phones,
            logins=self._logins,
        )
        outbound = [
            {
                **m,
                "content": (
                    masker.mask(str(m.get("content", "")))
                    if isinstance(m.get("content"), str)
                    else m.get("content")
                ),
            }
            for m in messages
        ]

        # Defense-in-depth outbound PII check against known personal literals
        serialized = "\n".join(str(m.get("content", "")) for m in outbound)
        forbidden = [*self._person_names, *self._addresses, *self._plates, *self._logins]
        residual = scan_outbound_pii_leaks(serialized, forbidden_literals=forbidden)
        if residual:
            logger.warning("Masker re-pass triggered on residual PII hints (%s)", residual)
            outbound = [
                {
                    **m,
                    "content": (
                        masker.mask(str(m.get("content", "")))
                        if isinstance(m.get("content"), str)
                        else m.get("content")
                    ),
                }
                for m in outbound
            ]

        stage_name = str(opts.pop("stage", "cloud_generate"))
        prompt_ver = str(opts.pop("prompt_version", "v1"))
        escalated = bool(opts.pop("escalated", False))
        escalation_reason = opts.pop("escalation_reason", None)

        cache = get_global_stage_cache()
        in_hash = hashlib.sha256(
            f"{serialized}|{bool(images)}|{len(images or [])}".encode()
        ).hexdigest()
        model_hint = getattr(self._cloud, "_model", self._cloud.provider_name)
        cache_key = cache.build_key(
            stage=stage_name, input_hash=in_hash, prompt_version=prompt_ver, model=model_hint
        )
        cached_comp = cache.get(cache_key) if not images else None
        if isinstance(cached_comp, LLMCompletion):
            restored = masker.unmask(cached_comp.content, drop_unknown=True)
            if self._budget is not None:
                self._budget.record(
                    StageExecutionRecord(
                        stage=stage_name,
                        engine=f"cloud_cache:{cached_comp.provider_used}",
                        model=cached_comp.model_used,
                        cached=True,
                        escalated=escalated,
                        escalation_reason=str(escalation_reason) if escalation_reason else None,
                    )
                )
            return LLMCompletion(
                content=restored,
                model_used=cached_comp.model_used,
                provider_used=cached_comp.provider_used,
                usage=LLMUsage(cached=True),
            )

        # Record exact masked outbound payload for UI "What was sent" viewer
        self._sent_audit_log.append(
            {
                "stage": stage_name,
                "provider": self._cloud.provider_name,
                "model": str(model_hint),
                "token_categories": masker.token_map,
                "messages": [
                    {"role": m.get("role", "user"), "content": str(m.get("content", ""))}
                    for m in outbound
                ],
                "image_crops_count": len(images or []),
                "schema_enforced": schema is not None,
            }
        )

        try:
            if self._budget is not None:
                self._budget.ensure_within_budget()
            comp = await self._cloud.generate(outbound, schema=schema, images=images, **opts)
            if not images:
                cache.put(cache_key, comp)
            restored = masker.unmask(comp.content, drop_unknown=True)
            if self._budget is not None:
                self._budget.record(
                    StageExecutionRecord(
                        stage=stage_name,
                        engine=f"cloud:{comp.provider_used}",
                        model=comp.model_used,
                        prompt_tokens=comp.usage.prompt_tokens,
                        completion_tokens=comp.usage.completion_tokens,
                        total_tokens=comp.usage.total_tokens,
                        cost_usd=comp.usage.cost_usd,
                        latency_ms=comp.usage.latency_ms,
                        escalated=escalated,
                        escalation_reason=str(escalation_reason) if escalation_reason else None,
                    )
                )
            return LLMCompletion(
                content=restored,
                model_used=comp.model_used,
                provider_used=comp.provider_used,
                usage=comp.usage,
            )
        except Exception as exc:
            safe_err = redact_secrets_in_text(str(exc))
            logger.warning("Cloud API call skipped/failed (%s); falling back to local.", safe_err)
            if self._local is None:
                raise RuntimeError(safe_err) from exc
            if self._budget is not None:
                self._budget.record(
                    StageExecutionRecord(
                        stage=stage_name,
                        engine="local_fallback:ollama",
                        model=self._local._model,
                        escalated=False,
                        escalation_reason=f"cloud_fallback: {safe_err[:120]}",
                    )
                )
            return await self._local.generate(messages, schema=schema, **opts)

    async def complete(
        self, *, system_prompt: str, user_prompt: str, json_mode: bool = False
    ) -> LLMCompletion:
        return await self.generate(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            json_mode=json_mode,
        )


def build_cloud_provider(settings: Settings, *, override_type: str | None = None) -> LLMProvider:
    """Instantiate configured cloud adapter after enforcing fail-closed safety & key presence."""
    settings.validate_cloud_safety()
    api_key = settings.llm_api_key.get_secret_value().strip() if settings.llm_api_key else ""
    if not api_key:
        raise LLMUnavailableError(
            "Cloud LLM mode requested but LLM_API_KEY is empty. Local Ollama requires no key."
        )
    raw_type = override_type or settings.llm_provider
    if raw_type in ("openai", "openai_compatible", "anthropic", "gemini"):
        ptype = raw_type
    else:
        ptype = settings.api_provider_type

    if ptype == "anthropic":
        return AnthropicProvider(
            api_key=api_key,
            model=settings.llm_model_text,
            timeout_seconds=settings.cloud_timeout_s,
        )
    if ptype == "gemini":
        return GeminiProvider(
            api_key=api_key,
            model=settings.llm_model_text,
            timeout_seconds=settings.cloud_timeout_s,
        )
    return OpenAICompatibleProvider(
        base_url=settings.llm_base_url,
        api_key=api_key,
        model=settings.llm_model_text,
        vision_model=settings.llm_model_vision,
        timeout_seconds=settings.cloud_timeout_s,
        zero_retention=settings.cloud_zero_retention,
    )


async def _pick_local_ollama(settings: Settings) -> OllamaProvider:
    primary = OllamaProvider(
        base_url=settings.ollama_base_url,
        model=settings.ollama_model,
        keep_alive=settings.ollama_keep_alive,
        timeout_seconds=settings.ollama_timeout_seconds,
        num_ctx=settings.ollama_num_ctx,
        seed=settings.ollama_seed,
    )
    if await primary.is_reachable():
        if await primary.has_model():
            return primary
        fallback = OllamaProvider(
            base_url=settings.ollama_base_url,
            model=settings.ollama_fallback_model,
            keep_alive=settings.ollama_keep_alive,
            timeout_seconds=settings.ollama_timeout_seconds,
            num_ctx=settings.ollama_num_ctx,
            seed=settings.ollama_seed,
        )
        if await fallback.has_model():
            logger.info(
                "Primary Ollama model %s not pulled yet; using pulled local %s.",
                settings.ollama_model,
                settings.ollama_fallback_model,
            )
            return fallback
        return primary
    raise LLMUnavailableError(
        f"Local Ollama is not reachable at {settings.ollama_base_url}. "
        f"Start Ollama and run: `ollama pull {settings.ollama_model}`"
    )


async def resolve_local_provider_optional(settings: Settings) -> OllamaProvider | None:
    """Return local Ollama provider if reachable, else None without raising."""
    try:
        return await _pick_local_ollama(settings)
    except LLMUnavailableError:
        return None


async def resolve_llm_provider(
    settings: Settings,
    mode_override: str | None = None,
    *,
    extra_pii_secrets: list[str] | None = None,
    person_names: list[str] | None = None,
    addresses: list[str] | None = None,
    references: list[str] | None = None,
    plates: list[str] | None = None,
    phones: list[str] | None = None,
    logins: list[str] | None = None,
    budget_tracker: DocBudgetTracker | None = None,
    sent_audit_log: list[dict[str, Any]] | None = None,
) -> tuple[LLMProvider, bool]:
    """Return (provider, should_redact_pii) respecting fail-closed PII policy & LLM modes."""
    raw_mode = mode_override or settings.llm_provider
    # Normalize new P1 `llm_mode` names alongside legacy per-provider overrides
    effective_ai_mode = (
        raw_mode if raw_mode in ("local_only", "hybrid", "cloud_preferred") else settings.llm_mode
    )
    settings.validate_cloud_safety(mode_override=effective_ai_mode)

    if raw_mode in ("local_only", "ollama"):
        local = await _pick_local_ollama(settings)
        return local, False

    api_key = settings.llm_api_key.get_secret_value().strip() if settings.llm_api_key else ""
    explicit_cloud = raw_mode in (
        "api",
        "openai",
        "openai_compatible",
        "anthropic",
        "gemini",
        "cloud_preferred",
    )
    allow_hybrid_cloud = settings.cloud_enabled and bool(api_key) and raw_mode in ("auto", "hybrid")

    if explicit_cloud:
        if not api_key:
            raise LLMUnavailableError(
                "Cloud LLM mode requested but LLM_API_KEY is empty. Local Ollama requires no key."
            )
        if not settings.cloud_mask_pii or not settings.pii_redact_before_external_api:
            raise CloudSafetyConfigError(
                "Refusing cloud call: CLOUD_MASK_PII=false (fail-closed policy)."
            )

    if (explicit_cloud or allow_hybrid_cloud) and api_key:
        if not settings.cloud_mask_pii or not settings.pii_redact_before_external_api:
            raise CloudSafetyConfigError(
                "Refusing cloud call: CLOUD_MASK_PII=false (fail-closed policy)."
            )
        cloud = build_cloud_provider(
            settings,
            override_type=raw_mode
            if raw_mode in ("openai", "openai_compatible", "anthropic", "gemini")
            else None,
        )
        local_fb = await resolve_local_provider_optional(settings)
        return (
            SafeCloudWithFallbackProvider(
                cloud=cloud,
                local=local_fb,
                mask_pii=settings.cloud_mask_pii and settings.pii_redact_before_external_api,
                extra_secrets=extra_pii_secrets,
                person_names=person_names,
                addresses=addresses,
                references=references,
                plates=plates,
                phones=phones,
                logins=logins,
                budget_tracker=budget_tracker,
                sent_audit_log=sent_audit_log,
            ),
            False,
        )

    local = await _pick_local_ollama(settings)
    return local, False


async def test_cloud_connection(settings: Settings) -> dict[str, Any]:
    """Send harmless probe to configured cloud LLM (never exposes keys)."""
    t0 = time.perf_counter()
    try:
        settings.validate_cloud_safety(mode_override="cloud_preferred")
        provider = build_cloud_provider(settings)
        comp = await provider.generate(
            [
                {"role": "system", "content": "Reply concisely with JSON containing status ok."},
                {"role": "user", "content": 'Ping check: return {"status":"ok"}'},
            ],
            json_mode=True,
            num_predict=64,
        )
        return {
            "ok": True,
            "provider": comp.provider_used,
            "model": comp.model_used,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "detail": f"Connected cleanly ({comp.model_used}, {comp.usage.total_tokens} tokens).",
        }
    except Exception as exc:
        return {
            "ok": False,
            "provider": settings.llm_provider,
            "model": settings.llm_model_text,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "detail": redact_secrets_in_text(str(exc)),
        }
