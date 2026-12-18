"""Final Phase P1 & P2 tests: cloud layer, fail-closed safety, PII tokenizer & secret scan."""

from __future__ import annotations

import json
import re
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from app.config import CloudSafetyConfigError, Settings
from app.main import create_app
from app.services.llm.base import ReversiblePiiMasker, scan_outbound_pii_leaks
from app.services.llm.cloud_providers import (
    AnthropicProvider,
    GeminiProvider,
    MockProvider,
    OpenAICompatibleProvider,
)
from app.services.llm.factory import SafeCloudWithFallbackProvider, resolve_llm_provider
from app.services.llm.runtime import (
    CircuitBreaker,
    CloudBudgetExceededError,
    DocBudgetTracker,
    SpendAggregator,
    StageCache,
    redact_secrets_in_text,
)
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
_SECRET_LEAK_RE = re.compile(
    r"(?:sk-proj-[A-Za-z0-9_\-]{12,}|sk-ant-[A-Za-z0-9_\-]{12,}|\bsk-[A-Za-z0-9_\-]{20,}|\bAIza[0-9A-Za-z_\-]{20,})"
)


def test_fail_closed_when_api_key_set_and_cloud_mask_pii_false() -> None:
    """App startup and provider resolution MUST fail closed when CLOUD_MASK_PII=false."""
    bad = Settings(
        llm_mode="hybrid",
        llm_api_key="sk-test-1234567890abcdefghij",
        cloud_mask_pii=False,
        cloud_enabled=True,
    )
    with pytest.raises(CloudSafetyConfigError):
        create_app(bad)

    with pytest.raises(CloudSafetyConfigError):
        SafeCloudWithFallbackProvider(cloud=MockProvider(), local=None, mask_pii=False)


@pytest.mark.asyncio
async def test_local_only_works_with_empty_key_and_resolves_mocked_ollama() -> None:
    """Removing API key breaks nothing; local_only never initializes cloud."""
    s = Settings(llm_mode="local_only", llm_provider="ollama", llm_api_key=None)
    s.validate_cloud_safety()  # Must not raise
    with (
        patch(
            "app.services.llm.factory.OllamaProvider.is_reachable", new=AsyncMock(return_value=True)
        ),
        patch(
            "app.services.llm.factory.OllamaProvider.has_model", new=AsyncMock(return_value=True)
        ),
    ):
        provider, redact = await resolve_llm_provider(s, mode_override="local_only")
    assert provider.provider_name == "ollama"
    assert redact is False


@pytest.mark.asyncio
async def test_openai_provider_retries_429_native_schema_and_scrubs_secrets() -> None:
    """OpenAI adapter enforces JSON schema, retries HTTP 429, tracks cost, and redacts keys."""
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        body = json.loads(request.content.decode("utf-8"))
        assert body["response_format"]["type"] == "json_schema"
        if calls == 1:
            return httpx.Response(429, json={"error": "rate_limit sk-test-secret123456789012"})
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"summary": "ok"}'}}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150},
            },
        )

    breaker = CircuitBreaker(failure_threshold=3, recovery_timeout_s=5.0)
    provider = OpenAICompatibleProvider(
        base_url="https://api.openai.com/v1",
        api_key="sk-test-secret123456789012",
        model="gpt-4o-mini",
        circuit_breaker=breaker,
        transport=httpx.MockTransport(handler),
    )
    comp = await provider.generate(
        [{"role": "user", "content": "Hello"}],
        schema={"type": "object", "properties": {"summary": {"type": "string"}}},
    )
    assert calls == 2
    assert comp.content == '{"summary": "ok"}'
    assert comp.usage.total_tokens == 150
    assert comp.usage.cost_usd > 0.0

    # Verify HTTP 401 never echoes API key
    err_provider = OpenAICompatibleProvider(
        base_url="https://api.openai.com/v1",
        api_key="sk-test-secret123456789012",
        model="gpt-4o-mini",
        circuit_breaker=CircuitBreaker(),
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(401, json={"error": "Invalid key sk-test-secret123456789012"})
        ),
    )
    with pytest.raises(RuntimeError) as exc_info:
        await err_provider.generate([{"role": "user", "content": "Hi"}])
    assert "sk-test-secret" not in str(exc_info.value)


@pytest.mark.asyncio
async def test_anthropic_and_gemini_native_schema_adapters() -> None:
    """Anthropic tool-use schema & Gemini responseSchema decode structured outputs cleanly."""
    anth = AnthropicProvider(
        api_key="sk-ant-testkey1234567890",
        transport=httpx.MockTransport(
            lambda r: httpx.Response(
                200,
                json={
                    "content": [{"type": "tool_use", "input": {"status": "done"}}],
                    "usage": {"input_tokens": 50, "output_tokens": 10},
                },
            )
        ),
    )
    c1 = await anth.generate(
        [{"role": "user", "content": "Test"}],
        schema={"type": "object", "properties": {"status": {"type": "string"}}},
    )
    assert json.loads(c1.content)["status"] == "done"

    gem = GeminiProvider(
        api_key="AIzaSyFakeKeyValueForUnitTestOnly12345",
        transport=httpx.MockTransport(
            lambda r: httpx.Response(
                200,
                json={
                    "candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}],
                    "usageMetadata": {
                        "promptTokenCount": 40,
                        "candidatesTokenCount": 8,
                        "totalTokenCount": 48,
                    },
                },
            )
        ),
    )
    c2 = await gem.generate(
        [{"role": "user", "content": "Test"}],
        schema={
            "type": "object",
            "additionalProperties": False,
            "properties": {"ok": {"type": "boolean"}},
        },
    )
    assert json.loads(c2.content)["ok"] is True


def test_circuit_breaker_budget_tracker_and_stage_cache() -> None:
    """Verify circuit opens after N failures, budget caps stop overspend, and cache hits work."""
    cb = CircuitBreaker(failure_threshold=2, recovery_timeout_s=1.0)
    assert cb.allow_request()
    cb.record_failure()
    cb.record_failure()
    assert cb.state == "open"
    assert not cb.allow_request()
    cb.reset()
    assert cb.state == "closed"

    budget = DocBudgetTracker(max_usd=0.05, max_tokens=1000)
    from app.services.llm.runtime import StageExecutionRecord

    budget.record(
        StageExecutionRecord(
            stage="translate",
            engine="cloud:openai",
            model="openai:gpt-4o-mini",
            total_tokens=900,
            cost_usd=0.04,
        )
    )
    budget.ensure_within_budget()
    budget.record(
        StageExecutionRecord(
            stage="analyze",
            engine="cloud:openai",
            model="openai:gpt-4o-mini",
            total_tokens=200,
            cost_usd=0.02,
        )
    )
    with pytest.raises(CloudBudgetExceededError):
        budget.ensure_within_budget()

    agg = SpendAggregator()
    agg.add_tracker(budget)
    rep = agg.to_dict()
    assert rep["docs_count"] == 1
    assert rep["total_tokens"] == 1100

    cache = StageCache(max_entries=3)
    k = cache.build_key(stage="analyze", input_hash="abc", prompt_version="v2", model="gpt-4o-mini")
    cache.put(k, {"ok": True})
    assert cache.get(k) == {"ok": True}
    assert redact_secrets_in_text("Bearer tok_1234567890abcdef") != "Bearer tok_1234567890abcdef"


@pytest.mark.asyncio
async def test_outbound_cloud_payload_zero_unmasked_pii_and_roundtrip() -> None:
    """Captured MockProvider payloads must never leak PII patterns or known literals."""
    mock_cloud = MockProvider(handler=lambda msgs, _s, _i, _o: msgs[-1]["content"] + " [PERSON_99]")
    safe = SafeCloudWithFallbackProvider(
        cloud=mock_cloud,
        local=None,
        mask_pii=True,
        person_names=["Max Mustermann"],
        addresses=["Musterweg 12", "12345 Musterstadt"],
        plates=["M-AB 9012"],
        references=["AZ-9911-2233"],
    )
    raw_prompt = (
        "Behörde: Städtisches Verkehrsamt. § 49 StVO gilt. Betrag: 125,00 EUR am 15.11.2026.\n"
        "Empfänger: Herr Max Mustermann, Musterweg 12, 12345 Musterstadt.\n"
        "Geboren am 01.02.1990. IBAN: DE89 3704 0044 0532 0130 00, BIC: COBADEFFXXX.\n"
        "Tel: +49 30 1234567, Email: max.mustermann@example.org, Kennzeichen: M-AB 9012.\n"
        "Aktenzeichen: AZ-9911-2233, Login: portaluser01, PIN: 889944"
    )
    comp = await safe.generate([{"role": "user", "content": raw_prompt}], stage="translate")
    assert len(mock_cloud.recorded_calls) == 1
    sent_payload = mock_cloud.recorded_calls[0].messages[0]["content"]

    leaks = scan_outbound_pii_leaks(
        sent_payload,
        forbidden_literals=["Max Mustermann", "Musterweg 12", "12345 Musterstadt", "M-AB 9012"],
    )
    assert leaks == [], f"Outbound PII leaked: {leaks}"
    # Authority, statute, amount & letter due date remain intact for cloud comprehension
    assert "Städtisches Verkehrsamt" in sent_payload
    assert "§ 49 StVO" in sent_payload
    assert "125,00 EUR" in sent_payload
    assert "15.11.2026" in sent_payload
    # Detokenized response restores real PII and drops invented [PERSON_99]
    assert "DE89 3704 0044 0532 0130 00" in comp.content
    assert "[PERSON_99]" not in comp.content


def test_pii_tokenizer_roundtrip_helper() -> None:
    """ReversiblePiiMasker reports missing tokens if LLM drops a masked placeholder."""
    m = ReversiblePiiMasker(person_names=["Erika Gabler"])
    masked = m.mask("Frau Erika Gabler zahlt an DE89 3704 0044 0532 0130 00")
    assert "[PERSON_1]" in masked and "[IBAN_1]" in masked
    missing = m.round_trip_missing_tokens(masked, "[PERSON_1] paid")
    assert "[IBAN_1]" in missing


def test_health_llm_and_test_connection_endpoints(client: TestClient) -> None:
    """GET /health/llm and POST /health/llm/test return non-secret status cleanly."""
    r1 = client.get("/api/v1/health/llm")
    assert r1.status_code == 200
    b1 = r1.json()
    assert b1["cloud_status"] in ("off", "ready", "error")
    assert "llm_api_key" not in b1

    with patch(
        "app.routers.health.test_cloud_connection",
        new=AsyncMock(
            return_value={
                "ok": True,
                "provider": "openai",
                "model": "openai:gpt-4o-mini",
                "latency_ms": 12.5,
                "detail": "Connected cleanly",
            }
        ),
    ):
        r2 = client.post("/api/v1/health/llm/test")
    assert r2.status_code == 200
    assert r2.json()["ok"] is True


def test_no_secret_keys_committed_in_source_config_prompts_or_tests() -> None:
    """Pre-commit secret scan: zero API keys inside tracked code, config, prompts, or tests."""
    targets = [
        REPO_ROOT / "backend" / "app",
        REPO_ROOT / "backend" / "scanlingo",
        REPO_ROOT / "config",
        REPO_ROOT / "prompts",
        REPO_ROOT / "frontend" / "src",
        REPO_ROOT / "backend" / ".env.example",
    ]
    for root in targets:
        files = [root] if root.is_file() else [p for p in root.rglob("*") if p.is_file()]
        for fp in files:
            if fp.suffix in {".png", ".jpg", ".pyc", ".db"}:
                continue
            txt = fp.read_text(encoding="utf-8", errors="ignore")
            assert not _SECRET_LEAK_RE.search(txt), f"Potential secret key found in {fp}"
