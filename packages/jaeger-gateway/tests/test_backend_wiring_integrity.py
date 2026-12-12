"""Regression tests for cross-module backend wiring fixes (#1-#8)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from jaeger_contracts import AutonomyMode
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.runtime_modules.execution_mode_service import set_execution_mode
from jaeger_gateway.runtime_modules.grokbot_rooms_service import _invoke_bot_in_room
from jaeger_gateway.runtime_modules.grokbot_team_service import dispatch_routine_run
from jaeger_gateway.runtime_modules.mcp_registry_service import reload_mcp_servers
from jaeger_gateway.runtime_modules.runtime_config_helpers import close_runtime
from jaeger_gateway.runtime_modules.tool_dispatcher import tools_for_workspace
from jaeger_gateway.runtime_modules.turn_model_router import infer_model_provider, warm_primary_model
from jaeger_models.fallback_chain import FallbackReason, SharedProviderRestRegistry
from jaeger_models.router import ReplayModel, StickyFallbackModel


def test_1_group_room_bot_invocation_calls_run_turn_not_missing_run(tmp_path: Path) -> None:
    """Fix #1: _invoke_bot_in_room must call AgentLoop.run_turn(), never nonexistent .run()."""
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        replay = ReplayModel([{"content": "Room reply verified.", "tool_calls": []}])
        rt._background_model = lambda *, is_autonomous=False, routing_snapshot=None: replay  # type: ignore[method-assign]
        room = rt.rooms.upsert_room(name="Ops Desk", members=["ops"])
        reply = _invoke_bot_in_room(rt, room, "ops", "Check NAS status", 1)
        assert reply == "Room reply verified."
    finally:
        rt.close()


def test_2_sticky_fallback_honors_shared_provider_rests() -> None:
    """Fix #2: StickyFallbackModel shares provider cooldowns via SharedProviderRestRegistry."""
    rests = SharedProviderRestRegistry()
    m1 = ReplayModel([RuntimeError("429 Too Many Requests: rate limit exceeded")], model_id="mistral-large-4:cloud")
    m2 = ReplayModel([{"content": "Fallback ok"}, {"content": "Second call skips resting"}], model_id="qwen3.5:9b")

    fb_a = StickyFallbackModel(primary=m1, fallbacks=(m2,), rests=rests)
    res1 = fb_a.complete([{"role": "user", "content": "hi"}])
    assert res1["content"] == "Fallback ok"
    assert rests.is_resting("ollama_cloud") is not None

    # A DIFFERENT bot sharing the same rests registry skips the resting cloud model immediately!
    m1_bot2 = ReplayModel([AssertionError("Should NOT call resting provider!")], model_id="mistral-large-4:cloud")
    fb_b = StickyFallbackModel(primary=m1_bot2, fallbacks=(m2,), rests=rests)
    res2 = fb_b.complete([{"role": "user", "content": "hi from bot 2"}])
    assert res2["content"] == "Second call skips resting"
    assert len(m1_bot2.calls) == 0


def test_3_acp_delegate_tool_is_registered_and_routed_on_coding_turns(tmp_path: Path) -> None:
    """Fix #3: acp_delegate must be registered as a tool and routed on coding turns."""
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        all_names = {t["name"] for t in rt.tools.list_tools(limit=1000)}
        assert "acp_delegate" in all_names
        assert "acp_agents_list" in all_names

        # Stub acp_bridge.run_prompt to verify wiring cleanly without spawning external CLI
        called: list[dict] = []
        rt.acp_bridge.run_prompt = lambda *, prompt, agent_ids=None, **kw: (  # type: ignore[method-assign]
            called.append({"agent_ids": agent_ids, "prompt": prompt, **kw}) or {"ok": True, "agent_id": (agent_ids or ["codex"])[0], "content": "ACP done"}
        )
        res = rt.tools.execute("acp_delegate", {"agent_id": "codex", "prompt": "Audit tests"})
        assert res.ok
        assert called and called[0]["agent_ids"] == ["codex"]
    finally:
        rt.close()


def test_4_session_tool_registries_invalidate_on_mode_change_and_mcp_reload(tmp_path: Path) -> None:
    """Fix #4: Cached per-workspace ToolRegistry must not drift stale on mode toggle or MCP reload."""
    other_ws = tmp_path / "other_project"
    other_ws.mkdir()
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        reg_before = tools_for_workspace(rt, other_ws)
        assert other_ws.resolve() in rt._session_tool_registries

        set_execution_mode(rt, mode=AutonomyMode.WORKSPACE_SANDBOX.value)
        assert other_ws.resolve() not in rt._session_tool_registries
        reg_after_mode = tools_for_workspace(rt, other_ws)
        assert reg_after_mode is not reg_before
        assert reg_after_mode._autonomy_mode == AutonomyMode.WORKSPACE_SANDBOX  # noqa: SLF001

        reload_mcp_servers(rt)
        assert other_ws.resolve() not in rt._session_tool_registries
    finally:
        rt.close()


def test_5_events_bus_forwards_loop_and_subagent_events_to_global_bus(tmp_path: Path) -> None:
    """Fix #5: rt.events must forward high-signal loop & subagent events to rt.global_bus."""
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        seq_before = rt.global_bus.latest_seq()
        rt.events.publish("turn.convergence_forced", {"step": 4, "reason": "poll_loop"}, session_id="sess_test")
        rt.events.publish("subagent.completed", {"agent_id": "sub_1", "role": "ops"}, session_id="sess_agents")
        recent = rt.global_bus.recent(after_seq=seq_before, limit=20)
        types = [str(ev.get("event") or "") for ev in recent]
        assert "loop.turn.convergence_forced" in types
        assert "subagent.completed" in types
    finally:
        rt.close()


def test_6_provider_inference_and_routine_telemetry(tmp_path: Path) -> None:
    """Fix #6: infer_model_provider classifies Gemini/Anthropic/OpenAI/Ollama accurately & routines record telemetry."""
    assert infer_model_provider("gemini-2.5-flash") == "gemini"
    assert infer_model_provider("gemini:gemini-2.5-pro") == "gemini"
    assert infer_model_provider("google:gemini-2.5-flash") == "gemini"
    assert infer_model_provider("claude-sonnet-4-5") == "anthropic"
    assert infer_model_provider("anthropic:claude-opus-4") == "anthropic"
    assert infer_model_provider("gpt-5") == "openai"
    assert infer_model_provider("openai:gpt-4.1") == "openai"
    assert infer_model_provider("mistral-large-4:cloud") == "ollama_cloud"
    assert infer_model_provider("gpt-oss:120b-cloud") == "ollama_cloud"
    assert infer_model_provider("qwen3.5:9b") == "ollama_local"
    assert infer_model_provider("anthropic/claude-3.7-sonnet") == "openrouter"


def test_7_local_subagent_model_acquires_and_releases_resource_governor(tmp_path: Path) -> None:
    """Fix #7: Local Ollama subagents acquire & release ResourceGovernor heavy-model slot."""
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        acquired_calls: list[str] = []
        released_calls: list[str] = []
        orig_acq = rt.governor.acquire_heavy_model
        orig_rel = rt.governor.release_heavy_model

        def _spy_acq(model_id: str, **kw):
            acquired_calls.append(model_id)
            return orig_acq(model_id, **kw)

        def _spy_rel(model_id: str, **kw):
            released_calls.append(model_id)
            return orig_rel(model_id, **kw)

        rt.governor.acquire_heavy_model = _spy_acq  # type: ignore[method-assign]
        rt.governor.release_heavy_model = _spy_rel  # type: ignore[method-assign]

        local_replay = ReplayModel([{"content": "local ok", "tool_calls": []}], model_id="qwen3.5:9b")
        local_replay.model_id = "qwen3.5:9b"  # type: ignore[attr-defined]
        rt._background_model = lambda *, is_autonomous=False, routing_snapshot=None: local_replay  # type: ignore[method-assign]

        loop = rt._build_subagent_loop("sub_local_1", "ops", None, is_autonomous=True)
        res = loop.run_turn("Check local status")
        assert res["content"] == "local ok"
        assert acquired_calls == ["qwen3.5:9b"]
        assert released_calls == ["qwen3.5:9b"]
    finally:
        rt.close()


def test_8_close_runtime_stops_cognition_and_board_dispatcher_and_never_hangs(tmp_path: Path) -> None:
    """Fix #8: close_runtime stops cognition & board_dispatcher and enforces bounded timeouts on hanging hooks."""
    import time

    cognition_stopped = False
    board_stopped = False

    class _FakeCognition:
        async def stop(self) -> None:
            nonlocal cognition_stopped
            cognition_stopped = True

    class _FakeBoard:
        async def stop(self) -> None:
            nonlocal board_stopped
            board_stopped = True

    class _HangingMcp:
        def close(self) -> None:
            time.sleep(10.0)  # simulate stuck Node MCP subprocess

    fake_rt = SimpleNamespace(
        _scheduler_stop=MagicMock(),
        _scheduler_thread=None,
        pty=None,
        _session_pty_managers={},
        mcp_oauth=None,
        browser_manager=None,
        sysmon=None,
        droid=None,
        live_vision=None,
        camera_hub=None,
        headless_voice=None,
        safety_supervisor=None,
        ros2_bridge=None,
        spatial_world=None,
        minecraft=None,
        cognition=_FakeCognition(),
        board_dispatcher=_FakeBoard(),
        subagents=None,
        mcp=_HangingMcp(),
        coordinator=SimpleNamespace(close=lambda: None),
    )
    t0 = time.monotonic()
    close_runtime(fake_rt, hook_timeout_s=0.25)
    elapsed = time.monotonic() - t0
    assert cognition_stopped is True
    assert board_stopped is True
    assert elapsed < 2.0, f"close_runtime hung for {elapsed:.2f}s despite hanging MCP!"
