"""Unit tests for central PreflightGate, ProviderCircuitBreaker, and budget hard-block/force-local policy."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from jaeger_models import (
    BudgetExceededError,
    FallbackReason,
    HybridRoutingConfig,
    ModelUsageLedger,
    PreflightDecision,
    PreflightGate,
    PreflightGuardedModel,
    ProviderCircuitBreaker,
    ProviderCircuitOpenError,
    ReplayModel,
    SharedProviderRestRegistry,
    build_default_model,
    evaluate_preflight,
)


def _seed_spend(tmp_path: Path, usd: float, *, model_id: str = "openai:gpt-5", errors: int = 0) -> ModelUsageLedger:
    ledger = ModelUsageLedger(tmp_path / "telemetry.sqlite3")
    if usd > 0:
        ledger.record_call(
            model_id=model_id,
            provider="openai",
            prompt_tokens=1000,
            completion_tokens=500,
            estimated_cost_usd=usd,
            http_status=200,
        )
    for _ in range(errors):
        ledger.record_call(
            model_id=model_id,
            provider="openai",
            prompt_tokens=100,
            completion_tokens=0,
            estimated_cost_usd=0.0,
            http_status=500,
        )
    return ledger


def test_under_budget_cloud_allowed(tmp_path: Path) -> None:
    ledger = _seed_spend(tmp_path, usd=1.25)
    cfg = HybridRoutingConfig(
        primary="openai:gpt-5",
        fallback="ollama:qwen3:8b",
        daily_cloud_budget_usd=5.0,
    )
    metered: list[PreflightDecision] = []
    gate = PreflightGate(ledger=ledger, config=cfg, metering_hook=metered.append)
    dec = gate.enforce("openai:gpt-5")
    assert dec.allowed is True
    assert dec.action == "allow"
    assert dec.effective_model == "openai:gpt-5"
    assert dec.blocked_by == ""
    assert len(metered) == 1
    assert gate.stats()["counters"]["allowed"] == 1


def test_over_budget_cloud_hard_blocked_and_forced_to_local_ollama(tmp_path: Path) -> None:
    ledger = _seed_spend(tmp_path, usd=6.50)
    cfg = HybridRoutingConfig(
        primary="openai:gpt-5",
        fallback="ollama:qwen3:8b",
        daily_cloud_budget_usd=5.0,
    )
    gate = PreflightGate(ledger=ledger, config=cfg)

    cloud_mod = ReplayModel([{"content": "SHOULD NOT BE CALLED"}], model_id="openai:gpt-5")
    local_mod = ReplayModel([{"content": "handled locally by ollama"}], model_id="ollama:qwen3:8b")

    guarded = PreflightGuardedModel(
        cloud_mod,
        gate=gate,
        model_builder=lambda mid: local_mod,
    )
    res = guarded.complete([{"role": "user", "content": "hi"}])
    assert res["content"] == "handled locally by ollama"
    assert len(cloud_mod.calls) == 0, "Cloud model must never be called once budget cap is exceeded"
    assert len(local_mod.calls) == 1
    assert guarded.last_decision is not None
    assert guarded.last_decision.action == "force_local"
    assert guarded.last_decision.blocked_by == "budget_cap"
    assert guarded.last_decision.effective_model == "ollama:qwen3:8b"
    assert gate.stats()["counters"]["forced_local"] == 1


def test_over_budget_with_no_local_fallback_fails_closed(tmp_path: Path) -> None:
    ledger = _seed_spend(tmp_path, usd=5.01)
    cfg = HybridRoutingConfig(
        primary="openai:gpt-5",
        fallback="",
        jev_local_model="",
        background="",
        daily_cloud_budget_usd=5.0,
    )
    gate = PreflightGate(ledger=ledger, config=cfg)
    cloud_mod = ReplayModel([{"content": "leak"}], model_id="openai:gpt-5")
    guarded = PreflightGuardedModel(cloud_mod, gate=gate)

    with pytest.raises(BudgetExceededError) as exc_info:
        guarded.complete([{"role": "user", "content": "hi"}])
    assert exc_info.value.decision.blocked_by == "budget_cap"
    assert exc_info.value.decision.action == "block"
    assert len(cloud_mod.calls) == 0
    assert gate.stats()["counters"]["blocked"] == 1


def test_over_budget_when_fallback_forbidden_fails_closed(tmp_path: Path) -> None:
    ledger = _seed_spend(tmp_path, usd=2.0)
    cfg = HybridRoutingConfig(
        primary="openai:gpt-5",
        fallback="ollama:qwen3:8b",
        autonomous_cloud_budget_usd=1.5,
    )
    probes: list[HybridRoutingConfig] = []

    def resolve_local(config: HybridRoutingConfig) -> str:
        probes.append(config)
        return config.fallback

    gate = PreflightGate(ledger=ledger, config=cfg, local_fallback_resolver=resolve_local)
    with pytest.raises(BudgetExceededError):
        gate.enforce("openai:gpt-5", is_autonomous=True, allow_local_fallback=False)
    assert not probes


def test_circuit_breaker_open_forces_local_and_recovers_after_cooldown() -> None:
    cb = ProviderCircuitBreaker(failure_threshold=2, window_s=300.0, cooldown_s=60.0)
    cfg = HybridRoutingConfig(primary="anthropic:claude-sonnet-4-5", fallback="ollama:qwen3:8b")
    gate = PreflightGate(circuit_breaker=cb, config=cfg)

    t0 = 1000.0
    cb.record_failure("anthropic", error="503 unavailable", now=t0)
    assert gate.evaluate("anthropic:claude-sonnet-4-5", now=t0 + 1).action == "allow"

    cb.record_failure("anthropic", error="503 unavailable", now=t0 + 2)
    dec = gate.evaluate("anthropic:claude-sonnet-4-5", now=t0 + 5)
    assert dec.action == "force_local"
    assert dec.blocked_by == "circuit_breaker"
    assert dec.effective_model == "ollama:qwen3:8b"

    # After cooldown expires, circuit auto-recovers
    dec_after = gate.evaluate("anthropic:claude-sonnet-4-5", now=t0 + 65)
    assert dec_after.action == "allow"


def test_resting_402_provider_forced_local_or_blocked() -> None:
    rests = SharedProviderRestRegistry()
    t0 = 2000.0
    rests.mark_resting("openrouter", FallbackReason.OUT_OF_CREDITS, now=t0)

    cfg_with_local = HybridRoutingConfig(
        primary="openrouter:qwen/qwen3-coder",
        fallback="ollama:qwen3:8b",
    )
    dec = evaluate_preflight(
        "openrouter:qwen/qwen3-coder",
        rests=rests,
        config=cfg_with_local,
        now=t0 + 10,
    )
    assert dec.action == "force_local"
    assert dec.blocked_by == "rest_registry"
    assert dec.effective_model == "ollama:qwen3:8b"

    cfg_no_local = HybridRoutingConfig(primary="openrouter:qwen/qwen3-coder")
    gate_no_local = PreflightGate(rests=rests, config=cfg_no_local)
    with pytest.raises(ProviderCircuitOpenError) as exc_info:
        gate_no_local.enforce("openrouter:qwen/qwen3-coder", now=t0 + 10)
    assert exc_info.value.decision.blocked_by == "rest_registry"


def test_post_call_402_outcome_marks_provider_resting() -> None:
    rests = SharedProviderRestRegistry()
    cfg = HybridRoutingConfig(primary="openai:gpt-5", fallback="ollama:qwen3:8b")
    post_events: list[dict[str, Any]] = []
    gate = PreflightGate(rests=rests, config=cfg, post_call_hook=post_events.append)

    gate.record_outcome(
        "openai:gpt-5",
        ok=False,
        error=RuntimeError("HTTP 402 Payment Required: insufficient credits"),
        now=3000.0,
    )
    assert rests.is_resting("openai", now=3005.0) is not None
    assert len(post_events) == 1
    assert post_events[0]["ok"] is False

    dec = gate.evaluate("openai:gpt-5", now=3005.0)
    assert dec.action == "force_local"
    assert dec.effective_model == "ollama:qwen3:8b"


def test_build_default_model_wraps_with_preflight_gate() -> None:
    gate = PreflightGate(config=HybridRoutingConfig(fallback="ollama:qwen3:8b"))
    mod = build_default_model(model="ollama:qwen3:8b", preflight_gate=gate)
    assert isinstance(mod, PreflightGuardedModel)
    assert mod.model_id == "qwen3:8b"
