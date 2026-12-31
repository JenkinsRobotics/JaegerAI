"""Live LLM provider API telemetry, pricing catalog, rate-limit headers & SQLite usage ledger.

Pulls official documented metadata from:
  - Local Ollama (`/api/tags`, `/api/ps`)
  - Ollama Cloud (`https://ollama.com/api/balance`, `https://ollama.com/api/usage?range=7d&group_by=model`)
  - OpenRouter (`https://openrouter.ai/api/v1/models`, `https://openrouter.ai/api/v1/key`)
  - OpenAI / Anthropic / Gemini rate-limit response headers (`x-ratelimit-*`, `anthropic-ratelimit-*`, `Retry-After`)

Pure stdlib + embedded SQLite WAL (zero external infrastructure daemons).

Layout (backend audit F-1 split):
  - ``provider_telemetry_store``: SQLite persistence (``ModelUsageLedger`` writes, risk cards).
  - ``provider_telemetry_summary``: pricing, rate-limit parsing, live fetchers, usage
    aggregation (``ModelUsageSummaryMixin``) and route governance.

This module stays the public import path and re-exports every public name.
"""

from __future__ import annotations

from .provider_telemetry_store import ModelUsageLedger
from .provider_telemetry_summary import (
    ModelPricing,
    RateLimitSnapshot,
    estimate_model_pricing,
    evaluate_route_governance,
    fetch_ollama_cloud_telemetry,
    fetch_openrouter_telemetry,
    is_quiet_hour,
    parse_rate_limit_headers,
)

__all__ = [
    "ModelPricing",
    "ModelUsageLedger",
    "RateLimitSnapshot",
    "estimate_model_pricing",
    "evaluate_route_governance",
    "fetch_ollama_cloud_telemetry",
    "fetch_openrouter_telemetry",
    "is_quiet_hour",
    "parse_rate_limit_headers",
]
