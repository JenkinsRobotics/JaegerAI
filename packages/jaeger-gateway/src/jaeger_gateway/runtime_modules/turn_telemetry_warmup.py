"""Primary Ollama warmup and per-turn model usage/cache-collapse telemetry recording."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
from collections.abc import Mapping
from datetime import datetime
from typing import Any
from urllib.request import Request, urlopen

from jaeger_models import (
    BUILTIN_JEV_DECIDER_ID,
    JEVOS_RELEASE_VERSION,
    JEVOS_VARIANTS,
    JevRoutedModel,
    discover_jev_gguf,
    get_cached_llamacpp_scorer,
    install_jevos_gguf,
    is_quiet_hour,
    llamacpp_available,
    peek_cached_llamacpp_scorer,
)

logger = logging.getLogger(__name__)


def efficiency_report(rt: Any) -> dict[str, Any]:
    """Live Time-Efficiency, Resource, Provider Budget & Fleet Utilization summary."""
    from .turn_model_router import evaluate_resource_route

    cfg = rt.routing.load()
    snap = (rt.sysmon.snapshot_payload(fresh=False) or {}).get("current") or {}
    spend_24h = rt.model_ledger.spend_in_window(window_s=86400.0)
    summary_24h = rt.model_ledger.summarize(window_days=1.0)
    models = list(summary_24h.get("models") or [])
    local_calls = sum(int(m.get("calls") or 0) for m in models if "local" in str(m.get("provider") or ""))
    cloud_calls = sum(int(m.get("calls") or 0) for m in models if "local" not in str(m.get("provider") or ""))
    total_calls = local_calls + cloud_calls
    owner_preview = evaluate_resource_route(rt, {"target": "cloud", "is_autonomous": False})
    gov_preview = evaluate_resource_route(rt, {"target": "cloud", "is_autonomous": True})
    return {
        "ok": True,
        "jev_active": isinstance(rt.model, JevRoutedModel),
        "routing_mode": cfg.routing_mode,
        "autonomy_mode": rt.initiative.get_config().get("auto_goal_mode", "balanced"),
        "is_quiet_hours": is_quiet_hour(datetime.now().hour, quiet_start_hour=cfg.quiet_start_hour, quiet_end_hour=cfg.quiet_end_hour),
        "quiet_window": f"{cfg.quiet_start_hour:02d}:00-{cfg.quiet_end_hour:02d}:00",
        "cloud_spend_24h_usd": round(spend_24h, 4),
        "daily_cloud_budget_usd": cfg.daily_cloud_budget_usd,
        "autonomous_cloud_budget_usd": cfg.autonomous_cloud_budget_usd,
        "local_calls_24h": local_calls,
        "cloud_calls_24h": cloud_calls,
        "local_share_pct": round((local_calls / total_calls) * 100.0, 1) if total_calls else 0.0,
        "ram_used_pct": float(snap.get("ram_used_pct") or 0.0),
        "pressure_level": str(snap.get("pressure_level") or "nominal"),
        "fleet_hosts_enabled": sum(1 for h in rt.remote_hosts.list_public() if h.get("enabled")),
        "owner_route_preview": owner_preview,
        "autonomous_route_preview": gov_preview,
    }


def jev_engine_status(rt: Any) -> dict[str, Any]:
    gguf_path = discover_jev_gguf(rt.state_dir)
    has_llamacpp = llamacpp_available()
    live_stats = None
    if gguf_path is not None:
        cached = peek_cached_llamacpp_scorer(gguf_path)
        if cached is not None:
            live_stats = cached.stats()
    return {
        "ok": True,
        "llamacpp_available": has_llamacpp,
        "gguf_installed": gguf_path is not None,
        "engine_ready": bool(has_llamacpp and gguf_path is not None),
        "gguf_path": str(gguf_path) if gguf_path is not None else None,
        "gguf_name": gguf_path.name if gguf_path is not None else None,
        "gguf_size_mb": round(gguf_path.stat().st_size / (1024 * 1024), 1) if gguf_path is not None else None,
        "release_version": JEVOS_RELEASE_VERSION,
        "default_decider_id": BUILTIN_JEV_DECIDER_ID,
        "uses_ollama": False,
        "variants": JEVOS_VARIANTS,
        "live_stats": live_stats,
    }


def install_jev_engine(rt: Any, payload: Mapping[str, Any]) -> dict[str, Any]:
    variant = str(payload.get("variant") or "q4_k_m").strip().lower()
    result = install_jevos_gguf(rt.state_dir, variant=variant)
    warmed = False
    if llamacpp_available() and result.get("path"):
        get_cached_llamacpp_scorer(result["path"])
        warmed = True
    return {
        **result,
        "warmed": warmed,
        "status": jev_engine_status(rt),
    }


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
    reason: str = "chat",
    assignment_id: str = "",
    attempted_model: str = "",
    fallback: bool = False,
    automatic: bool = False,
) -> None:
    """Record per-turn token usage, latency, and prompt-cache health in `ModelUsageLedger`."""
    from jaeger_models.provider_telemetry import estimate_model_pricing

    from .turn_model_router import infer_model_provider

    try:
        verdict = str(result.get("verdict") or "").strip().lower()
        origin = "automatic" if automatic else "user"
        if result.get("native_skip") is True or verdict == "native_skip":
            rt.model_ledger.record_native_skip(
                origin=origin, reason=reason, assignment_id=assignment_id, duration_ms=elapsed_ms,
            )
            return
        attempted = infer_model_provider(attempted_model or model_id)
        served = str(result.get("served_model") or "")
        if client is None and served and ":" in served:
            model_id = served
        content = str(result.get("content") or "")
        provider = (
            estimate_model_pricing(model_id, client=client).provider
            if client is not None
            else infer_model_provider(model_id)
        )
        cancelled = (
            verdict in ("loop_halted", "cancelled", "canceled", "aborted")
            or content.lstrip().lower().startswith(("aborted:", "cancelled", "halted by e-stop"))
        )
        http_status = 500 if (not cancelled and verdict in ("error", "failed", "timeout")) else 200
        usage = result.get("usage") if isinstance(result.get("usage"), Mapping) else {}
        estimate = not cancelled and http_status == 200
        prompt_tokens = int(usage.get("prompt_tokens", usage.get("input_tokens")) or 0)
        if estimate and not {"prompt_tokens", "input_tokens"}.intersection(usage):
            prompt_tokens = max(1, len(prompt or "") // 4)
        cached_tokens = max(0, int(usage.get("cache_read_tokens") or usage.get("cached_tokens") or 0))
        completion_tokens = int(usage.get("completion_tokens", usage.get("output_tokens")) or 0)
        if estimate and not {"completion_tokens", "output_tokens"}.intersection(usage):
            completion_tokens = max(1, len(content) // 4)
        latency = max(1, int(elapsed_ms))
        tps = round(completion_tokens / max(0.05, latency / 1000.0), 2)
        rt.model_ledger.record_call(
            model_id=model_id or "unknown",
            provider=provider,
            client=client,
            origin=origin,
            reason=reason,
            assignment_id=assignment_id,
            attempted_provider=attempted if attempted_model or client is None else provider,
            provider_confirmed=client is not None or bool(served and ":" in served),
            fallback=fallback or result.get("fallback_occurred") is True or bool(
                served and attempted != "unknown" and provider != attempted and client is None
            ),
            outcome="cancelled" if cancelled else ("failed" if http_status >= 400 else "success"),
            reasoning_tokens=int(usage.get("reasoning_tokens") or 0),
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
