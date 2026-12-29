"""Comprehensive tests for Lane H: unified provider schema, declarative per-task
fallback chains, health-aware failover, dynamic oMLX/MLX discovery, and enforced
keyed-provider usage/quota tracking.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
from jaeger_contracts import ModelProfile
from jaeger_models import (
    OPTIONAL_PROVIDER_SPECS,
    PROVIDER_SPECS,
    TASK_KINDS,
    CallableModel,
    DiscoveredMlxModel,
    FallbackChainEntry,
    HealthPolicySchema,
    HealthState,
    LocalMlxDiscoveryResult,
    ModelCatalog,
    ModelRouter,
    ModelUsageLedger,
    ProviderConfigError,
    ProviderEntrySchema,
    ProviderHealthMonitor,
    ProviderQuotaPolicy,
    ProviderUsageRegistry,
    TaskFallbackChain,
    TaskModelRouter,
    UnifiedProviderConfig,
    UntrackedKeyedProviderError,
    build_default_provider_config,
    build_default_usage_registry,
    discover_local_mlx_models,
    infer_mlx_capabilities,
    load_provider_config,
    normalize_task_kind,
    parse_provider_config,
    scan_hf_mlx_cache,
    scan_omlx_models_dir,
    validate_provider_config,
)
from jaeger_models.providers import PartialModelStreamError


def _ok_model(name: str, text: str, *, local_only: bool = False, prompt_tokens: int = 20, completion_tokens: int = 10) -> CallableModel:
    profile = ModelProfile(model_id=name, provider="local" if local_only else "cloud", context_window=32768, local_only=local_only)
    catalog = ModelCatalog(initial={name: profile})

    def _fn(messages: Any, kwargs: dict[str, Any]) -> dict[str, Any]:
        return {
            "content": text,
            "model": name,
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
            },
        }

    return CallableModel(name, _fn, catalog=catalog)


def _failing_model(name: str, exc: Exception, *, local_only: bool = False) -> CallableModel:
    profile = ModelProfile(model_id=name, provider="local" if local_only else "cloud", context_window=32768, local_only=local_only)
    catalog = ModelCatalog(initial={name: profile})

    def _fn(messages: Any, kwargs: dict[str, Any]) -> dict[str, Any]:
        raise exc

    return CallableModel(name, _fn, catalog=catalog)


def _sample_config_dict() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "default_task": "chat",
        "health_policy": {
            "unhealthy_threshold": 2,
            "cooldown_s": 30.0,
            "max_cooldown_s": 300.0,
            "probe_timeout_s": 2.0,
        },
        "providers": {
            "omlx": {
                "kind": "local",
                "backend": "omlx",
                "base_url": "http://127.0.0.1:8000",
                "requires_key": False,
                "capabilities": ["chat", "code", "vision", "voice"],
            },
            "anthropic": {
                "kind": "cloud",
                "base_url": "https://api.anthropic.com",
                "api_key_env": "ANTHROPIC_API_KEY",
                "requires_key": True,
                "usage_tracker": "ledger:anthropic",
                "capabilities": ["chat", "code", "vision"],
            },
            "openai": {
                "kind": "cloud",
                "base_url": "https://api.openai.com/v1",
                "api_key_env": "OPENAI_API_KEY",
                "requires_key": True,
                "usage_tracker": "ledger:openai",
                "capabilities": ["chat", "code", "vision", "voice"],
            },
            "gemini": {
                "kind": "cloud",
                "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
                "api_key_env": "GEMINI_API_KEY",
                "requires_key": True,
                "usage_tracker": "ledger:gemini",
                "capabilities": ["chat", "code", "vision", "voice"],
            },
        },
        "task_chains": {
            "chat": {
                "steps": [
                    {"provider_id": "omlx", "model_id": ""},
                    {"provider_id": "anthropic", "model_id": "anthropic:claude-sonnet-4-5"},
                    {"provider_id": "openai", "model_id": "openai:gpt-5-mini"},
                ],
                "max_attempts": 3,
            },
            "code": {
                "steps": [
                    {"provider_id": "anthropic", "model_id": "anthropic:claude-sonnet-4-5"},
                    {"provider_id": "openai", "model_id": "openai:gpt-5"},
                ],
                "max_attempts": 2,
            },
            "vision": {
                "steps": [
                    {"provider_id": "omlx", "model_id": ""},
                    {"provider_id": "gemini", "model_id": "gemini:gemini-2.5-flash"},
                ],
                "max_attempts": 2,
            },
            "voice": {
                "steps": [
                    {"provider_id": "omlx", "model_id": ""},
                    {"provider_id": "openai", "model_id": "openai:gpt-5-mini"},
                ],
                "max_attempts": 2,
            },
        },
    }


def _sample_discovery() -> LocalMlxDiscoveryResult:
    return LocalMlxDiscoveryResult(
        models=(
            DiscoveredMlxModel(
                model_id="omlx:Synthetic-Chat-8B-4bit",
                raw_id="Synthetic-Chat-8B-4bit",
                source="omlx_server",
                backend="omlx",
                capabilities=("chat", "code"),
                resident=True,
            ),
            DiscoveredMlxModel(
                model_id="omlx:Synthetic-VL-4B-4bit",
                raw_id="Synthetic-VL-4B-4bit",
                source="omlx_server",
                backend="omlx",
                capabilities=("chat", "code", "vision"),
                resident=False,
            ),
            DiscoveredMlxModel(
                model_id="mlx:mlx-community/Synthetic-Audio-TTS-8bit",
                raw_id="mlx-community/Synthetic-Audio-TTS-8bit",
                source="hf_cache",
                backend="mlx",
                capabilities=("voice",),
                resident=False,
            ),
        ),
        server_url="http://127.0.0.1:8000",
        server_reachable=True,
        sources_checked=("omlx_server", "omlx_dir", "hf_cache"),
    )


# ---------------------------------------------------------------------------
# Method 4: Unified validated provider config schema
# ---------------------------------------------------------------------------


def test_default_provider_config_is_valid_mlx_only_and_no_hardcoded_local_models() -> None:
    reg = build_default_usage_registry()
    cfg = build_default_provider_config(usage_registry=reg)
    assert validate_provider_config(cfg, usage_registry=reg) == []
    assert set(cfg.task_chains.keys()) == set(TASK_KINDS)
    assert "ollama" not in cfg.providers
    assert "ollama_cloud" not in cfg.providers
    assert cfg.providers["omlx"].backend == "omlx"
    assert cfg.providers["omlx"].models == ()
    for chain in cfg.task_chains.values():
        for step in chain.steps:
            if step.provider_id == "omlx":
                assert step.model_id == ""


def test_schema_rejects_ollama_backend_invalid_urls_unknown_provider_and_missing_tracker() -> None:
    raw = _sample_config_dict()
    raw["providers"]["omlx"]["backend"] = "ollama"
    raw["providers"]["anthropic"]["base_url"] = "ftp://bad-scheme.example"
    raw["providers"]["openai"]["usage_tracker"] = ""
    raw["task_chains"]["chat"]["steps"].append({"provider_id": "nonexistent", "model_id": "x"})

    with pytest.raises(ProviderConfigError) as exc_info:
        parse_provider_config(raw, usage_registry=build_default_usage_registry())

    joined = " | ".join(exc_info.value.errors)
    assert "disallowed local backend" in joined
    assert "invalid base_url" in joined
    assert "usage_tracker" in joined
    assert "unknown provider 'nonexistent'" in joined


def test_load_provider_config_roundtrip_from_json(tmp_path: Path) -> None:
    cfg_file = tmp_path / "providers.json"
    cfg_file.write_text(json.dumps(_sample_config_dict()), encoding="utf-8")
    loaded = load_provider_config(cfg_file, usage_registry=build_default_usage_registry())
    assert loaded.schema_version == 1
    assert loaded.to_dict()["default_task"] == "chat"
    assert loaded.task_chains["code"].steps[0].to_fallback_step().provider_key == "anthropic"


# ---------------------------------------------------------------------------
# Method 1 & 2: Declarative per-task fallback chains & routing
# ---------------------------------------------------------------------------


def test_per_task_routing_across_chat_code_vision_voice() -> None:
    cfg = parse_provider_config(_sample_config_dict(), usage_registry=build_default_usage_registry())
    calls: list[tuple[str, str]] = []

    def factory(pid: str, mid: str) -> CallableModel:
        calls.append((pid, mid))
        return _ok_model(mid, f"reply:{pid}:{mid}", local_only=(pid == "omlx"))

    router = TaskModelRouter(config=cfg, model_factory=factory, discovery=_sample_discovery())

    chat_res = router.complete([{"role": "user", "content": "hi"}], task_kind="chat")
    code_res = router.complete([{"role": "user", "content": "fix bug"}], task_kind="coding")
    vision_res = router.complete([{"role": "user", "content": "describe"}], task_kind="vision")
    voice_res = router.complete([{"role": "user", "content": "speak"}], task_kind="audio")

    assert chat_res["model"] == "omlx:Synthetic-Chat-8B-4bit"
    assert code_res["model"] == "anthropic:claude-sonnet-4-5"
    assert vision_res["model"] == "omlx:Synthetic-VL-4B-4bit"
    assert voice_res["model"] == "mlx:mlx-community/Synthetic-Audio-TTS-8bit"
    assert normalize_task_kind("coding") == "code"
    assert normalize_task_kind("audio") == "voice"
    assert len(calls) == 4


def test_model_router_supports_per_task_models_and_sensitive_fail_closed() -> None:
    primary = _ok_model("cloud:primary", "primary", local_only=False)
    code_m = _ok_model("cloud:code", "code", local_only=False)
    vision_m = _ok_model("omlx:vision", "vision", local_only=True)
    voice_m = _ok_model("omlx:voice", "voice", local_only=True)

    mr = ModelRouter(
        primary=primary,
        task_models={"code": code_m, "vision": vision_m, "voice": voice_m},
    )
    assert mr.select(task_kind="code") is code_m
    assert mr.select(task_kind="vision") is vision_m
    assert mr.select(task_kind="voice") is voice_m
    assert mr.select(task_kind="vision", sensitive=True) is vision_m
    with pytest.raises(PermissionError):
        mr.select(task_kind="code", sensitive=True)


def test_sensitive_turn_filters_cloud_and_fails_closed_when_local_unhealthy() -> None:
    cfg = parse_provider_config(_sample_config_dict(), usage_registry=build_default_usage_registry())
    now = [1000.0]
    health = ProviderHealthMonitor(policy=cfg.health_policy)
    health.record_failure("omlx", ConnectionError("server down"), now=now[0])
    health.record_failure("omlx", ConnectionError("server down"), now=now[0])

    router = TaskModelRouter(
        config=cfg,
        model_factory=lambda pid, mid: _ok_model(mid, "ok", local_only=(pid == "omlx")),
        health=health,
        discovery=_sample_discovery(),
        clock=lambda: now[0],
    )
    with pytest.raises(PermissionError, match="no healthy local MLX/oMLX"):
        router.complete([{"role": "user", "content": "secret"}], task_kind="chat", sensitive=True)


# ---------------------------------------------------------------------------
# Method 3: Provider health check, failover, unhealthy skip, cooldown recovery
# ---------------------------------------------------------------------------


def test_failover_skips_unhealthy_and_recovers_after_cooldown() -> None:
    cfg = parse_provider_config(_sample_config_dict(), usage_registry=build_default_usage_registry())
    now = [2000.0]
    anthropic_should_fail = [True]
    invoked: list[str] = []

    def factory(pid: str, mid: str) -> CallableModel:
        invoked.append(pid)
        if pid == "anthropic" and anthropic_should_fail[0]:
            return _failing_model(mid, RuntimeError("HTTP 429 rate limit exceeded"))
        return _ok_model(mid, f"ok:{pid}")

    health = ProviderHealthMonitor(policy=cfg.health_policy)
    router = TaskModelRouter(
        config=cfg,
        model_factory=factory,
        health=health,
        clock=lambda: now[0],
    )

    # First call: anthropic fails (DEGRADED, 1/2), fails over to openai.
    r1 = router.complete([{"role": "user", "content": "c1"}], task_kind="code")
    assert r1["content"] == "ok:openai"
    assert router.last_decision is not None and router.last_decision.failover_used is True
    assert health.get_record("anthropic", now=now[0]).state == HealthState.DEGRADED

    # Second call: anthropic fails again -> trips UNHEALTHY (2/2), fails over to openai.
    r2 = router.complete([{"role": "user", "content": "c2"}], task_kind="code")
    assert r2["content"] == "ok:openai"
    assert health.get_record("anthropic", now=now[0]).state == HealthState.UNHEALTHY

    # Third call during cooldown: anthropic is SKIPPED without invoking its model.
    invoked.clear()
    r3 = router.complete([{"role": "user", "content": "c3"}], task_kind="code")
    assert r3["content"] == "ok:openai"
    assert invoked == ["openai"]
    assert any(a.provider_id == "anthropic" and a.skipped_reason == "unhealthy_cooldown" for a in router.last_attempts)

    # Advance past 30s cooldown -> HALF_OPEN -> probe succeeds -> back to HEALTHY.
    now[0] += 35.0
    assert health.get_record("anthropic", now=now[0]).state == HealthState.HALF_OPEN
    anthropic_should_fail[0] = False
    invoked.clear()
    r4 = router.complete([{"role": "user", "content": "c4"}], task_kind="code")
    assert r4["content"] == "ok:anthropic"
    assert invoked == ["anthropic"]
    assert health.get_record("anthropic", now=now[0]).state == HealthState.HEALTHY


def test_non_retryable_error_does_not_failover() -> None:
    cfg = parse_provider_config(_sample_config_dict(), usage_registry=build_default_usage_registry())
    invoked: list[str] = []

    def factory(pid: str, mid: str) -> CallableModel:
        invoked.append(pid)
        if pid == "anthropic":
            return _failing_model(mid, PartialModelStreamError("mid-stream disconnect"))
        return _ok_model(mid, "should-not-run")

    router = TaskModelRouter(config=cfg, model_factory=factory)
    with pytest.raises(PartialModelStreamError):
        router.complete([{"role": "user", "content": "x"}], task_kind="code")
    assert invoked == ["anthropic"]


def test_active_health_probe_updates_state_and_latency() -> None:
    monitor = ProviderHealthMonitor(policy=HealthPolicySchema(unhealthy_threshold=1, cooldown_s=20.0))
    rec_bad = monitor.probe("omlx", lambda: False, now=100.0)
    assert rec_bad.state == HealthState.UNHEALTHY
    assert monitor.is_available("omlx", now=110.0) is False
    rec_ok = monitor.probe("omlx", lambda: True, now=125.0)
    assert rec_ok.state == HealthState.HEALTHY
    assert rec_ok.latency_ms is not None and rec_ok.latency_ms >= 0.0
    assert "omlx" in monitor.snapshot(now=125.0)


# ---------------------------------------------------------------------------
# Method 5: oMLX / MLX local model discovery (no hardcoded model names)
# ---------------------------------------------------------------------------


def test_mlx_cache_and_omlx_dir_discovery_and_deduplication(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Build synthetic oMLX dir
    omlx_dir = tmp_path / "omlx_models"
    m1 = omlx_dir / "Synthetic-Instruct-7B-4bit"
    m1.mkdir(parents=True)
    (m1 / "config.json").write_text(json.dumps({"quantization": {"bits": 4}, "model_type": "llm"}), encoding="utf-8")
    (m1 / "model.safetensors").write_bytes(b"0" * 64)

    # Build synthetic HF MLX cache (plus a GGUF repo that must be ignored)
    hf_dir = tmp_path / "hf_hub"
    snap1 = hf_dir / "models--mlx-community--Synthetic-Vision-VL-4B-4bit" / "snapshots" / "rev1"
    snap1.mkdir(parents=True)
    (snap1 / "config.json").write_text(
        json.dumps({"quantization": {"bits": 4}, "vision_config": {"hidden_size": 768}}),
        encoding="utf-8",
    )
    (snap1 / "weights.safetensors").write_bytes(b"0" * 128)

    snap_gguf = hf_dir / "models--someone--Synthetic-GGUF" / "snapshots" / "rev1"
    snap_gguf.mkdir(parents=True)
    (snap_gguf / "config.json").write_text(json.dumps({"model_type": "llm"}), encoding="utf-8")
    (snap_gguf / "model.gguf").write_bytes(b"0" * 32)

    assert len(scan_omlx_models_dir(omlx_dir)) == 1
    hf_found = scan_hf_mlx_cache(hf_dir)
    assert len(hf_found) == 1
    assert "vision" in hf_found[0].capabilities

    # Mock live oMLX server returning Synthetic-Instruct-7B-4bit as resident
    monkeypatch.setattr(
        "jaeger_models.mlx_discovery.list_resident_omlx_models",
        lambda **kwargs: [{"id": "Synthetic-Instruct-7B-4bit"}],
    )
    monkeypatch.setattr(
        "jaeger_models.mlx_discovery.list_omlx_models",
        lambda **kwargs: [
            {"id": "omlx:Synthetic-Instruct-7B-4bit", "size": 4096},
        ],
    )

    result = discover_local_mlx_models(
        base_url="http://127.0.0.1:8000",
        omlx_models_dir=omlx_dir,
        hf_cache_dir=hf_dir,
    )
    assert result.server_reachable is True
    assert len(result.models) == 2
    assert result.select_for_task("chat").model_id == "omlx:Synthetic-Instruct-7B-4bit"
    assert result.select_for_task("chat").resident is True
    assert result.select_for_task("vision").model_id == "mlx:mlx-community/Synthetic-Vision-VL-4B-4bit"
    assert "voice" in infer_mlx_capabilities("custom-speech-tts-8bit")


# ---------------------------------------------------------------------------
# Method 6: Keyed-provider usage & quota tracking enforcement
# ---------------------------------------------------------------------------


def test_every_builtin_keyed_provider_has_registered_usage_tracker() -> None:
    reg = build_default_usage_registry()
    missing = reg.validate_keyed_providers(PROVIDER_SPECS, OPTIONAL_PROVIDER_SPECS)
    assert missing == [], f"Untracked keyed providers: {missing}"


def test_untracked_keyed_provider_is_blocked_at_wiring_time() -> None:
    reg = ProviderUsageRegistry()
    # Register anthropic but intentionally omit openai
    reg.register("anthropic", tracker_id="ledger:anthropic")
    cfg = UnifiedProviderConfig(
        schema_version=1,
        providers={
            "openai": ProviderEntrySchema(
                id="openai",
                kind="cloud",
                base_url="https://api.openai.com/v1",
                api_key_env="OPENAI_API_KEY",
                requires_key=True,
                usage_tracker="ledger:openai",
                capabilities=("chat",),
            ),
        },
        task_chains={
            "chat": TaskFallbackChain(
                task_kind="chat",
                steps=(FallbackChainEntry(provider_id="openai", model_id="openai:gpt-5-mini"),),
            )
        },
    )
    with pytest.raises(UntrackedKeyedProviderError):
        TaskModelRouter(
            config=cfg,
            model_factory=lambda pid, mid: _ok_model(mid, "ok"),
            usage=reg,
        )


def test_usage_ledger_recording_and_quota_failover(tmp_path: Path) -> None:
    ledger = ModelUsageLedger(tmp_path / "usage.sqlite3")
    usage = build_default_usage_registry(
        ledger=ledger,
        quotas={
            "anthropic": ProviderQuotaPolicy(provider_id="anthropic", daily_token_limit=25),
        },
    )
    cfg = parse_provider_config(_sample_config_dict(), usage_registry=usage)
    now = [time.time()]

    router = TaskModelRouter(
        config=cfg,
        model_factory=lambda pid, mid: _ok_model(mid, f"ok:{pid}", prompt_tokens=20, completion_tokens=10),
        usage=usage,
        clock=lambda: now[0],
    )

    # First code call hits anthropic (30 tokens >= 25 limit) -> recorded in ledger and trips quota.
    r1 = router.complete([{"role": "user", "content": "1"}], task_kind="code")
    assert r1["content"] == "ok:anthropic"
    status = usage.quota_status("anthropic", now=now[0])
    assert status["tokens_today"] == 30
    assert status["quota_exceeded"] is True

    # Second code call automatically skips anthropic due to quota and routes to openai.
    r2 = router.complete([{"role": "user", "content": "2"}], task_kind="code")
    assert r2["content"] == "ok:openai"
    assert any(a.provider_id == "anthropic" and a.skipped_reason == "quota_exceeded" for a in router.last_attempts)

    # Verify SQLite ModelUsageLedger recorded both calls durably.
    summary = ledger.summarize(window_days=1.0)
    assert sum(m["calls"] for m in summary["models"]) == 2
