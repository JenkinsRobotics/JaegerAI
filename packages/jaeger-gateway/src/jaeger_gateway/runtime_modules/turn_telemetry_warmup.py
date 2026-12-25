"""Primary Ollama warmup and per-turn model usage/cache-collapse telemetry recording."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
from collections.abc import Mapping
from typing import Any
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)


def warm_primary_model(rt: Any, *, keep_alive: str = "15m") -> dict[str, Any]:
    """Pre-warm the active primary Ollama model so turn 1 in live voice mode has zero cold-start lag."""
    from .turn_model_router import base_model

    t0 = time.monotonic()
    try:
        policy = rt.routing.load()
        base = base_model(rt)
        fallback_model = str(getattr(base, "model_id", "") or getattr(base, "name", "") or "")
        model_name = str(
            getattr(policy, "primary", "") or getattr(policy, "primary_model", "") or fallback_model
        ).strip()
    except (OSError, RuntimeError, ValueError, TypeError, AttributeError):
        logger.debug("Could not resolve primary model during warmup", exc_info=True)
        model_name = ""
    if not model_name:
        return {"ok": False, "warmed": False, "reason": "no_primary_model"}
    ollama_model = model_name.split(":", 1)[1] if model_name.startswith("ollama:") else model_name
    if any(
        model_name.startswith(p)
        for p in ("openai:", "anthropic:", "gemini:", "google:", "omlx:", "mlx:", "gguf:")
    ):
        return {"ok": True, "warmed": False, "model": model_name, "reason": "non_ollama_provider"}
    ollama_base = (
        os.environ.get("OLLAMA_HOST") or os.environ.get("JAEGER_OLLAMA_URL") or "http://127.0.0.1:11434"
    ).rstrip("/")
    if not ollama_base.startswith(("http://", "https://")):
        ollama_base = "http://" + ollama_base
    ka = str(keep_alive or os.environ.get("JAEGER_OLLAMA_KEEP_ALIVE") or "15m")
    payload = json.dumps({"model": ollama_model, "messages": [], "keep_alive": ka}).encode("utf-8")
    req = Request(
        f"{ollama_base}/api/chat",
        data=payload,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(req, timeout=18.0) as resp:  # noqa: S310
            _ = resp.read()
        return {
            "ok": True,
            "warmed": True,
            "model": ollama_model,
            "keep_alive": ka,
            "ms": round((time.monotonic() - t0) * 1000.0, 1),
        }
    except (OSError, ValueError, RuntimeError) as exc:
        return {
            "ok": False,
            "warmed": False,
            "model": ollama_model,
            "error": f"{type(exc).__name__}: {exc}",
            "ms": round((time.monotonic() - t0) * 1000.0, 1),
        }


def record_turn_telemetry(
    rt: Any,
    *,
    model_id: str,
    prompt: str,
    result: Mapping[str, Any],
    elapsed_ms: int,
    session_id: str = "",
    client: Any = None,
) -> None:
    """Record per-turn token usage, latency, and prompt-cache health in `ModelUsageLedger`."""
    from jaeger_models.provider_telemetry import estimate_model_pricing

    from .turn_model_router import infer_model_provider

    try:
        verdict = str(result.get("verdict") or "").strip().lower()
        content = str(result.get("content") or "")
        provider = (
            estimate_model_pricing(model_id, client=client).provider
            if client is not None
            else infer_model_provider(model_id)
        )
        cancelled = (
            verdict == "loop_halted"
            or content.lstrip().lower().startswith(("aborted:", "cancelled", "halted by e-stop"))
        )
        http_status = 500 if (not cancelled and verdict in ("error", "failed", "timeout")) else 200
        usage = result.get("usage") if isinstance(result.get("usage"), Mapping) else {}
        prompt_tokens = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0) or max(
            1, len(prompt or "") // 4
        )
        cached_tokens = max(0, int(usage.get("cache_read_tokens") or usage.get("cached_tokens") or 0))
        completion_tokens = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0) or max(
            1, len(content) // 4
        )
        latency = max(1, int(elapsed_ms))
        tps = round(completion_tokens / max(0.05, latency / 1000.0), 2)
        rt.model_ledger.record_call(
            model_id=model_id or "unknown",
            provider=provider,
            client=client,
            prompt_tokens=prompt_tokens,
            cached_tokens=cached_tokens,
            completion_tokens=completion_tokens,
            latency_ms=latency,
            tps=tps,
            http_status=http_status,
        )
        if session_id:
            collapse = rt.cache_health.record(
                conversation_id=session_id,
                provider=provider,
                model=model_id or "unknown",
                cache_read_tokens=cached_tokens,
                compacted=bool(result.get("compacted")),
            )
            if collapse is not None:
                rt.global_bus.publish(
                    "cache.collapse",
                    {
                        "session_id": session_id,
                        "provider": collapse.provider,
                        "model": collapse.model,
                        "previous_cached_tokens": collapse.previous_cached_tokens,
                        "current_cached_tokens": collapse.current_cached_tokens,
                        "missed_tokens": collapse.missed_tokens,
                        "reason": collapse.reason,
                    },
                )
    except (OSError, sqlite3.Error, RuntimeError, ValueError, TypeError, AttributeError):
        logger.debug("Turn telemetry recording skipped", exc_info=True)


__all__ = ["record_turn_telemetry", "warm_primary_model"]
