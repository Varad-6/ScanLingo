"""Cloud LLM providers (OpenAI-compatible, Anthropic, Gemini) + MockProvider."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import random
import time
from dataclasses import dataclass
from typing import Any

import httpx

from app.services.llm.base import LLMCompletion
from app.services.llm.runtime import (
    CircuitBreaker,
    CircuitOpenError,
    LLMUsage,
    estimate_cost_usd,
    get_global_circuit_breaker,
    redact_secrets_in_text,
)

logger = logging.getLogger(__name__)


def _encode_image_part(item: bytes | str) -> str:
    """Convert raw image bytes or base64 string into an EXIF-free JPEG data URL."""
    if isinstance(item, str):
        if item.startswith("data:image/"):
            return item
        return f"data:image/jpeg;base64,{item}"
    b64 = base64.b64encode(item).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


def _encode_image_b64(item: bytes | str) -> tuple[str, str]:
    """Return `(media_type, base64_payload)` cleanly."""
    if isinstance(item, str):
        if item.startswith("data:") and ";base64," in item:
            hdr, data = item.split(";base64,", 1)
            return hdr.replace("data:", "") or "image/jpeg", data
        return "image/jpeg", item
    return "image/jpeg", base64.b64encode(item).decode("ascii")


def _strip_gemini_unsupported_schema(node: Any) -> Any:
    """Strip schema keys Gemini `responseSchema` rejects (`additionalProperties`, `$schema`)."""
    if isinstance(node, list):
        return [_strip_gemini_unsupported_schema(x) for x in node]
    if isinstance(node, dict):
        cleaned: dict[str, Any] = {}
        for k, v in node.items():
            if k in ("additionalProperties", "$schema", "title", "$defs"):
                continue
            cleaned[k] = _strip_gemini_unsupported_schema(v)
        return cleaned
    return node


async def _execute_with_retry_and_breaker(
    call_fn: Any,
    *,
    breaker: CircuitBreaker,
    max_attempts: int = 3,
    base_delay_s: float = 0.6,
) -> dict[str, Any]:
    """Run an HTTP cloud call with exponential backoff + jitter on 429/5xx and circuit breaking."""
    if not breaker.allow_request():
        raise CircuitOpenError(
            "Cloud provider circuit breaker is open; falling back to local mode."
        )

    last_exc: Exception | None = None
    for attempt in range(max_attempts):
        try:
            data = await call_fn()
            breaker.record_success()
            return dict(data)
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            safe_msg = redact_secrets_in_text(
                f"HTTP {status} from cloud LLM endpoint: {exc.response.text[:240]}"
            )
            last_exc = RuntimeError(safe_msg)
            if status in (429, 500, 502, 503, 504) and attempt < max_attempts - 1:
                delay = base_delay_s * (2**attempt) * random.uniform(0.8, 1.2)
                logger.warning(
                    "Transient cloud %d (attempt %d); retrying in %.2fs", status, attempt + 1, delay
                )
                await asyncio.sleep(delay)
                continue
            if status >= 500 or status == 429:
                breaker.record_failure()
            raise RuntimeError(safe_msg) from exc
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            safe_msg = redact_secrets_in_text(f"Cloud HTTP transport/timeout error: {exc}")
            last_exc = RuntimeError(safe_msg)
            if attempt < max_attempts - 1:
                delay = base_delay_s * (2**attempt) * random.uniform(0.8, 1.2)
                logger.warning(
                    "Cloud transport error (attempt %d); retrying in %.2fs", attempt + 1, delay
                )
                await asyncio.sleep(delay)
                continue
            breaker.record_failure()
            raise RuntimeError(safe_msg) from exc
        except Exception as exc:
            safe_msg = redact_secrets_in_text(f"Cloud call error: {exc}")
            breaker.record_failure()
            raise RuntimeError(safe_msg) from exc

    breaker.record_failure()
    raise RuntimeError(redact_secrets_in_text(str(last_exc or "Cloud call failed.")))


class OpenAICompatibleProvider:
    """OpenAI & OpenAI-compatible `/chat/completions` provider with schema & vision support."""

    provider_name = "openai"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        vision_model: str | None = None,
        timeout_seconds: float = 45.0,
        zero_retention: bool = True,
        circuit_breaker: CircuitBreaker | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._model = model
        self._vision_model = vision_model or model
        self._timeout = timeout_seconds
        self._zero_retention = zero_retention
        self._breaker = circuit_breaker or get_global_circuit_breaker()
        self._transport = transport

    async def generate(
        self,
        messages: list[dict[str, Any]],
        schema: dict[str, Any] | None = None,
        images: list[bytes | str] | None = None,
        **opts: Any,
    ) -> LLMCompletion:
        t0 = time.perf_counter()
        active_model = self._vision_model if images else self._model

        formatted_msgs: list[dict[str, Any]] = [dict(m) for m in messages]
        if images:
            img_parts: list[dict[str, Any]] = [
                {
                    "type": "image_url",
                    "image_url": {"url": _encode_image_part(im), "detail": "high"},
                }
                for im in images
            ]
            # Attach images to last user message
            for i in range(len(formatted_msgs) - 1, -1, -1):
                if formatted_msgs[i].get("role") == "user":
                    text_part = {"type": "text", "text": str(formatted_msgs[i].get("content", ""))}
                    formatted_msgs[i]["content"] = [text_part, *img_parts]
                    break
            else:
                formatted_msgs.append({"role": "user", "content": img_parts})

        payload: dict[str, Any] = {
            "model": active_model,
            "temperature": float(opts.get("temperature", 0.0)),
            "messages": formatted_msgs,
            "max_tokens": int(opts.get("num_predict", 2048)),
        }
        if "seed" in opts and opts["seed"] is not None:
            payload["seed"] = int(opts["seed"])
        else:
            payload["seed"] = 42

        if self._zero_retention and "api.openai.com" in self._base_url.lower():
            payload["store"] = False

        if schema is not None:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "scanlingo_structured_output",
                    "strict": False,
                    "schema": schema,
                },
            }
        elif opts.get("json_mode"):
            payload["response_format"] = {"type": "json_object"}

        headers = {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}

        async def _post() -> dict[str, Any]:
            client_kwargs: dict[str, Any] = {"timeout": self._timeout}
            if self._transport is not None:
                client_kwargs["transport"] = self._transport
            async with httpx.AsyncClient(**client_kwargs) as client:
                resp = await client.post(
                    f"{self._base_url}/chat/completions", json=payload, headers=headers
                )
                if resp.status_code == 400 and "json_schema" in payload.get(
                    "response_format", {}
                ).get("type", ""):
                    # Fallback cleanly if custom OpenAI-compatible server lacks json_schema
                    payload["response_format"] = {"type": "json_object"}
                    resp = await client.post(
                        f"{self._base_url}/chat/completions", json=payload, headers=headers
                    )
                resp.raise_for_status()
                return dict(resp.json())

        data = await _execute_with_retry_and_breaker(_post, breaker=self._breaker)
        choices = data.get("choices", [])
        content = str(choices[0].get("message", {}).get("content", "")).strip() if choices else ""
        usage_raw = data.get("usage") or {}
        pt = int(usage_raw.get("prompt_tokens", 0))
        ct = int(usage_raw.get("completion_tokens", 0))
        tt = int(usage_raw.get("total_tokens", pt + ct))
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return LLMCompletion(
            content=content,
            model_used=f"openai:{active_model}",
            provider_used="openai",
            usage=LLMUsage(
                prompt_tokens=pt,
                completion_tokens=ct,
                total_tokens=tt,
                cost_usd=estimate_cost_usd(active_model, pt, ct),
                latency_ms=latency_ms,
                cached=False,
            ),
        )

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


class AnthropicProvider:
    """Anthropic Messages API provider with native tool-schema structured output & retries."""

    provider_name = "anthropic"

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "claude-3-5-sonnet-latest",
        base_url: str = "https://api.anthropic.com/v1",
        timeout_seconds: float = 45.0,
        circuit_breaker: CircuitBreaker | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._model = model
        self._timeout = timeout_seconds
        self._breaker = circuit_breaker or get_global_circuit_breaker()
        self._transport = transport

    async def generate(
        self,
        messages: list[dict[str, Any]],
        schema: dict[str, Any] | None = None,
        images: list[bytes | str] | None = None,
        **opts: Any,
    ) -> LLMCompletion:
        t0 = time.perf_counter()
        system_txt = "\n".join(
            str(m.get("content", "")) for m in messages if m.get("role") == "system"
        )
        user_msgs: list[dict[str, Any]] = [dict(m) for m in messages if m.get("role") != "system"]
        if images and user_msgs:
            img_blocks: list[dict[str, Any]] = []
            for im in images:
                mtype, b64 = _encode_image_b64(im)
                img_blocks.append(
                    {
                        "type": "image",
                        "source": {"type": "base64", "media_type": mtype, "data": b64},
                    }
                )
            user_msgs[-1]["content"] = [
                {"type": "text", "text": str(user_msgs[-1].get("content", ""))},
                *img_blocks,
            ]

        payload: dict[str, Any] = {
            "model": self._model,
            "max_tokens": int(opts.get("num_predict", 2048)),
            "temperature": float(opts.get("temperature", 0.0)),
            "messages": user_msgs,
        }
        if system_txt:
            payload["system"] = system_txt
        if schema is not None:
            payload["tools"] = [
                {
                    "name": "emit_structured_output",
                    "description": "Emit strictly structured JSON matching the requested schema.",
                    "input_schema": schema,
                }
            ]
            payload["tool_choice"] = {"type": "tool", "name": "emit_structured_output"}

        headers = {
            "x-api-key": self._api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }

        async def _post() -> dict[str, Any]:
            client_kwargs: dict[str, Any] = {"timeout": self._timeout}
            if self._transport is not None:
                client_kwargs["transport"] = self._transport
            async with httpx.AsyncClient(**client_kwargs) as client:
                resp = await client.post(
                    f"{self._base_url}/messages", json=payload, headers=headers
                )
                resp.raise_for_status()
                return dict(resp.json())

        data = await _execute_with_retry_and_breaker(_post, breaker=self._breaker)
        blocks = data.get("content", [])
        text = ""
        for b in blocks:
            if b.get("type") == "tool_use" and isinstance(b.get("input"), dict):
                text = json.dumps(b["input"], ensure_ascii=False)
                break
        if not text:
            text = "".join(
                str(b.get("text", "")) for b in blocks if b.get("type") == "text"
            ).strip()

        usage_raw = data.get("usage") or {}
        pt = int(usage_raw.get("input_tokens", 0))
        ct = int(usage_raw.get("output_tokens", 0))
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return LLMCompletion(
            content=text,
            model_used=f"anthropic:{self._model}",
            provider_used="anthropic",
            usage=LLMUsage(
                prompt_tokens=pt,
                completion_tokens=ct,
                total_tokens=pt + ct,
                cost_usd=estimate_cost_usd(self._model, pt, ct),
                latency_ms=latency_ms,
            ),
        )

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


class GeminiProvider:
    """Google Gemini `generateContent` provider with responseSchema & retry protection."""

    provider_name = "gemini"

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gemini-2.5-flash",
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        timeout_seconds: float = 45.0,
        circuit_breaker: CircuitBreaker | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._model = model
        self._timeout = timeout_seconds
        self._breaker = circuit_breaker or get_global_circuit_breaker()
        self._transport = transport

    async def generate(
        self,
        messages: list[dict[str, Any]],
        schema: dict[str, Any] | None = None,
        images: list[bytes | str] | None = None,
        **opts: Any,
    ) -> LLMCompletion:
        t0 = time.perf_counter()
        system_txt = "\n".join(
            str(m.get("content", "")) for m in messages if m.get("role") == "system"
        )
        user_txt = "\n\n".join(
            str(m.get("content", "")) for m in messages if m.get("role") != "system"
        )
        gen_cfg: dict[str, Any] = {"temperature": float(opts.get("temperature", 0.0))}
        if schema is not None:
            gen_cfg["responseMimeType"] = "application/json"
            gen_cfg["responseSchema"] = _strip_gemini_unsupported_schema(schema)
        elif opts.get("json_mode"):
            gen_cfg["responseMimeType"] = "application/json"

        parts: list[dict[str, Any]] = [{"text": user_txt}]
        for im in images or []:
            mtype, b64 = _encode_image_b64(im)
            parts.append({"inlineData": {"mimeType": mtype, "data": b64}})

        payload: dict[str, Any] = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": gen_cfg,
        }
        if system_txt:
            payload["system_instruction"] = {"parts": [{"text": system_txt}]}
        url = f"{self._base_url}/models/{self._model}:generateContent"
        headers = {"x-goog-api-key": self._api_key}

        async def _post() -> dict[str, Any]:
            client_kwargs: dict[str, Any] = {"timeout": self._timeout}
            if self._transport is not None:
                client_kwargs["transport"] = self._transport
            async with httpx.AsyncClient(**client_kwargs) as client:
                resp = await client.post(url, json=payload, headers=headers)
                resp.raise_for_status()
                return dict(resp.json())

        data = await _execute_with_retry_and_breaker(_post, breaker=self._breaker)
        cands = data.get("candidates", [])
        out_parts = cands[0].get("content", {}).get("parts", []) if cands else []
        text = "".join(str(p.get("text", "")) for p in out_parts).strip()

        usage_raw = data.get("usageMetadata") or {}
        pt = int(usage_raw.get("promptTokenCount", 0))
        ct = int(usage_raw.get("candidatesTokenCount", 0))
        tt = int(usage_raw.get("totalTokenCount", pt + ct))
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return LLMCompletion(
            content=text,
            model_used=f"gemini:{self._model}",
            provider_used="gemini",
            usage=LLMUsage(
                prompt_tokens=pt,
                completion_tokens=ct,
                total_tokens=tt,
                cost_usd=estimate_cost_usd(self._model, pt, ct),
                latency_ms=latency_ms,
            ),
        )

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


@dataclass
class RecordedMockCall:
    """Captured outbound call inspected in CI PII/prompt-injection/budget tests."""

    messages: list[dict[str, Any]]
    schema: dict[str, Any] | None
    images: list[bytes | str] | None
    opts: dict[str, Any]


class MockProvider:
    """Deterministic zero-network provider capturing every payload for automated tests."""

    provider_name = "mock"

    def __init__(
        self,
        *,
        responses: list[str] | None = None,
        handler: Any = None,
        model: str = "mock:test-model",
        fail_times: int = 0,
    ) -> None:
        self._responses = list(responses or ['{"status": "ok"}'])
        self._handler = handler
        self._model = model
        self._fail_times = fail_times
        self.recorded_calls: list[RecordedMockCall] = []

    async def generate(
        self,
        messages: list[dict[str, Any]],
        schema: dict[str, Any] | None = None,
        images: list[bytes | str] | None = None,
        **opts: Any,
    ) -> LLMCompletion:
        self.recorded_calls.append(
            RecordedMockCall(messages=messages, schema=schema, images=images, opts=dict(opts))
        )
        if self._fail_times > 0:
            self._fail_times -= 1
            raise RuntimeError("Simulated MockProvider failure")

        if self._handler is not None:
            out = str(self._handler(messages, schema, images, opts))
        elif len(self._responses) > 1:
            out = self._responses.pop(0)
        else:
            out = self._responses[0]

        pt = sum(len(str(m.get("content", ""))) // 4 for m in messages)
        ct = max(1, len(out) // 4)
        return LLMCompletion(
            content=out,
            model_used=self._model,
            provider_used=self.provider_name,
            usage=LLMUsage(
                prompt_tokens=pt,
                completion_tokens=ct,
                total_tokens=pt + ct,
                cost_usd=0.0,
                latency_ms=1.0,
            ),
        )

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
