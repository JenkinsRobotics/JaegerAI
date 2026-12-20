"""Gateway integration tests for 4-tier capability routing across turn router, OpenAI API, and bot overrides."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import ModularGatewayRuntime
from jaeger_gateway.client_controls import ClientControls
from jaeger_gateway.runtime_modules.subagent_loop_builder import _worker_model
from jaeger_gateway.runtime_modules.turn_model_router import resolve_model_or_tier, resolve_turn_model
from jaeger_models import HybridRoutingConfig, ReplayModel, SharedProviderRestRegistry, StickyFallbackModel


def _set_routing(rt: ModularGatewayRuntime, cfg: HybridRoutingConfig) -> None:
    import json
    rt.routing.path.parent.mkdir(parents=True, exist_ok=True)
    rt.routing.path.write_text(json.dumps(cfg.to_dict()), encoding="utf-8")


def test_resolve_turn_model_tiers_and_private_fail_closed(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    _set_routing(rt, 
        HybridRoutingConfig(
            primary="ollama:qwen3:14b",
            background="ollama:qwen3:4b",
            coding_model="ollama:qwen3-coder:30b",
            fallback="ollama:qwen3:8b",
            jev_local_model="ollama:qwen3:4b",
        )
    )
    try:
        mod_lr, route_lr = resolve_turn_model(rt, "check status", is_autonomous=True)
        assert route_lr == "tier:local-routine"
        assert getattr(mod_lr, "model_id", mod_lr.name) == "qwen3:4b"

        mod_dc, route_dc = resolve_turn_model(rt, "anything", capability_tier="deep_coding")
        assert route_dc == "tier:deep-coding"
        assert getattr(mod_dc, "model_id", mod_dc.name) == "qwen3-coder:30b"

        mod_po, route_po = resolve_turn_model(rt, "tax return", sensitive=True)
        assert route_po == "tier:private-only"
        assert getattr(mod_po, "model_id", mod_po.name) == "qwen3:4b"

        _set_routing(rt, 
            HybridRoutingConfig(
                primary="openai:gpt-5",
                background="openai:gpt-5-mini",
                fallback="",
                jev_local_model="",
            )
        )
        with pytest.raises(PermissionError):
            resolve_turn_model(rt, "secret", capability_tier="private-only")
    finally:
        rt.close()


def test_bot_model_override_resolves_tier_and_wires_rest_registry(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    _set_routing(rt, 
        HybridRoutingConfig(
            primary="ollama:qwen3:14b",
            background="ollama:qwen3:4b",
            fallback="ollama:qwen3:8b",
        )
    )
    try:
        bot_tier = SimpleNamespace(bot_id="b1", model_override="local-routine")
        worker_mod = _worker_model(rt, "child-1", bot_tier, None, admitted=False, is_autonomous=False)
        inner = getattr(worker_mod, "_inner", worker_mod)
        assert getattr(inner, "model_id", inner.name) == "qwen3:4b"

        mod_cloud, route_tag = resolve_model_or_tier(rt, "ollama_cloud:qwen3:cloud", allow_fallback=True)
        assert route_tag == "override"
        assert isinstance(mod_cloud, StickyFallbackModel)
        assert isinstance(mod_cloud.rests, SharedProviderRestRegistry)
    finally:
        rt.close()


def test_client_controls_parses_capability_tier() -> None:
    cc = ClientControls.parse({"capability_tier": "deep_coding"})
    assert cc.capability_tier == "deep-coding"
    with pytest.raises(ValueError, match="Unknown capability_tier"):
        ClientControls.parse({"capability_tier": "not-a-tier"})


@pytest.mark.asyncio
async def test_openai_routes_pass_capability_tier_to_coordinator(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    rt.model = ReplayModel(
        [
            {"content": "ok chat"},
            {"content": "ok resp"},
            {"content": "ok run"},
        ],
        model_id="local/test",
    )
    seen_controls: list[dict | None] = []
    orig_submit = rt.coordinator.submit

    def spy_submit(*args, **kwargs):
        seen_controls.append(kwargs.get("client_controls"))
        return orig_submit(*args, **kwargs)

    rt.coordinator.submit = spy_submit  # type: ignore[method-assign]
    _set_routing(rt, 
        HybridRoutingConfig(
            primary="local/test",
            background="local/test",
            coding_model="local/test",
            fallback="local/test",
            jev_local_model="local/test",
        )
    )
    try:
        app = rt.build_app(serve_ui=False)
        async with TestClient(TestServer(app)) as client:
            r1 = await client.post(
                "/v1/chat/completions",
                json={"model": "local_routine", "messages": [{"role": "user", "content": "hi"}]},
            )
            assert r1.status == 200
            r2 = await client.post(
                "/v1/responses",
                json={"model": "deep-coding", "input": "hi"},
            )
            assert r2.status == 200
            r3 = await client.post(
                "/v1/runs",
                json={"model": "private-only", "prompt": "hi", "wait": True},
            )
            assert r3.status == 200

        assert seen_controls[0] == {"capability_tier": "local-routine"}
        assert seen_controls[1] == {"capability_tier": "deep-coding"}
        assert seen_controls[2] == {"capability_tier": "private-only"}
    finally:
        rt.close()


def test_bot_model_override_goes_through_preflight_gate(tmp_path: Path) -> None:
    from jaeger_models import PreflightGuardedModel
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    _set_routing(
        rt,
        HybridRoutingConfig(
            primary="openai:gpt-5",
            fallback="ollama:qwen3:8b",
            daily_cloud_budget_usd=1.0,
        ),
    )
    rt.model_ledger.record_call(
        model_id="openai:gpt-5",
        provider="openai",
        prompt_tokens=1000,
        completion_tokens=500,
        estimated_cost_usd=2.50,
        http_status=200,
    )
    try:
        bot = SimpleNamespace(bot_id="cloud-bot", model_override="openai:gpt-5")
        worker_mod = _worker_model(rt, "child-preflight", bot, None, admitted=False, is_autonomous=False)
        assert isinstance(worker_mod, PreflightGuardedModel)
        dec = rt.preflight_gate.evaluate("openai:gpt-5")
        assert dec.action == "force_local"
        assert dec.blocked_by == "budget_cap"
        assert dec.effective_model == "ollama:qwen3:8b"
    finally:
        rt.close()
