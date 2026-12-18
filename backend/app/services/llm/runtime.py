"""Runtime helpers for LLM providers: usage pricing, caching, retries, circuit breaker & budgets."""

from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass
from typing import Any

_SECRET_SCRUB_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"sk-proj-[A-Za-z0-9_\-]{12,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"sk-ant-[A-Za-z0-9_\-]{12,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._\-]{12,}"), r"\1[REDACTED_TOKEN]"),
    (re.compile(r"(?i)(x-(?:api|goog-api)-key['\":=\s]+)[A-Za-z0-9._\-]{8,}"), r"\1[REDACTED_KEY]"),
]

# Approximate per-1M-token USD pricing for transparent local spend estimation.
_MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1-nano": (0.10, 0.40),
    "gpt-4o": (2.50, 10.00),
    "claude-3-5-sonnet": (3.00, 15.00),
    "claude-3-5-haiku": (0.80, 4.00),
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.5-pro": (1.25, 10.00),
}


def redact_secrets_in_text(text: str) -> str:
    """Scrub any API key or Bearer credential pattern before logging or raising errors."""
    out = text
    for pat, repl in _SECRET_SCRUB_PATTERNS:
        out = pat.sub(repl, out)
    return out


def estimate_cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    """Estimate cloud API cost in USD from model pricing table (0.0 for local/ollama/mock)."""
    low = model.lower()
    if low.startswith(("ollama:", "mock:", "opus:", "deterministic")):
        return 0.0
    bare = low.split(":", 1)[-1]
    rates = _MODEL_PRICING_PER_1M.get(bare)
    if rates is None:
        for prefix, pair in _MODEL_PRICING_PER_1M.items():
            if prefix in bare:
                rates = pair
                break
    if rates is None:
        # Conservative fallback estimate for unknown cloud models
        rates = (0.50, 1.50)
    in_rate, out_rate = rates
    usd = (max(0, prompt_tokens) * in_rate + max(0, completion_tokens) * out_rate) / 1_000_000.0
    return round(usd, 6)


@dataclass(frozen=True)
class LLMUsage:
    """Token, cost, latency, and cache metrics recorded per LLM invocation."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: float = 0.0
    cached: bool = False


class CircuitOpenError(RuntimeError):
    """Raised when a cloud provider's circuit breaker is open after repeated failures."""


class CloudBudgetExceededError(RuntimeError):
    """Raised when per-document cloud USD or token budget cap has been exhausted."""


class CircuitBreaker:
    """Simple open/half-open/closed circuit breaker protecting cloud calls."""

    def __init__(self, *, failure_threshold: int = 4, recovery_timeout_s: float = 30.0) -> None:
        self.failure_threshold = max(1, failure_threshold)
        self.recovery_timeout_s = max(1.0, recovery_timeout_s)
        self._failure_count = 0
        self._opened_at: float | None = None

    @property
    def state(self) -> str:
        """Current circuit state: 'closed', 'open', or 'half_open'."""
        if self._opened_at is None:
            return "closed"
        if (time.monotonic() - self._opened_at) >= self.recovery_timeout_s:
            return "half_open"
        return "open"

    def allow_request(self) -> bool:
        """Return True if a request is permitted under current circuit state."""
        return self.state in ("closed", "half_open")

    def record_success(self) -> None:
        """Reset failure counters after a successful cloud response."""
        self._failure_count = 0
        self._opened_at = None

    def record_failure(self) -> None:
        """Record transient/upstream failure and trip open once threshold is reached."""
        self._failure_count += 1
        if self._failure_count >= self.failure_threshold:
            self._opened_at = time.monotonic()

    def reset(self) -> None:
        """Explicitly close circuit (used in tests or manual probe resets)."""
        self._failure_count = 0
        self._opened_at = None


@dataclass
class StageExecutionRecord:
    """Audit record captured per pipeline stage for Processing Details & eval reports."""

    stage: str
    engine: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: float = 0.0
    escalated: bool = False
    escalation_reason: str | None = None
    cached: bool = False


class DocBudgetTracker:
    """Tracks per-document token/USD spend and enforces hard budget caps cleanly."""

    def __init__(self, *, max_usd: float = 0.10, max_tokens: int = 40000) -> None:
        self.max_usd = max(0.0, float(max_usd))
        self.max_tokens = max(0, int(max_tokens))
        self.total_tokens = 0
        self.total_cost_usd = 0.0
        self.records: list[StageExecutionRecord] = []
        self.budget_exceeded = False

    def ensure_within_budget(self) -> None:
        """Raise CloudBudgetExceededError if document cap is already reached."""
        if (self.max_usd > 0 and self.total_cost_usd >= self.max_usd) or (
            self.max_tokens > 0 and self.total_tokens >= self.max_tokens
        ):
            self.budget_exceeded = True
            raise CloudBudgetExceededError(
                f"Per-document cloud budget reached (tokens={self.total_tokens}/{self.max_tokens}, "
                f"usd=${self.total_cost_usd:.4f}/${self.max_usd:.4f})."
            )

    def record(self, rec: StageExecutionRecord) -> None:
        """Append stage execution telemetry and accumulate cloud token/USD totals."""
        self.records.append(rec)
        if not rec.cached and not rec.engine.startswith(("local", "deterministic", "mock")):
            self.total_tokens += rec.total_tokens
            self.total_cost_usd = round(self.total_cost_usd + rec.cost_usd, 6)
            if (self.max_usd > 0 and self.total_cost_usd >= self.max_usd) or (
                self.max_tokens > 0 and self.total_tokens >= self.max_tokens
            ):
                self.budget_exceeded = True

    def summary_dict(self) -> dict[str, Any]:
        """Serialize spend and stage execution telemetry cleanly for JSON/UI."""
        return {
            "total_tokens": self.total_tokens,
            "total_cost_usd": round(self.total_cost_usd, 6),
            "max_usd_per_doc": self.max_usd,
            "max_tokens_per_doc": self.max_tokens,
            "budget_exceeded": self.budget_exceeded,
            "stages": [
                {
                    "stage": r.stage,
                    "engine": r.engine,
                    "model": r.model,
                    "prompt_tokens": r.prompt_tokens,
                    "completion_tokens": r.completion_tokens,
                    "total_tokens": r.total_tokens,
                    "cost_usd": round(r.cost_usd, 6),
                    "latency_ms": round(r.latency_ms, 2),
                    "escalated": r.escalated,
                    "escalation_reason": r.escalation_reason,
                    "cached": r.cached,
                }
                for r in self.records
            ],
        }


class SpendAggregator:
    """Cumulative spend report across multiple documents or evaluation runs."""

    def __init__(self) -> None:
        self.docs_count = 0
        self.cloud_calls = 0
        self.cache_hits = 0
        self.total_tokens = 0
        self.total_cost_usd = 0.0
        self.per_doc_costs: list[float] = []

    def add_tracker(self, tracker: DocBudgetTracker) -> None:
        """Merge a completed document tracker into cumulative evaluation totals."""
        self.docs_count += 1
        doc_cost = tracker.total_cost_usd
        self.total_cost_usd = round(self.total_cost_usd + doc_cost, 6)
        self.total_tokens += tracker.total_tokens
        self.per_doc_costs.append(doc_cost)
        for rec in tracker.records:
            if rec.cached:
                self.cache_hits += 1
            elif rec.engine.startswith("cloud"):
                self.cloud_calls += 1

    def to_dict(self) -> dict[str, Any]:
        """Serialize run-wide spend metrics."""
        avg_cost = (self.total_cost_usd / self.docs_count) if self.docs_count else 0.0
        return {
            "docs_count": self.docs_count,
            "cloud_calls": self.cloud_calls,
            "cache_hits": self.cache_hits,
            "total_tokens": self.total_tokens,
            "total_cost_usd": round(self.total_cost_usd, 6),
            "avg_cost_per_doc_usd": round(avg_cost, 6),
        }


class StageCache:
    """Bounded in-memory cache keyed by (stage, input_hash, prompt_version, model)."""

    def __init__(self, max_entries: int = 2048) -> None:
        self._max_entries = max(16, max_entries)
        self._store: dict[str, Any] = {}

    @staticmethod
    def build_key(
        *,
        stage: str,
        input_hash: str,
        prompt_version: str,
        model: str,
    ) -> str:
        """Compute canonical SHA-256 cache key for a deterministic stage call."""
        raw = f"{stage}|{input_hash}|{prompt_version}|{model}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def get(self, key: str) -> Any | None:
        """Return cached object if present."""
        return self._store.get(key)

    def put(self, key: str, value: Any) -> None:
        """Store object evicting oldest FIFO key when cap reached."""
        if key not in self._store and len(self._store) >= self._max_entries:
            oldest = next(iter(self._store))
            self._store.pop(oldest, None)
        self._store[key] = value

    def clear(self) -> None:
        """Clear cached entries (primarily for tests)."""
        self._store.clear()


_GLOBAL_STAGE_CACHE = StageCache()
_GLOBAL_CIRCUIT_BREAKER = CircuitBreaker()


def get_global_stage_cache() -> StageCache:
    """Return process-wide stage cache keyed by (stage, input_hash, prompt_version, model)."""
    return _GLOBAL_STAGE_CACHE


def get_global_circuit_breaker() -> CircuitBreaker:
    """Return process-wide cloud circuit breaker."""
    return _GLOBAL_CIRCUIT_BREAKER
