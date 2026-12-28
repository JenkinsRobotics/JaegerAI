"""Regression tests for Wave 3B: BUG-045, BUG-046, BUG-047, BUG-048.

Covers:
  - BUG-045 (F-022): Main-chat / canonical WS owner-message preemption ahead of
    queued background wakes (without dropping work), cross-session owner pop
    priority, and reactive-wake turn governor tier + pre_slice_guard yielding.
  - BUG-046: jaeger_events.live.bind in turn_runner + live.tool_call in
    _SseLoopMiddleware emitting tool.progress into SessionEventHub and
    translating cleanly to canonical WS ToolProgressPayload.
  - BUG-047: Canonical WS prompt.submit multitask_strategy ("enqueue",
    "interrupt", "reject") and 4001 validation on invalid strategies.
  - BUG-048: Canonical WS prompt.steer optional execution_generation targeting
    the active run while still fencing mismatched explicit generations.
"""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_events import live as live_events
from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.canonical_ws_helpers import translate_hub_event
from jaeger_gateway.contracts import CANONICAL_WS_PATH
from jaeger_gateway.contracts.events import ToolProgressPayload
from jaeger_gateway.coordinator import ACTIVE_RUN_CONTEXT, RunCoordinator
from jaeger_gateway.server import create_gateway_app
from jaeger_gateway.sse_middleware import _SseLoopMiddleware
from jaeger_gateway.store import GatewayStore
from jaeger_gateway.stream import SessionEventHub


async def _rpc(ws, req_id: str, method: str, params: dict[str, Any]) -> dict[str, Any]:
    await ws.send_json({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
    while True:
        msg = await ws.receive_json(timeout=5.0)
        if msg.get("id") == req_id:
            return msg


async def _wait_for_event(ws, event_name: str, *, timeout: float = 5.0) -> dict[str, Any]:
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        remaining = max(0.05, deadline - asyncio.get_running_loop().time())
        msg = await ws.receive_json(timeout=remaining)
        if msg.get("method") == "event" and msg.get("params", {}).get("event") == event_name:
            return msg


# ---------------------------------------------------------------------------
# BUG-045: Main-chat / WebSocket owner preemption over background wakes
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_bug045_owner_ws_submit_jumps_ahead_of_queued_background_wakes_without_dropping(tmp_path: Path):
    store = GatewayStore(tmp_path / "gw.sqlite3")
    hub = SessionEventHub()
    gate = threading.Event()
    first_started = threading.Event()
    order: list[str] = []

    def execute(sid: str, prompt: str, gen: int, _hub: SessionEventHub, _images=None) -> dict[str, Any]:
        order.append(prompt)
        if prompt == "initial_turn":
            first_started.set()
            gate.wait(timeout=5.0)
        return {"content": f"done:{prompt}", "verdict": "complete", "tool_calls": []}

    coordinator = RunCoordinator(store=store, hub=hub, executor=execute)
    app = create_gateway_app(
        store=store,
        coordinator=coordinator,
        hub=hub,
        auth=GatewayAuthPolicy(allow_loopback_unauthenticated=True),
    )
    try:
        async with TestClient(TestServer(app)) as client:
            async with client.ws_connect(CANONICAL_WS_PATH) as ws:
                await _wait_for_event(ws, "gateway.ready")
                sid = (await _rpc(ws, "c1", "session.create", {"title": "Preempt"}))["result"]["handle"]["session_id"]

                # 1. Start an active turn
                await _rpc(ws, "p0", "prompt.submit", {"session_id": sid, "input_id": "in_0", "prompt": "initial_turn"})
                assert await asyncio.to_thread(first_started.wait, 3.0)

                # 2. Enqueue two background wakes (system_wake=True)
                _r1, f_w1, _ = coordinator.submit_with_receipt(sid, "bg_wake_1", system_wake=True)
                _r2, f_w2, _ = coordinator.submit_with_receipt(sid, "bg_wake_2", system_wake=True)
                assert coordinator.has_queued_owner_run(sid) is False

                # 3. Owner submits over canonical WS while wakes are queued
                adm = await _rpc(ws, "p_owner", "prompt.submit", {"session_id": sid, "input_id": "in_owner", "prompt": "owner_msg"})
                assert adm["result"]["admitted"] is True
                assert adm["result"]["queued"] is True
                assert adm["result"]["queue_position"] == 1
                assert coordinator.has_queued_owner_run(sid) is True

                # 4. Release initial turn and verify owner runs BEFORE both wakes, with zero wakes dropped
                gate.set()
                res_w1 = await asyncio.to_thread(f_w1.result, 5.0)
                res_w2 = await asyncio.to_thread(f_w2.result, 5.0)
                assert res_w1["verdict"] == "complete"
                assert res_w2["verdict"] == "complete"
                assert order == ["initial_turn", "owner_msg", "bg_wake_1", "bg_wake_2"]
    finally:
        gate.set()
        coordinator.close()


def test_bug045_cross_session_pop_prefers_owner_over_background_wake(tmp_path: Path):
    store = GatewayStore(tmp_path / "gw.sqlite3")
    hub = SessionEventHub()
    sid_bg = store.create_session(title="BG")["session_id"]
    sid_owner = store.create_session(title="Owner")["session_id"]
    coordinator = RunCoordinator(
        store=store,
        hub=hub,
        executor=lambda s, p, g, h, i=None: {"content": p, "verdict": "complete", "tool_calls": []},
    )
    try:
        # Hold the doorbell lock while populating both queues so _loop cannot pop between submits
        with coordinator._doorbell:
            from collections import deque
            from concurrent.futures import Future
            from jaeger_gateway.coordinator import _QueuedRun

            coordinator._queues[sid_bg] = deque([
                _QueuedRun(session_id=sid_bg, request_id="r_bg", prompt="wake", future=Future(), system_wake=True)
            ])
            coordinator._queues[sid_owner] = deque([
                _QueuedRun(session_id=sid_owner, request_id="r_own", prompt="owner", future=Future(), system_wake=False)
            ])
            first = coordinator._pop_next_ready()
            second = coordinator._pop_next_ready()
        assert first is not None and first.request_id == "r_own"
        assert second is not None and second.request_id == "r_bg"
    finally:
        coordinator.close()


def test_bug045_turn_runner_reactive_wake_does_not_claim_owner_work_and_yields_slice(tmp_path: Path, monkeypatch):
    from jaeger_gateway.runtime_modules import turn_runner as tr
    from jaeger_orchestration import PriorityTier

    gov_calls: list[tuple[str, Any]] = []
    captured_guard: list[Any] = []
    queued_owner = {"flag": False}

    class FakeGovernor:
        def begin_owner_work(self, reason: str = "") -> None:
            gov_calls.append(("begin_owner_work", reason))

        def end_owner_work(self) -> None:
            gov_calls.append(("end_owner_work", None))

        def snapshot(self) -> dict[str, Any]:
            return {"estop_active": False}

        def acquire_heavy_model(self, model_id, *, tier, owner_tag, estimated_gb, backend):
            gov_calls.append(("acquire_heavy_model", tier))
            return True, "ok"

        def release_heavy_model(self, model_id) -> None:
            gov_calls.append(("release_heavy_model", model_id))

    class FakeLoop:
        def select_history(self, _prompt, _it):
            return []

        def run_turn(self, *args, **kwargs):
            captured_guard.append(kwargs["pre_slice_guard"])
            return {"content": "wake ok", "verdict": "complete", "tool_calls": []}

    store = GatewayStore(tmp_path / "gw.sqlite3")
    hub = SessionEventHub()
    sid = store.create_session(title="Wake")["session_id"]

    rt = SimpleNamespace(
        store=store,
        governor=FakeGovernor(),
        coordinator=SimpleNamespace(
            get_active_mailbox=lambda _sid: None,
            has_queued_owner_run=lambda _sid: queued_owner["flag"],
        ),
        routing=SimpleNamespace(load=lambda: SimpleNamespace(primary="cloud-m", fallback="", reasoning_effort="medium")),
        global_bus=SimpleNamespace(publish=lambda *a, **k: None),
        learning=SimpleNamespace(list_goals=lambda **k: []),
        identity=SimpleNamespace(owner_model=SimpleNamespace(observe=lambda *a, **k: None, chat_context=lambda: ""), get=lambda: tr.IdentityProfile()),
        tool_workspace=tmp_path,
        state_dir=tmp_path,
        _turn_diffs={},
        checkpoint_manager=SimpleNamespace(new_turn=lambda: None),
        shadow_checkpoints=None,
        reliability=None,
        events=None,
        authorized_grants=SimpleNamespace(match_direct_task=lambda *a, **k: None, get_settings=lambda: {}),
        delegator=SimpleNamespace(summary_block=lambda *a, **k: ''),
        assignments=None,
        board_dispatcher=None,
        nudges=SimpleNamespace(consume_hint=lambda _s: ''),
        _chat_goal=lambda *a, **k: None,
        policy=SimpleNamespace(is_offline_mode=lambda: False),
        memory=None,
        session_mode=lambda _sid: "agent",
    )

    monkeypatch.setattr(tr, "resolve_dispatch_session_id", lambda _s: "other_sid")
    monkeypatch.setattr(tr, "resolve_run_character_and_agent", lambda *a, **k: (None, None))
    monkeypatch.setattr(tr, "resolve_chat_turn_model", lambda *a, **k: (SimpleNamespace(model_id="mlx/local-test", name="local-test"), "default", True))
    monkeypatch.setattr(tr, "guard_with_preflight", lambda _rt, m, **k: m)
    monkeypatch.setattr(tr, "infer_local_model_backend", lambda _m: "mlx")
    monkeypatch.setattr(tr, "estimate_local_model_gb", lambda *a, **k: 4.0)
    monkeypatch.setattr(tr, "collect_hysteresis_history", lambda *a, **k: ([], ""))
    monkeypatch.setattr(tr, "AgentLoop", lambda *a, **k: FakeLoop())
    monkeypatch.setattr(tr, "workspace_for_session", lambda *a, **k: tmp_path)
    monkeypatch.setattr(tr, "tools_for_workspace", lambda *a, **k: SimpleNamespace(list_tools=lambda: [], is_read_only=lambda _n: True))
    monkeypatch.setattr(tr, "memory_snapshot_block", lambda *a, **k: "")
    monkeypatch.setattr(tr, "live_runtime_truth_block", lambda *a, **k: "")
    monkeypatch.setattr(tr, "authorized_mode_prompt_note", lambda *a, **k: "")
    monkeypatch.setattr(tr, "awareness_brief", lambda *a, **k: "")
    monkeypatch.setattr(tr, "get_effective_session_mode", lambda *a, **k: tr.AgentMode.AGENT)
    monkeypatch.setattr(tr, "resolve_turn_toolset_and_context", lambda *a, **k: (SimpleNamespace(active_tools=(), deferred_tools=(), selected_tools=[], domain="general", domains=("general",), selected_domains=("general",), prompt_note=""), "", None))
    monkeypatch.setattr(tr, "load_shell_hooks", lambda *a, **k: [])
    monkeypatch.setattr(tr, "turn_budget_profile", lambda *a, **k: {"max_steps": 4, "extra_slices": 1, "max_tool_calls": 4, "max_read_stall": 2, "max_mutating_calls_per_step": 2})
    monkeypatch.setattr(tr, "settle_turn_execution", lambda *a, **k: k["result"])

    tok = ACTIVE_RUN_CONTEXT.set({"session_id": sid, "reactive_wake": True, "owner_authenticated": False})
    try:
        res = tr.execute_turn(rt, sid, "background wake", 1, hub, [])
    finally:
        ACTIVE_RUN_CONTEXT.reset(tok)

    assert res["verdict"] == "complete"
    assert ("begin_owner_work", f"session:{sid}") not in gov_calls
    assert ("end_owner_work", None) not in gov_calls
    assert ("acquire_heavy_model", PriorityTier.IDLE_LIFE) in gov_calls
    assert len(captured_guard) == 1
    assert captured_guard[0]() is False
    queued_owner["flag"] = True
    assert captured_guard[0]() is True


# ---------------------------------------------------------------------------
# BUG-046: tool.progress via jaeger_events.live.bind + live.tool_call
# ---------------------------------------------------------------------------

def test_bug046_sse_middleware_and_live_bind_emit_and_translate_tool_progress(tmp_path: Path):
    store = GatewayStore(tmp_path / "gw.sqlite3")
    hub = SessionEventHub()
    sid = store.create_session(title="Progress")["session_id"]
    gen = hub.open_generation(sid, request_id="req_prog")

    mw = _SseLoopMiddleware(sid, gen, hub)
    ctx = SimpleNamespace(step=1)

    def fake_tool(name: str, args: dict[str, Any]) -> Any:
        live_events.progress("scanning workspace", fraction=0.5)
        return SimpleNamespace(ok=True, output="done", error=None, metadata={})

    with live_events.bind(lambda ev, data: hub.publish(sid, ev, dict(data), generation=gen)):
        res = mw.on_tool_call(ctx, "search_files", {"pattern": "foo"}, fake_tool)

    assert res.ok is True
    assert live_events.active() is False
    assert live_events.current_tool_call() is None

    events = hub.replay_after(sid, 0)
    names = [e["event"] for e in events]
    assert names == ["tool.started", "tool.progress", "tool.completed"]

    started_call_id = events[0]["payload"]["call_id"]
    prog_rec = events[1]
    assert prog_rec["payload"]["call_id"] == started_call_id
    assert prog_rec["payload"]["message"] == "scanning workspace"
    assert prog_rec["payload"]["fraction"] == 0.5
    assert prog_rec["generation"] == gen

    translated = translate_hub_event(prog_rec)
    assert translated is not None
    ev_name, payload, ev_gen = translated
    assert ev_name == "tool.progress"
    assert ev_gen == gen
    validated = ToolProgressPayload.model_validate(payload)
    assert validated.call_id == started_call_id
    assert validated.message == "scanning workspace"
    assert validated.fraction == 0.5


def test_bug046_turn_runner_binds_live_events_during_loop_run_turn(tmp_path: Path, monkeypatch):
    from jaeger_gateway.runtime_modules import turn_runner as tr

    class ProgressLoop:
        def select_history(self, _prompt, _it):
            return []

        def run_turn(self, *args, **kwargs):
            assert live_events.active() is True
            with live_events.tool_call("tc_live1"):
                live_events.progress("halfway", fraction=0.5)
            return {"content": "ok", "verdict": "complete", "tool_calls": []}

    store = GatewayStore(tmp_path / "gw.sqlite3")
    hub = SessionEventHub()
    sid = store.create_session(title="LiveBind")["session_id"]
    gen = hub.open_generation(sid, request_id="req_live")

    rt = SimpleNamespace(
        store=store,
        governor=SimpleNamespace(
            begin_owner_work=lambda **_k: None,
            end_owner_work=lambda: None,
            snapshot=lambda: {"estop_active": False},
        ),
        coordinator=SimpleNamespace(
            get_active_mailbox=lambda _sid: None,
            has_queued_owner_run=lambda _sid: False,
        ),
        routing=SimpleNamespace(load=lambda: SimpleNamespace(primary="cloud-m", fallback="", reasoning_effort="medium")),
        global_bus=SimpleNamespace(publish=lambda *a, **k: None),
        learning=SimpleNamespace(list_goals=lambda **k: []),
        identity=SimpleNamespace(owner_model=SimpleNamespace(observe=lambda *a, **k: None, chat_context=lambda: ""), get=lambda: tr.IdentityProfile()),
        tool_workspace=tmp_path,
        state_dir=tmp_path,
        _turn_diffs={},
        checkpoint_manager=SimpleNamespace(new_turn=lambda: None),
        shadow_checkpoints=None,
        reliability=None,
        events=None,
        authorized_grants=SimpleNamespace(match_direct_task=lambda *a, **k: None, get_settings=lambda: {}),
        delegator=SimpleNamespace(summary_block=lambda *a, **k: ''),
        assignments=None,
        board_dispatcher=None,
        nudges=SimpleNamespace(consume_hint=lambda _s: ''),
        _chat_goal=lambda *a, **k: None,
        policy=SimpleNamespace(is_offline_mode=lambda: False),
        memory=None,
        session_mode=lambda _sid: "agent",
    )

    monkeypatch.setattr(tr, "resolve_dispatch_session_id", lambda _s: "other_sid")
    monkeypatch.setattr(tr, "resolve_run_character_and_agent", lambda *a, **k: (None, None))
    monkeypatch.setattr(tr, "resolve_chat_turn_model", lambda *a, **k: (SimpleNamespace(model_id="cloud/test", name="test"), "default", True))
    monkeypatch.setattr(tr, "guard_with_preflight", lambda _rt, m, **k: m)
    monkeypatch.setattr(tr, "infer_local_model_backend", lambda _m: None)
    monkeypatch.setattr(tr, "collect_hysteresis_history", lambda *a, **k: ([], ""))
    monkeypatch.setattr(tr, "AgentLoop", lambda *a, **k: ProgressLoop())
    monkeypatch.setattr(tr, "workspace_for_session", lambda *a, **k: tmp_path)
    monkeypatch.setattr(tr, "tools_for_workspace", lambda *a, **k: SimpleNamespace(list_tools=lambda: [], is_read_only=lambda _n: True))
    monkeypatch.setattr(tr, "memory_snapshot_block", lambda *a, **k: "")
    monkeypatch.setattr(tr, "live_runtime_truth_block", lambda *a, **k: "")
    monkeypatch.setattr(tr, "authorized_mode_prompt_note", lambda *a, **k: "")
    monkeypatch.setattr(tr, "awareness_brief", lambda *a, **k: "")
    monkeypatch.setattr(tr, "get_effective_session_mode", lambda *a, **k: tr.AgentMode.AGENT)
    monkeypatch.setattr(tr, "resolve_turn_toolset_and_context", lambda *a, **k: (SimpleNamespace(active_tools=(), deferred_tools=(), selected_tools=[], domain="general", domains=("general",), selected_domains=("general",), prompt_note=""), "", None))
    monkeypatch.setattr(tr, "load_shell_hooks", lambda *a, **k: [])
    monkeypatch.setattr(tr, "turn_budget_profile", lambda *a, **k: {"max_steps": 4, "extra_slices": 1, "max_tool_calls": 4, "max_read_stall": 2, "max_mutating_calls_per_step": 2})
    monkeypatch.setattr(tr, "settle_turn_execution", lambda *a, **k: k["result"])

    res = tr.execute_turn(rt, sid, "run tool", gen, hub, [])
    assert res["verdict"] == "complete"
    assert live_events.active() is False
    prog = [e for e in hub.replay_after(sid, 0) if e["event"] == "tool.progress"]
    assert len(prog) == 1
    assert prog[0]["payload"]["call_id"] == "tc_live1"
    assert prog[0]["payload"]["message"] == "halfway"
    assert prog[0]["payload"]["fraction"] == 0.5
    assert prog[0]["generation"] == gen


# ---------------------------------------------------------------------------
# BUG-047: Canonical WS prompt.submit multitask_strategy (reject / interrupt)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_bug047_canonical_ws_multitask_strategy_reject_interrupt_and_validation(tmp_path: Path):
    store = GatewayStore(tmp_path / "gw.sqlite3")
    hub = SessionEventHub()
    started = threading.Event()
    aborted = threading.Event()
    coordinator_ref: list[RunCoordinator] = []

    def execute(sid: str, prompt: str, gen: int, _hub: SessionEventHub, _images=None) -> dict[str, Any]:
        if prompt == "slow_turn":
            started.set()
            mb = coordinator_ref[0].get_active_mailbox(sid)
            assert mb is not None
            if mb.abort_event.wait(timeout=5.0):
                aborted.set()
                return {"content": "", "verdict": "cancelled", "tool_calls": []}
        return {"content": f"reply:{prompt}", "verdict": "complete", "tool_calls": []}

    coordinator = RunCoordinator(store=store, hub=hub, executor=execute)
    coordinator_ref.append(coordinator)
    app = create_gateway_app(
        store=store,
        coordinator=coordinator,
        hub=hub,
        auth=GatewayAuthPolicy(allow_loopback_unauthenticated=True),
    )
    try:
        async with TestClient(TestServer(app)) as client:
            async with client.ws_connect(CANONICAL_WS_PATH) as ws:
                await _wait_for_event(ws, "gateway.ready")
                sid = (await _rpc(ws, "c1", "session.create", {"title": "Strategy"}))["result"]["handle"]["session_id"]

                # Invalid strategy rejected with contract validation error 4001
                bad = await _rpc(ws, "p_bad", "prompt.submit", {
                    "session_id": sid, "input_id": "in_bad", "prompt": "x", "multitask_strategy": "bogus",
                })
                assert bad["error"]["code"] == 4001

                # Start slow turn
                await _rpc(ws, "p1", "prompt.submit", {"session_id": sid, "input_id": "in_slow", "prompt": "slow_turn"})
                assert await asyncio.to_thread(started.wait, 3.0)

                # multitask_strategy="reject" refuses while busy
                rej = await _rpc(ws, "p_rej", "prompt.submit", {
                    "session_id": sid, "input_id": "in_rej", "prompt": "nope", "multitask_strategy": "reject",
                })
                assert rej["result"]["admitted"] is False
                assert rej["result"]["refusal_reason"]

                # Enqueue a turn behind slow_turn
                enq = await _rpc(ws, "p_enq", "prompt.submit", {
                    "session_id": sid, "input_id": "in_enq", "prompt": "will_be_superseded", "multitask_strategy": "enqueue",
                })
                assert enq["result"]["admitted"] is True
                assert enq["result"]["queued"] is True

                # multitask_strategy="interrupt" aborts slow_turn, supersedes enqueued turn, and runs new turn
                intr = await _rpc(ws, "p_intr", "prompt.submit", {
                    "session_id": sid, "input_id": "in_intr", "prompt": "barge_in", "multitask_strategy": "interrupt",
                })
                assert intr["result"]["admitted"] is True
                assert await asyncio.to_thread(aborted.wait, 3.0)

                # Wait for barge_in completion
                deadline = asyncio.get_running_loop().time() + 5.0
                got_barge = False
                while asyncio.get_running_loop().time() < deadline:
                    ev = await _wait_for_event(ws, "message.complete", timeout=5.0)
                    if ev["params"]["payload"]["content"] == "reply:barge_in":
                        got_barge = True
                        break
                assert got_barge is True
                assert store.get_request("in_enq")["status"] == "interrupted"
    finally:
        coordinator.close()


# ---------------------------------------------------------------------------
# BUG-048: Canonical WS prompt.steer optional execution_generation
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_bug048_canonical_ws_prompt_steer_optional_generation_and_stale_fence(tmp_path: Path):
    store = GatewayStore(tmp_path / "gw.sqlite3")
    hub = SessionEventHub()
    started = threading.Event()
    steered_texts: list[str] = []
    release = threading.Event()
    coordinator_ref: list[RunCoordinator] = []

    def execute(sid: str, prompt: str, gen: int, _hub: SessionEventHub, _images=None) -> dict[str, Any]:
        started.set()
        mb = coordinator_ref[0].get_active_mailbox(sid)
        assert mb is not None
        release.wait(timeout=5.0)
        for mail in mb.drain():
            steered_texts.append(mail.content)
        return {"content": "done", "verdict": "complete", "tool_calls": []}

    coordinator = RunCoordinator(store=store, hub=hub, executor=execute)
    coordinator_ref.append(coordinator)
    app = create_gateway_app(
        store=store,
        coordinator=coordinator,
        hub=hub,
        auth=GatewayAuthPolicy(allow_loopback_unauthenticated=True),
    )
    try:
        async with TestClient(TestServer(app)) as client:
            async with client.ws_connect(CANONICAL_WS_PATH) as ws:
                await _wait_for_event(ws, "gateway.ready")
                sid = (await _rpc(ws, "c1", "session.create", {"title": "Steer"}))["result"]["handle"]["session_id"]

                # Idle session without execution_generation -> no_active_run
                idle = await _rpc(ws, "st_idle", "prompt.steer", {"session_id": sid, "text": "too early"})
                assert idle["result"]["ok"] is False
                assert idle["result"]["execution_generation"] == 0
                assert idle["result"]["detail"] == "no_active_run"

                # Start active turn
                await _rpc(ws, "p1", "prompt.submit", {"session_id": sid, "input_id": "in_s1", "prompt": "work"})
                assert await asyncio.to_thread(started.wait, 3.0)
                active_gen = coordinator.active_generation(sid)
                assert active_gen >= 1

                # Explicit stale generation is STILL rejected
                stale = await _rpc(ws, "st_stale", "prompt.steer", {
                    "session_id": sid, "execution_generation": active_gen + 99, "text": "wrong gen",
                })
                assert stale["result"]["ok"] is False
                assert "stale_generation" in stale["result"]["detail"]

                # Omitting execution_generation targets the active generation and delivers steer
                ok_omit = await _rpc(ws, "st_omit", "prompt.steer", {"session_id": sid, "text": "pivot now"})
                assert ok_omit["result"]["ok"] is True
                assert ok_omit["result"]["execution_generation"] == active_gen

                release.set()
                complete = await _wait_for_event(ws, "message.complete")
                assert complete["params"]["payload"]["content"] == "done"
                assert steered_texts == ["pivot now"]
    finally:
        release.set()
        coordinator.close()

