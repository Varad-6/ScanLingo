"""Cloud API-key LLM provider (OpenAI-compatible and Gemini REST)."""

from __future__ import annotations

from typing import Any

import httpx

from app.services.llm.base import LLMCompletion


class APICompatibleProvider:
    """Calls OpenAI-compatible or Gemini REST endpoints using an explicit API key."""

    provider_name = "api"

    def __init__(
        self,
        *,
        provider_type: str,
        base_url: str,
        api_key: str,
        model: str,
        timeout_seconds: float = 60.0,
    ) -> None:
        self._provider_type = provider_type
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._model = model
        self._timeout = timeout_seconds

    async def complete(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        json_mode: bool = False,
    ) -> LLMCompletion:
        """Execute deterministic completion against external API provider."""
        if self._provider_type == "gemini":
            return await self._complete_gemini(
                system_prompt=system_prompt, user_prompt=user_prompt, json_mode=json_mode
            )
        return await self._complete_openai(
            system_prompt=system_prompt, user_prompt=user_prompt, json_mode=json_mode
        )

    async def _complete_openai(
        self, *, system_prompt: str, user_prompt: str, json_mode: bool
    ) -> LLMCompletion:
        payload: dict[str, Any] = {
            "model": self._model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        headers = {"Authorization": f"Bearer {self._api_key}"}
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(
                f"{self._base_url}/chat/completions", json=payload, headers=headers
            )
            resp.raise_for_status()
            data = resp.json()

        choices = data.get("choices", [])
        content = ""
        if choices:
            content = str(choices[0].get("message", {}).get("content", "")).strip()
        return LLMCompletion(
            content=content, model_used=f"api:{self._model}", provider_used=self.provider_name
        )

    async def _complete_gemini(
        self, *, system_prompt: str, user_prompt: str, json_mode: bool
    ) -> LLMCompletion:
        gen_config: dict[str, Any] = {"temperature": 0}
        if json_mode:
            gen_config["responseMimeType"] = "application/json"

        payload: dict[str, Any] = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": gen_config,
        }
        url = f"{self._base_url}/models/{self._model}:generateContent"
        headers = {"x-goog-api-key": self._api_key}
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()

        candidates = data.get("candidates", [])
        parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
        content = "".join(str(p.get("text", "")) for p in parts).strip()
        return LLMCompletion(
            content=content, model_used=f"gemini:{self._model}", provider_used=self.provider_name
        )
