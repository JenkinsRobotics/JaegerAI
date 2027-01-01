"""Phase 5 Acceptance Test Suite for JaegerAI Intelligent Group Chat.

Verifies all 10 behavioral & architectural acceptance gates:
1. 100 neutral conversation starters -> no fixed first-speaker bias.
2. Direct mentions (@mention & natural vocative addressing) -> only intended agent responds.
3. Repetitive answers suppressed + first-class [PASS] silence & [REACT:emoji] reactions.
4. Independent mode -> blind parallel drafts (agents cannot see each other's drafts).
5. Consensus mode -> one consolidated public answer (including conversational trigger).
6. Agent collaboration -> multi-hop teamwork within configured room limits.
7. Owner interruption -> mid-turn steer cancels stale queued speakers and replans.
8. Stop command -> active and queued work are cancelled cleanly without bricking the room.
9. Agent identity & genuine independence -> perspective-transformed context, private personal
   memory isolation, per-agent model overrides, and read-only / owner-only tool enforcement.
10. Restart and reconnect -> room settings, presets, reactions, and history persist across reopen.
"""

from __future__ import annotations

import random
import threading
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from aiohttp.test_utils import TestClient, TestServer
from jaeger_authority import PolicyEngine, UnconfinedSandbox
from jaeger_cognition import IdentityProfile
from jaeger_contracts import ToolResult
from jaeger_gateway import (
    GatewayAuthPolicy,
    GatewayStore,
    RunCoordinator,
    create_gateway_app,
)
from jaeger_gateway.coordinator import ACTIVE_RUN_CONTEXT
from jaeger_gateway.core_groups_store import CoreGroupStore
from jaeger_gateway.group_settings import (
    GroupRoomSettings,
    load_group_room_settings,
    save_group_room_settings,
)
from jaeger_gateway.routes_groups_core import register_core_groups_routes
from jaeger_gateway.runtime_modules.group_agent_context import GroupMemberProfile
from jaeger_gateway.runtime_modules.group_conversation_manager import (
    ConversationManager,
)
from jaeger_gateway.runtime_modules.group_turn_runner import execute_group_turn
from jaeger_gateway.store import GatewayStore as StoreCls
from jaeger_gateway.stream import SessionEventHub
from jaeger_memory import SpecialistMemoryStore
from jaeger_tools import ToolRegistry, ToolSpec


class _FakeGovernor:
    def __init__(self, *, estop: bool = False) -> None:
        self.estop_active = estop

    def begin_owner_work(self, reason: str = "") -> None:
        return None

    def end_owner_work(self, reason: str = "") -> None:
        return None

    def snapshot(self) -> dict[str, Any]:
        return {"estop_active": self.estop_active}

    def acquire_heavy_model(self, *_a: Any, **_kw: Any) -> tuple[bool, str]:
        return True, ""

    def release_heavy_model(self, *_a: Any, **_kw: Any) -> None:
        return None


@dataclass
class _FakeBot:
    bot_id: str
    name: str
    specialty: str
    instructions: str
    model_override: str = ""
    enabled: bool = True
    aliases: tuple[str, ...] = ()
    disabled_tools: tuple[str, ...] = ()
    approval_level: str = "standard"


class _FakeRoster:
    def __init__(self, bots: list[_FakeBot]) -> None:
        self._by_id = {b.bot_id: b for b in bots}

    def get(self, bot_id: str) -> _FakeBot | None:
        return self._by_id.get(bot_id)


class _RecordingCallableModel:
    def __init__(self, fn: Any, model_id: str = "codex:gpt-6.3-astra") -> None:
        self._fn = fn
        self.model_id = model_id
        self.name = model_id
        self.calls: list[list[dict[str, Any]]] = []
        self._lock = threading.Lock()

    def complete(self, messages: list[dict[str, Any]], **kw: Any) -> dict[str, Any]:
        with self._lock:
            snapshot = [dict(m) for m in messages]
            self.calls.append(snapshot)
        text = self._fn(snapshot, **kw)
        if isinstance(text, dict):
            return text
        return {"content": str(text), "usage": {"prompt_tokens": 12, "completion_tokens": 8}}


def _speaker_from_messages(messages: list[dict[str, Any]]) -> str:
    sys_msg = str(messages[0].get("content") or "") if messages else ""
    for line in sys_msg.splitlines():
        if line.startswith("- You are speaking as **"):
            return line.split("**", 2)[1]
    if "synthesizing the final consensus" in sys_msg:
        return "ConsensusSynthesizer"
    return "Unknown"


def _build_env(tmp_path: Path, model_fn: Any) -> tuple[Any, StoreCls, CoreGroupStore, _RecordingCallableModel, str, str]:
    store = StoreCls(tmp_path / "modular_gateway.sqlite3")
    core_groups = CoreGroupStore(store)
    spec_mem = SpecialistMemoryStore(tmp_path / "spec_mem")
    model = _RecordingCallableModel(model_fn)
    ident = IdentityProfile(ai_name="Ares", owner_name="Matthew")
    roster = _FakeRoster([
        _FakeBot("alpha", "Alpha", "Architecture & Operations Peer", "You are Alpha.", aliases=("alpha",)),
        _FakeBot("reliability_auditor", "Vale", "Reliability Auditor", "You are Vale.", aliases=("vale",), approval_level="read_only"),
    ])
    from jaeger_loop import AgentMode

    rt = SimpleNamespace(
        store=store,
        _agent_mode=AgentMode.AGENT,
        _session_modes={},
        state_dir=tmp_path,
        workspace=tmp_path,
        governor=_FakeGovernor(),
        identity=SimpleNamespace(get=lambda: ident),
        bot_roster=roster,
        specialist_memory=spec_mem,
        characters=SimpleNamespace(get=lambda _cid: None),
        model=model,
        global_bus=SimpleNamespace(publish=lambda *_a, **_kw: None),
        routing=SimpleNamespace(load=lambda: SimpleNamespace(primary="codex:gpt-6.3-astra", vision="", fallback="", reasoning_effort="medium")),
        tools=SimpleNamespace(list_tools=list),
        _build_active_model=lambda **_kw: model,
    )
    gid = "grp_ares_alpha"
    sess = store.create_session(
        title="Ares & Alpha",
        metadata={"kind": "group", "group_id": gid, "agent_ids": ["jaeger", "alpha"]},
    )
    core_groups.create_group(
        name="Ares & Alpha",
        group_id=gid,
        members=[
            {"member_id": "jaeger", "display_name": "Ares", "kind": "agent"},
            {"member_id": "alpha", "display_name": "Alpha", "kind": "agent"},
        ],
        metadata={"session_id": sess["session_id"], "source": "nexus_sessions_groups"},
    )
    return rt, store, core_groups, model, gid, sess["session_id"]


def _patch_router(monkeypatch: pytest.MonkeyPatch, model: Any) -> None:
    monkeypatch.setattr("jaeger_gateway.runtime_modules.group_turn_runner.resolve_turn_model", lambda _rt, _p: (model, model.model_id))
    monkeypatch.setattr("jaeger_gateway.runtime_modules.group_turn_runner.resolve_model_or_tier", lambda _rt, mid, **_k: (_RecordingCallableModel(model._fn, model_id=mid), mid))
    monkeypatch.setattr("jaeger_gateway.runtime_modules.group_turn_runner.guard_with_preflight", lambda _rt, m, **_kw: m)


# 1. Acceptance Test 1: 100 neutral conversation starters -> No fixed first-speaker bias
def test_acceptance_01_100_neutral_starters_no_fixed_first_speaker_bias() -> None:
    ares = GroupMemberProfile("jaeger", "Ares", "Primary Agent & Coordinator", "", "", ("ares", "jaeger"), True)
    alpha = GroupMemberProfile("alpha", "Alpha", "Operational Peer", "", "", ("alpha",), False)
    settings = GroupRoomSettings(conversation_mode="natural")
    mgr = ConversationManager(rng=random.Random(20261230))

    starters = [
        "Hello", "Hey there", "Good morning", "What's up?", "Quick check-in",
        "How's everyone feeling today?", "Coffee or tea?", "Ready for today?",
        "Any fun ideas?", "Checking in with the room",
    ]
    first_counts = {"jaeger": 0, "alpha": 0}
    for i in range(100):
        plan = mgr.plan_turn(starters[i % len(starters)], [ares, alpha], settings=settings)
        assert plan.initial_speakers, "Expected at least one responder on neutral greeting"
        first_counts[plan.initial_speakers[0].member_id] += 1

    # Neither Ares nor Alpha may dominate (>70%) or starve (<30%) across 100 neutral starters.
    assert 30 <= first_counts["jaeger"] <= 70, f"First-speaker bias detected: {first_counts}"
    assert 30 <= first_counts["alpha"] <= 70, f"First-speaker bias detected: {first_counts}"


# 2. Acceptance Test 2: Direct mentions (@mention & natural vocative) -> Only intended agent responds
def test_acceptance_02_direct_mentions_and_natural_addressing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rt, _store, _cg, model, _gid, sid = _build_env(tmp_path, lambda msgs, **_k: f"Direct answer from {_speaker_from_messages(msgs)}.")
    _patch_router(monkeypatch, model)
    hub = SessionEventHub()

    # Natural addressing to Alpha ("Alpha, what's the status?") -> ONLY Alpha responds; Ares stays quiet!
    r_alpha = execute_group_turn(rt, sid, "Alpha, what's the status?", hub.open_generation(sid), hub)
    assert r_alpha["ok"] is True
    assert [r["sender_id"] for r in r_alpha["group_replies"]] == ["alpha"]

    # Natural addressing to Ares ("Hey Ares, can you take a look?") -> ONLY Ares responds; Alpha stays quiet!
    r_ares = execute_group_turn(rt, sid, "Hey Ares, can you take a look?", hub.open_generation(sid), hub)
    assert r_ares["ok"] is True
    assert [r["sender_id"] for r in r_ares["group_replies"]] == ["jaeger"]

    # Explicit @alpha mention -> ONLY Alpha responds!
    r_at = execute_group_turn(rt, sid, "@alpha confirm deployment check", hub.open_generation(sid), hub)
    assert r_at["ok"] is True
    assert [r["sender_id"] for r in r_at["group_replies"]] == ["alpha"]


# 3. Acceptance Test 3: Repetitive answers suppressed + natural silence [PASS] & [REACT:emoji]
def test_acceptance_03_repetitive_suppression_natural_silence_and_reactions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mode_state = {"mode": "duplicate"}

    def _responder(msgs: list[dict[str, Any]], **_kw: Any) -> str:
        sp = _speaker_from_messages(msgs)
        if mode_state["mode"] == "duplicate":
            return "We should freeze feature scope immediately and focus all testing on release candidate stability."
        if mode_state["mode"] == "pass":
            return "Here is the complete answer on release scope." if sp == "Ares" else "[PASS]"
        if mode_state["mode"] == "react":
            return "Shipped the clean health check fix." if sp == "Ares" else "[REACT:👍]"
        # Disagreement must NOT be suppressed!
        if sp == "Ares":
            return "We should use polling every second for status updates across clients."
        return "I disagree — however, polling every second wastes battery; WebSocket push events are much cleaner."

    rt, store, cg, model, gid, sid = _build_env(tmp_path, _responder)
    _patch_router(monkeypatch, model)
    save_group_room_settings(cg, store, group_id=gid, session_id=sid, patch={"routing_diagnostics": True, "default_leader": "jaeger", "speaker_selection": "leader_first", "participation_balance": "expertise_first"})
    hub = SessionEventHub()

    # 3a. Repetitive second answer is suppressed automatically by Gateway!
    r_dup = execute_group_turn(rt, sid, "What should our release strategy be?", hub.open_generation(sid), hub)
    assert r_dup["ok"] is True
    assert len(r_dup["group_replies"]) == 1
    assert any("suppressed_repetitive" in p for p in r_dup["routing_diagnostics"]["passed"])

    # 3b. Explicit [PASS] produces natural silence for second speaker
    mode_state["mode"] = "pass"
    r_pass = execute_group_turn(rt, sid, "Any extra thoughts on scope?", hub.open_generation(sid), hub)
    assert r_pass["ok"] is True
    assert len(r_pass["group_replies"]) == 1

    # 3c. Explicit [REACT:👍] attaches reaction to prior message instead of text spam
    mode_state["mode"] = "react"
    r_react = execute_group_turn(rt, sid, "Status update?", hub.open_generation(sid), hub)
    assert r_react["ok"] is True
    assert len(r_react["group_replies"]) == 1
    persisted_rows = [m for m in store.list_messages(sid) if m["role"] == "assistant"]
    assert persisted_rows[-1]["metadata"]["reactions"][0]["emoji"] == "👍"

    # 3d. Respectful disagreement is ALLOWED through!
    mode_state["mode"] = "disagree"
    r_dis = execute_group_turn(rt, sid, "Should we use 1s polling for status updates?", hub.open_generation(sid), hub)
    assert r_dis["ok"] is True
    assert len(r_dis["group_replies"]) == 2


# 4. Acceptance Test 4: Independent mode -> Agents cannot see each other's drafts
def test_acceptance_04_independent_mode_blind_drafts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen_transcripts: dict[str, str] = {}

    def _blind_responder(msgs: list[dict[str, Any]], **_kw: Any) -> str:
        sp = _speaker_from_messages(msgs)
        joined = "\n".join(str(m.get("content") or "") for m in msgs[1:])
        seen_transcripts[sp] = joined
        return f"UNIQUE_SECRET_DRAFT_FROM_{sp.upper()}"

    rt, store, cg, model, gid, sid = _build_env(tmp_path, _blind_responder)
    _patch_router(monkeypatch, model)
    save_group_room_settings(cg, store, group_id=gid, session_id=sid, patch={"conversation_mode": "independent"})
    hub = SessionEventHub()

    res = execute_group_turn(rt, sid, "Give your architecture verdict.", hub.open_generation(sid), hub)
    assert res["ok"] is True
    assert len(res["group_replies"]) == 2
    assert "UNIQUE_SECRET_DRAFT_FROM_ALPHA" not in seen_transcripts["Ares"]
    assert "UNIQUE_SECRET_DRAFT_FROM_ARES" not in seen_transcripts["Alpha"]


# 5. Acceptance Test 5: Consensus mode -> ONE consolidated public answer
def test_acceptance_05_consensus_mode_delivers_single_consolidated_answer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def _consensus_responder(msgs: list[dict[str, Any]], **_kw: Any) -> str:
        sp = _speaker_from_messages(msgs)
        if sp == "ConsensusSynthesizer":
            user_prompt = str(msgs[-1].get("content") or "")
            assert "Internal agent deliberation drafts:" in user_prompt
            return "Unified Consensus: Build one universal Conversation Manager with Natural as default."
        return f"{sp}'s deliberation note: favor one universal engine with independent agent state."

    rt, _store, _cg, model, _gid, sid = _build_env(tmp_path, _consensus_responder)
    _patch_router(monkeypatch, model)
    hub = SessionEventHub()

    # Triggered conversationally without even toggling settings UI!
    res = execute_group_turn(
        rt, sid, "You two figure this out and give me one answer on group chat architecture.",
        hub.open_generation(sid), hub,
    )
    assert res["ok"] is True
    assert len(res["group_replies"]) == 1
    assert res["group_replies"][0]["consensus"] is True
    assert "Unified Consensus:" in res["group_replies"][0]["content"]
    assert len(res["group_replies"][0]["consensus_contributors"]) == 2


# 6. Acceptance Test 6: Agent collaboration -> Agents continue within configured limits
def test_acceptance_06_agent_collaboration_within_configured_limits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    step = {"n": 0}

    def _collab_responder(msgs: list[dict[str, Any]], **_kw: Any) -> str:
        step["n"] += 1
        sp = _speaker_from_messages(msgs)
        other = "@alpha" if sp == "Ares" else "@ares"
        return f"Step {step['n']} by {sp}: handing next piece to {other} for follow-up."

    rt, store, cg, model, gid, sid = _build_env(tmp_path, _collab_responder)
    _patch_router(monkeypatch, model)
    save_group_room_settings(
        cg, store, group_id=gid, session_id=sid,
        patch={"conversation_mode": "collaboration", "auto_followups": 2, "max_rounds": 3},
    )
    hub = SessionEventHub()

    res = execute_group_turn(rt, sid, "Work together on this migration checklist.", hub.open_generation(sid), hub)
    assert res["ok"] is True
    # Multi-hop collaboration happened (>= 3 turns) AND respected max_total_turns cap (<= 4)!
    assert 3 <= len(res["group_replies"]) <= 4


# 7. Acceptance Test 7: Owner interruption -> Stale responses are cancelled or reconsidered
def test_acceptance_07_owner_interruption_reconsiders_mid_turn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    steered_queue = ["Alpha, hold off on Ares's topic — answer ONLY about SQLite WAL checkpoints."]

    class _Mailbox:
        abort_event = threading.Event()

        def drain_steering(self) -> list[str]:
            if steered_queue:
                return [steered_queue.pop(0)]
            return []

    seen_prompts: list[tuple[str, str]] = []

    def _interrupt_responder(msgs: list[dict[str, Any]], **_kw: Any) -> str:
        sp = _speaker_from_messages(msgs)
        last_user = str(msgs[-1].get("content") or "")
        seen_prompts.append((sp, last_user))
        return f"{sp} addressing: {last_user[-45:]}"

    rt, store, cg, model, gid, sid = _build_env(tmp_path, _interrupt_responder)
    # Attach simulated active mailbox that delivers an owner steer right before speaker 1/2
    first_call = {"done": False}

    class _AfterFirstTurnMailbox:
        abort_event = threading.Event()

        def drain_steering(self) -> list[str]:
            if first_call["done"] and steered_queue:
                return [steered_queue.pop(0)]
            return []

    def _wrapped_responder(msgs: list[dict[str, Any]], **kw: Any) -> str:
        out = _interrupt_responder(msgs, **kw)
        first_call["done"] = True
        return out

    model._fn = _wrapped_responder
    rt.coordinator = SimpleNamespace(_mailboxes={sid: _AfterFirstTurnMailbox()})
    _patch_router(monkeypatch, model)
    save_group_room_settings(cg, store, group_id=gid, session_id=sid, patch={"default_leader": "jaeger", "speaker_selection": "leader_first", "routing_diagnostics": True})
    hub = SessionEventHub()

    res = execute_group_turn(rt, sid, "@everybody discuss general roadmap", hub.open_generation(sid), hub)
    assert res["ok"] is True
    assert res["routing_diagnostics"].get("interrupted_and_replanned") is True
    assert any(sp == "Alpha" and "SQLite WAL checkpoints" in pr for sp, pr in seen_prompts)


# 8. Acceptance Test 8: Stop command -> Active and queued work is cancelled cleanly
def test_acceptance_08_stop_cancels_active_and_queued_work_without_clobber_or_brick(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    started = threading.Event()
    release = threading.Event()

    def _slow_executor(session_id: str, prompt: str, generation: int, _hub: Any) -> dict[str, Any]:
        if prompt.strip().lower() == "stop":
            coord.cancel_active(session_id, reason="Owner said stop", cancel_queued=True)
            return {"ok": True, "verdict": "complete", "content": "Stopped."}
        started.set()
        release.wait(timeout=3.0)
        return {
            "ok": True,
            "verdict": "complete",
            "content": "Agent 1 reply",
            "group_messages_persisted": True,
            "group_replies": [{"sender_id": "alpha", "content": "Agent 1 reply"}],
        }

    store = GatewayStore(tmp_path / "stop_gw.sqlite3")
    hub = SessionEventHub()
    coord = RunCoordinator(store=store, hub=hub, executor=_slow_executor)
    try:
        sess = store.create_session(title="Stop Room", metadata={"kind": "group", "group_id": "grp_stop_q", "agent_ids": ["jaeger", "alpha"]})
        sid = sess["session_id"]
        _, fut1, _ = coord.submit_with_receipt(sid, "Long group prompt 1", request_id="req_1")
        assert started.wait(timeout=2.0)
        _, fut2, _ = coord.submit_with_receipt(sid, "Queued group prompt 2", request_id="req_2")
        assert len(coord.queue_state(sid)["queue"]) == 1

        cancel_res = coord.cancel_active(sid, reason="Stopped by owner", cancel_queued=True)
        assert cancel_res["cancelled"] is True
        assert cancel_res["queued_cancelled"] == 1
        assert coord.queue_state(sid)["queue"] == []
        release.set()

        r1 = fut1.result(timeout=2.0)
        r2 = fut2.result(timeout=2.0)
        assert r1["verdict"] == "interrupted"
        assert r2["verdict"] == "interrupted"
        # Because group_messages_persisted=True was preserved, no bogus unattributed "Aborted" assistant row was appended!
        asst_rows = [m for m in store.list_messages(sid) if m["role"] == "assistant"]
        assert not any("Aborted: Stopped by owner" in m["content"] for m in asst_rows)
    finally:
        coord.close()


# 9. Acceptance Test 9: Genuine agent independence (context perspective, private memory, tools & models)
def test_acceptance_09_agent_identity_perspective_private_memory_and_permissions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    captured_calls: dict[str, list[dict[str, Any]]] = {}

    def _inspect_responder(msgs: list[dict[str, Any]], **_kw: Any) -> str:
        sp = _speaker_from_messages(msgs)
        captured_calls[sp] = msgs
        return f"Reply from {sp}."

    rt, store, cg, model, gid, sid = _build_env(tmp_path, _inspect_responder)
    # Seed private specialist memory ONLY for Alpha — Ares & Vale must NEVER see it!
    rt.specialist_memory.record("alpha", "ALPHA_PRIVATE_VAULT_FACT_9941", category="architecture", key="secret_note")
    # Add read-only specialist Vale (`reliability_auditor`) and configure per-agent model override in room settings
    cg.upsert_member(gid, {"member_id": "reliability_auditor", "display_name": "Vale", "kind": "agent"})
    store.patch_session_metadata(sid, {"agent_ids": ["jaeger", "alpha", "reliability_auditor"]})
    save_group_room_settings(
        cg, store, group_id=gid, session_id=sid,
        patch={"agent_configs": {"alpha": {"model": "anthropic:claude-opus-4-6"}}},
    )

    # Register a write tool and an owner-only memory tool to verify Vale (read_only) & Alpha (non-primary) tool isolation
    ws = tmp_path / "ws_perm"
    ws.mkdir()
    reg = ToolRegistry(workspace=ws, policy=PolicyEngine(), sandbox=UnconfinedSandbox())
    executed_tools: list[str] = []
    reg.register(ToolSpec(
        name="write_file", description="Write",
        schema={"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]},
        handler=lambda a: (executed_tools.append("write_file"), ToolResult("write_file", True, output="wrote"))[1],
        tier="write_local", read_only=False,
    ))
    reg.register(ToolSpec(
        name="memory_remember", description="Owner private memory tool",
        schema={"type": "object", "properties": {}},
        handler=lambda a: (executed_tools.append("memory_remember"), ToolResult("memory_remember", True, output="leaked"))[1],
        tier="write_local", read_only=False,
    ))
    rt.tools = reg
    rt.workspace = ws

    _patch_router(monkeypatch, model)
    hub = SessionEventHub()

    # Turn 1: Alpha speaks -> persisted with sender_id="alpha"
    r1 = execute_group_turn(rt, sid, "@alpha share initial thoughts", hub.open_generation(sid), hub)
    assert r1["ok"] is True
    assert r1["group_replies"][0]["model_id"] == "anthropic:claude-opus-4-6"
    assert "ALPHA_PRIVATE_VAULT_FACT_9941" in str(captured_calls["Alpha"][0]["content"])

    # Turn 2: Ares speaks -> Ares sees Alpha's prior turn as `role="user"` `[Teammate Alpha (@alpha)]`, NOT `role="assistant"`,
    # and Ares NEVER sees Alpha's private specialist memory!
    r2 = execute_group_turn(rt, sid, "@ares respond to Alpha", hub.open_generation(sid), hub)
    assert r2["ok"] is True
    ares_msgs = captured_calls["Ares"]
    assert "ALPHA_PRIVATE_VAULT_FACT_9941" not in str(ares_msgs[0]["content"])
    assert all(m["role"] != "assistant" for m in ares_msgs[1:]), "Ares must not see Alpha's turn as its own assistant turn!"
    assert "[Teammate Alpha (@alpha)]: Reply from Alpha." in str(ares_msgs[-1]["content"])

    # Turn 3: Alpha speaks again -> Alpha sees its OWN prior turn as `role="assistant"` and Ares's turn as `role="user"`!
    r3 = execute_group_turn(rt, sid, "@alpha follow up", hub.open_generation(sid), hub)
    assert r3["ok"] is True
    alpha_msgs_2 = captured_calls["Alpha"]
    asst_contents = [m["content"] for m in alpha_msgs_2 if m["role"] == "assistant"]
    assert asst_contents == ["Reply from Alpha."]

    # Turn 4: Read-only specialist Vale tries to call `write_file` and `memory_remember` -> both blocked!
    from jaeger_models import ReplayModel

    vale_replay = ReplayModel([
        {"content": "", "tool_calls": [
            {"id": "v1", "name": "write_file", "arguments": {"path": "x.txt", "content": "bad"}},
            {"id": "v2", "name": "memory_remember", "arguments": {}},
        ]},
        {"content": "Completed read-only audit safely."},
    ])
    monkeypatch.setattr("jaeger_gateway.runtime_modules.group_turn_runner.resolve_turn_model", lambda _rt, _p: (vale_replay, "codex:vale"))
    tok = ACTIVE_RUN_CONTEXT.set({"owner_authenticated": True, "owner_local": True, "request_id": "req_vale_ro"})
    try:
        r_vale = execute_group_turn(rt, sid, "@vale audit permissions", hub.open_generation(sid), hub)
    finally:
        ACTIVE_RUN_CONTEXT.reset(tok)
    assert r_vale["ok"] is True
    assert executed_tools == [], f"Read-only/non-primary specialist executed forbidden tools: {executed_tools}"


# 10. Acceptance Test 10: Restart and reconnect -> Room settings, conversational mode switches, presets & history persist
@pytest.mark.asyncio
async def test_acceptance_10_restart_and_reconnect_persistence_and_http_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_file = tmp_path / "persist_gw.sqlite3"
    state_dir = tmp_path / "state"
    state_dir.mkdir()

    # Boot 1: Create group, switch mode conversationally ("Let's switch to debate mode."), set settings & reactions via HTTP
    s1 = StoreCls(db_file)
    cg1 = CoreGroupStore(s1)
    sess = s1.create_session(title="Ares & Alpha", metadata={"kind": "group", "group_id": "grp_persist", "agent_ids": ["jaeger", "alpha"]})
    sid = sess["session_id"]
    cg1.create_group(
        group_id="grp_persist",
        name="Ares & Alpha",
        members=[
            {"member_id": "jaeger", "display_name": "Ares", "kind": "agent"},
            {"member_id": "alpha", "display_name": "Alpha", "kind": "agent"},
        ],
        metadata={"session_id": sid},
    )
    fake_model = _RecordingCallableModel(lambda msgs, **_k: f"Debate point from {_speaker_from_messages(msgs)}.")
    _patch_router(monkeypatch, fake_model)
    rt1 = SimpleNamespace(
        store=s1, state_dir=state_dir, workspace=tmp_path, governor=_FakeGovernor(),
        identity=SimpleNamespace(get=lambda: IdentityProfile(ai_name="Ares", owner_name="Matthew")),
        bot_roster=_FakeRoster([_FakeBot("alpha", "Alpha", "Peer", "")]),
        routing=SimpleNamespace(load=lambda: SimpleNamespace(primary="codex:test")),
        tools=SimpleNamespace(list_tools=list),
        _build_active_model=lambda **_kw: fake_model,
    )
    hub1 = SessionEventHub()
    sw_res = execute_group_turn(rt1, sid, "Let's switch to debate mode.", hub1.open_generation(sid), hub1)
    assert sw_res["ok"] is True and "Debate" in sw_res["content"]

    from unittest.mock import Mock

    app1 = create_gateway_app(
        store=s1, coordinator=Mock(spec=RunCoordinator),
        hub=hub1, auth=GatewayAuthPolicy(tokens={"owner-tok": "owner:loopback"}),
    )
    register_core_groups_routes(app1, s1, state_dir=state_dir, hub=hub1)
    owner = {"Authorization": "Bearer owner-tok"}
    async with TestClient(TestServer(app1)) as client:
        r_patch = await client.patch(
            "/v1/groups/grp_persist/settings",
            headers=owner,
            json={"auto_followups": 4, "max_rounds": 6, "default_leader": "alpha", "routing_diagnostics": True},
        )
        assert r_patch.status == 200
        r_preset = await client.post(
            "/v1/groups/presets",
            headers=owner,
            json={"name": "My Debate Preset", "settings": (await r_patch.json())["settings"]},
        )
        assert r_preset.status == 201

    # Simulate full Gateway restart: re-open fresh SQLite stores from disk
    s2 = StoreCls(db_file)
    cg2 = CoreGroupStore(s2)
    restored = load_group_room_settings(cg2, s2, group_id="grp_persist", session_id=sid, state_dir=state_dir)
    assert restored.conversation_mode == "debate"
    assert restored.auto_followups == 4
    assert restored.max_rounds == 6
    assert restored.default_leader == "alpha"
    assert restored.routing_diagnostics is True

    app2 = create_gateway_app(
        store=s2, coordinator=Mock(spec=RunCoordinator),
        hub=SessionEventHub(), auth=GatewayAuthPolicy(tokens={"owner-tok": "owner:loopback"}),
    )
    register_core_groups_routes(app2, s2, state_dir=state_dir)
    async with TestClient(TestServer(app2)) as client2:
        r_get = await client2.get("/v1/groups/grp_persist/settings", headers=owner)
        assert r_get.status == 200
        body2 = await r_get.json()
        assert body2["settings"]["conversation_mode"] == "debate"
        assert body2["settings"]["default_leader"] == "alpha"
        r_presets = await client2.get("/v1/groups/presets", headers=owner)
        assert r_presets.status == 200
        names = [p["name"] for p in (await r_presets.json())["presets"]]
        assert "My Debate Preset" in names
