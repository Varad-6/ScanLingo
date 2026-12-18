"""Local Ollama LLM provider (`/api/chat`) supporting structured JSON schemas & retries."""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from app.services.llm.base import LLMCompletion
from app.services.llm.runtime import LLMUsage

logger = logging.getLogger(__name__)


class OllamaModelNotPulledError(RuntimeError):
    """Raised when Ollama reports the requested model is not pulled locally."""


class OllamaProvider:
    """Calls local Ollama `/api/chat` with fixed seed, temperature=0, and structured schemas."""

    provider_name = "ollama"

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        keep_alive: str = "10m",
        timeout_seconds: float = 240.0,
        num_ctx: int = 8192,
        seed: int = 42,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._keep_alive = keep_alive
        self._timeout = timeout_seconds
        self._num_ctx = num_ctx
        self._seed = seed

    async def is_reachable(self) -> bool:
        """Probe Ollama server availability with a short timeout."""
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                resp = await client.get(f"{self._base_url}/api/tags")
                return resp.status_code == 200
        except httpx.HTTPError:
            return False

    async def has_model(self, model_name: str | None = None) -> bool:
        """Check if configured Ollama model is already pulled locally."""
        target = (model_name or self._model).split(":")[0]
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                resp = await client.get(f"{self._base_url}/api/tags")
                if resp.status_code != 200:
                    return False
                models = resp.json().get("models", [])
                names = [str(m.get("name", "")) for m in models]
                return any(
                    n == (model_name or self._model) or n.startswith(f"{target}:") for n in names
                )
        except httpx.HTTPError:
            return False

    async def generate(
        self,
        messages: list[dict[str, Any]],
        schema: dict[str, Any] | None = None,
        images: list[bytes | str] | None = None,
        **opts: Any,
    ) -> LLMCompletion:
        """Execute `/api/chat` with optional JSON schema, retries, and clear pull hints."""
        _ = images  # Local Ollama text path; image OCR uses dedicated OCR/VLM pipeline
        t0 = time.perf_counter()
        num_predict = int(opts.get("num_predict", 2048))
        json_mode = bool(opts.get("json_mode", False))
        payload: dict[str, Any] = {
            "model": self._model,
            "stream": False,
            "keep_alive": self._keep_alive,
            "options": {
                "temperature": float(opts.get("temperature", 0.0)),
                "top_p": float(opts.get("top_p", 0.9)),
                "seed": int(opts.get("seed", self._seed)),
                "num_ctx": int(opts.get("num_ctx", self._num_ctx)),
                "num_predict": num_predict,
                "repeat_penalty": float(opts.get("repeat_penalty", 1.05)),
            },
            "messages": messages,
        }
        if schema is not None:
            payload["format"] = schema
        elif json_mode:
            payload["format"] = "json"

        last_exc: Exception | None = None
        for attempt in range(2):
            try:
                async with httpx.AsyncClient(timeout=self._timeout) as client:
                    resp = await client.post(f"{self._base_url}/api/chat", json=payload)
                    if resp.status_code == 404 or (
                        resp.status_code >= 400 and "not found" in resp.text.lower()
                    ):
                        raise OllamaModelNotPulledError(
                            f"Ollama model '{self._model}' is not pulled locally. "
                            f"Run: `ollama pull {self._model}`"
                        )
                    resp.raise_for_status()
                    data = resp.json()
                content = str(data.get("message", {}).get("content", "")).strip()
                pt = int(data.get("prompt_eval_count", 0))
                ct = int(data.get("eval_count", 0))
                return LLMCompletion(
                    content=content,
                    model_used=f"ollama:{self._model}",
                    provider_used=self.provider_name,
                    usage=LLMUsage(
                        prompt_tokens=pt,
                        completion_tokens=ct,
                        total_tokens=pt + ct,
                        cost_usd=0.0,
                        latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                    ),
                )
            except OllamaModelNotPulledError:
                raise
            except httpx.TimeoutException as exc:
                last_exc = exc
                logger.warning("Ollama timeout attempt %d on %s", attempt + 1, self._model)
            except httpx.HTTPError as exc:
                last_exc = exc
                break

        if isinstance(last_exc, httpx.TimeoutException):
            raise RuntimeError(
                f"Local Ollama LLM ({self._model}) timed out after {int(self._timeout)}s. "
                "Enable FAST_MODE=true or use a smaller quantized model."
            ) from last_exc
        raise RuntimeError(f"Local Ollama LLM request failed: {last_exc}") from last_exc

    async def complete(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        json_mode: bool = False,
    ) -> LLMCompletion:
        """Backward-compatible wrapper forwarding into `generate(...)`."""
        return await self.generate(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            json_mode=json_mode,
        )
