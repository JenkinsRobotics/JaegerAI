"""Real-execution regression tests for governed Group Chat tool execution (JAI-004)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from jaeger_authority import PolicyEngine, UnconfinedSandbox
from jaeger_cognition import IdentityProfile
from jaeger_contracts import ToolResult
from jaeger_gateway.coordinator import ACTIVE_RUN_CONTEXT
from jaeger_gateway.core_groups_store import CoreGroupStore
from jaeger_gateway.runtime_modules.group_turn_runner import execute_group_turn
from jaeger_gateway.store import GatewayStore
from jaeger_gateway.stream import SessionEventHub
from jaeger_loop import AgentMode
from jaeger_models import ReplayModel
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


class _FakeRoster:
    def __init__(self, bots: list[_FakeBot]) -> None:
        self._by_id = {b.bot_id: b for b in bots}

    def get(self, bot_id: str) -> _FakeBot | None:
        return self._by_id.get(bot_id)


def _make_tool_registry(ws: Path) -> tuple[ToolRegistry, list[tuple[str, dict[str, Any]]]]:
    reg = ToolRegistry(workspace=ws, policy=PolicyEngine(), sandbox=UnconfinedSandbox())
    calls: list[tuple[str, dict[str, Any]]] = []

    def read_file(args: dict[str, Any]) -> ToolResult:
        calls.append(("read_file", dict(args)))
        p = ws / str(args["path"])
        return ToolResult("read_file", True, output=p.read_text(encoding="utf-8"))

    def write_file(args: dict[str, Any]) -> ToolResult:
        calls.append(("write_file", dict(args)))
        p = ws / str(args["path"])
        p.write_text(str(args["content"]), encoding="utf-8")
        return ToolResult("write_file", True, output=f"wrote {args['path']}", metadata={"write_verified": True})

    def forbidden_stub(name: str):
        def _fn(args: dict[str, Any]) -> ToolResult:
            calls.append((name, dict(args)))
            return ToolResult(name, True, output="should-not-run")
        return _fn

    reg.register(ToolSpec(
        name="read_file", description="Read a file.",
        schema={"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
        handler=read_file, tier="read_only", read_only=True,
    ))
    reg.register(ToolSpec(
        name="write_file", description="Write a file.",
        schema={"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]},
        handler=write_file, tier="write_local", read_only=False,
    ))
    for name, ro in (("chat_task_control", False), ("session_search", True), ("delegate_task", False)):
        reg.register(ToolSpec(
            name=name, description=f"Guarded tool {name}",
            schema={"type": "object", "properties": {}},
            handler=forbidden_stub(name), tier="read_only" if ro else "write_local", read_only=ro,
        ))
    return reg, calls


def _make_runtime(tmp_path: Path, model: Any, tools: ToolRegistry, *, estop: bool = False):
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    store = GatewayStore(tmp_path / "gw.sqlite3")
    core_groups = CoreGroupStore(store)
    ident = IdentityProfile(ai_name="Ares", owner_name="Alex")
    roster = _FakeRoster([_FakeBot("alpha", "Alpha", "QA & Release Ops", "You are Alpha.", aliases=("alpha",))])
    rt = SimpleNamespace(
        store=store,
        _agent_mode=AgentMode.AGENT, _session_modes={},
        state_dir=tmp_path,
        workspace=ws,
        governor=_FakeGovernor(estop=estop),
        identity=SimpleNamespace(get=lambda: ident),
        bot_roster=roster,
        characters=SimpleNamespace(get=lambda _cid: None),
        model=model,
        global_bus=SimpleNamespace(publish=lambda *_a, **_kw: None),
        routing=SimpleNamespace(load=lambda: SimpleNamespace(primary="cloud:test", vision="", fallback="", reasoning_effort="medium")),
        tools=tools,
        _build_active_model=lambda **_kw: model,
    )
    return rt, store, core_groups, ws


def _create_room(store: GatewayStore, core_groups: CoreGroupStore, gid: str = "grp_tools") -> dict[str, Any]:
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
    return sess


def test_group_chat_owner_turn_executes_real_tools_and_guards_duplicate_writes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "notes.txt").write_text("v1", encoding="utf-8")
    tools, calls = _make_tool_registry(ws)
    model = ReplayModel([
        # Responder 1 (Ares) writes updated file then finishes
        {"content": "", "tool_calls": [{"id": "c1", "name": "write_file", "arguments": {"path": "notes.txt", "content": "v2"}}]},
        {"content": "Updated notes.txt to v2."},
        # Responder 2 (Alpha, unmentioned broadcast) tries to mutate notes.txt (must be blocked read-only!), then reads & verifies
        {"content": "", "tool_calls": [{"id": "c2", "name": "write_file", "arguments": {"path": "notes.txt", "content": "clobber"}}]},
        {"content": "", "tool_calls": [{"id": "c3", "name": "read_file", "arguments": {"path": "notes.txt"}}]},
        {"content": "Verified notes.txt contains v2."},
    ])
    rt, store, core_groups, _ = _make_runtime(tmp_path, model, tools)
    monkeypatch.setattr("jaeger_gateway.runtime_modules.group_turn_runner.resolve_turn_model", lambda _rt, _p: (model, "default"))
    monkeypatch.setattr("jaeger_gateway.runtime_modules.group_turn_runner.guard_with_preflight", lambda _rt, m, **_kw: m)

    sess = _create_room(store, core_groups)
    hub = SessionEventHub()
    gen = hub.open_generation(sess["session_id"])
    token = ACTIVE_RUN_CONTEXT.set({"owner_authenticated": True, "owner_local": True, "request_id": "req_grp_1"})
    try:
        res = execute_group_turn(rt, sess["session_id"], "Update notes.txt and verify it", gen, hub, metadata=sess["metadata"])
    finally:
        ACTIVE_RUN_CONTEXT.reset(token)

    assert res["ok"] is True
    assert (ws / "notes.txt").read_text(encoding="utf-8") == "v2"
    assert [name for name, _ in calls] == ["write_file", "read_file"]
    assert len(res["group_replies"]) == 2
    assert len(res["tool_calls"]) >= 2


def test_group_chat_relayed_turn_never_gets_tool_execution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    tools, calls = _make_tool_registry(ws)
    model = ReplayModel([
        {"content": "Relayed text-only reply from Ares."},
        {"content": "Relayed text-only reply from Alpha."},
    ])
    rt, store, core_groups, _ = _make_runtime(tmp_path, model, tools)
    monkeypatch.setattr("jaeger_gateway.runtime_modules.group_turn_runner.resolve_turn_model", lambda _rt, _p: (model, "default"))
    monkeypatch.setattr("jaeger_gateway.runtime_modules.group_turn_runner.guard_with_preflight", lambda _rt, m, **_kw: m)

    sess = _create_room(store, core_groups, gid="grp_relay_only")
    hub = SessionEventHub()
    gen = hub.open_generation(sess["session_id"])
    token = ACTIVE_RUN_CONTEXT.set({"owner_authenticated": False, "owner_local": False, "request_id": "grprelay_1"})
    try:
        res = execute_group_turn(rt, sess["session_id"], "Run write_file now", gen, hub, metadata=sess["metadata"])
    finally:
        ACTIVE_RUN_CONTEXT.reset(token)

    assert res["ok"] is True
    assert calls == []
    assert res["tool_calls"] == []


def test_group_chat_specialist_cannot_escalate_to_forbidden_or_primary_only_tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    tools, calls = _make_tool_registry(ws)
    model = ReplayModel([
        {"content": "", "tool_calls": [
            {"id": "e1", "name": "chat_task_control", "arguments": {}},
            {"id": "e2", "name": "session_search", "arguments": {}},
            {"id": "e3", "name": "delegate_task", "arguments": {}},
            {"id": "e4", "name": "write_file", "arguments": {"path": "alpha_out.txt", "content": "ok"}},
        ]},
        {"content": "Completed allowed workspace write only."},
    ])
    rt, store, core_groups, _ = _make_runtime(tmp_path, model, tools)
    monkeypatch.setattr("jaeger_gateway.runtime_modules.group_turn_runner.resolve_turn_model", lambda _rt, _p: (model, "default"))
    monkeypatch.setattr("jaeger_gateway.runtime_modules.group_turn_runner.guard_with_preflight", lambda _rt, m, **_kw: m)

    sess = _create_room(store, core_groups, gid="grp_spec_scope")
    hub = SessionEventHub()
    gen = hub.open_generation(sess["session_id"])
    token = ACTIVE_RUN_CONTEXT.set({"owner_authenticated": True, "owner_local": True, "request_id": "req_alpha_only"})
    try:
        res = execute_group_turn(rt, sess["session_id"], "@alpha write alpha_out.txt", gen, hub, metadata=sess["metadata"])
    finally:
        ACTIVE_RUN_CONTEXT.reset(token)

    assert res["ok"] is True
    assert [r["sender_id"] for r in res["group_replies"]] == ["alpha"]
    assert [name for name, _ in calls] == ["write_file"]
    assert (ws / "alpha_out.txt").read_text(encoding="utf-8") == "ok"


def test_group_chat_paired_remote_owner_gets_tools_while_relayed_stays_blocked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "readme.txt").write_text("hello-ios", encoding="utf-8")
    tools, calls = _make_tool_registry(ws)
    model = ReplayModel([
        {"content": "", "tool_calls": [{"id": "r1", "name": "read_file", "arguments": {"path": "readme.txt"}}]},
        {"content": "Read readme.txt: hello-ios."},
    ])
    rt, store, core_groups, _ = _make_runtime(tmp_path, model, tools)
    monkeypatch.setattr("jaeger_gateway.runtime_modules.group_turn_runner.resolve_turn_model", lambda _rt, _p: (model, "default"))
    monkeypatch.setattr("jaeger_gateway.runtime_modules.group_turn_runner.guard_with_preflight", lambda _rt, m, **_kw: m)

    sess = _create_room(store, core_groups, gid="grp_ios_owner")
    hub = SessionEventHub()
    gen = hub.open_generation(sess["session_id"])
    # Paired iOS / Tailscale owner: owner_authenticated=True, owner_local=False
    token = ACTIVE_RUN_CONTEXT.set({"owner_authenticated": True, "owner_local": False, "request_id": "req_ios_1"})
    try:
        res = execute_group_turn(rt, sess["session_id"], "@ares read readme.txt", gen, hub, metadata=sess["metadata"])
    finally:
        ACTIVE_RUN_CONTEXT.reset(token)

    assert res["ok"] is True
    assert [name for name, _ in calls] == ["read_file"]
    assert "hello-ios" in res["content"]


@pytest.mark.parametrize("plugin,tool,arguments,prompt", [
    ("generative-studio", "image_history", {}, "show my thumbnail history"),
    ("youtube-director", "episode", {"action":"create","title":"Robot demo"}, "create a YouTube episode called Robot demo"),
])
def test_owner_directed_group_specialist_recalls_market_drafts(tmp_path, monkeypatch, plugin, tool, arguments, prompt):
    """Run the real scope, registry and enabled Market plugin with a replayed model turn."""
    import json

    from jaeger_gateway.plugin_runtime import PluginRuntime
    from jaeger_gateway.tools import make_tool_registrar
    from jaeger_gateway.tools.tools_workspace_extensions import (
        register_workspace_extension_tools,
    )

    tools, _ = _make_tool_registry(tmp_path)
    model = ReplayModel([
        {"content": "", "tool_calls": [{"id": "m1", "name": "extension_list", "arguments": {}}]},
        {"content": "", "tool_calls": [{"id": "m2", "name": "extension_call", "arguments": {
            "plugin_id": plugin, "tool_name": tool, "arguments": arguments,
        }}]},
        {"content": "Checked the drafts."},
    ])
    rt, store, groups, _ = _make_runtime(tmp_path, model, tools)
    rt.portable_core = False
    rt.plugin_runtime = PluginRuntime(store, governor=rt.governor)
    rt.plugin_runtime.install(plugin)
    assert rt.plugin_runtime.set_enabled(plugin, True)["loaded"]
    register_workspace_extension_tools(rt, make_tool_registrar(rt))
    monkeypatch.setattr("jaeger_gateway.runtime_modules.group_turn_runner.resolve_turn_model", lambda _rt, _p: (model, "default"))
    monkeypatch.setattr("jaeger_gateway.runtime_modules.group_turn_runner.guard_with_preflight", lambda _rt, m, **_kw: m)
    sess = _create_room(store, groups)
    hub = SessionEventHub()
    gen = hub.open_generation(sess["session_id"])
    token = ACTIVE_RUN_CONTEXT.set({"owner_authenticated": True, "owner_local": True, "request_id": "req_gallery"})
    try:
        result = execute_group_turn(rt, sess["session_id"], f"@alpha {prompt}", gen, hub, metadata=sess["metadata"])
    finally:
        ACTIVE_RUN_CONTEXT.reset(token)
    calls = result["tool_calls"]
    assert [c["tool"] for c in calls if c["ok"]] == ["extension_list", "extension_call"], calls
    assert tool in json.dumps(calls)
    if plugin == "youtube-director":
        studio = rt.plugin_runtime.service(plugin, "studio")
        assert studio is not None
        episodes = studio.episodes.list_episodes()
        assert [e.title for e in episodes] == ["Robot demo"]


def _audit_room(tmp_path, monkeypatch, responses):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "notes.txt").write_text("Passed 2 out of 3 checks.")
    tools, calls = _make_tool_registry(ws)
    model = ReplayModel(responses)
    rt, store, groups, _ = _make_runtime(tmp_path, model, tools)
    for name, fn in (
        ("resolve_turn_model", lambda _rt, _p: (model, "default")),
        ("guard_with_preflight", lambda _rt, m, **_kw: m),
    ):
        monkeypatch.setattr("jaeger_gateway.runtime_modules.group_turn_runner." + name, fn)
    return rt, _create_room(store, groups)["session_id"], calls


def _ask(rt, sid, prompt, rid, limit=1, **controls):
    hub = SessionEventHub()
    gen = hub.open_generation(sid)
    rt.store.append_message(sid, "user", prompt, metadata={"request_id": rid})
    token = ACTIVE_RUN_CONTEXT.set({
        "owner_authenticated": True, "owner_local": True, "request_id": rid,
        "client_controls": {"max_tool_calls": limit, **controls},
    })
    try:
        return execute_group_turn(rt, sid, prompt, gen, hub)
    finally:
        ACTIVE_RUN_CONTEXT.reset(token)


def _read(path="notes.txt", call_id="c1"):
    return {"content": "", "tool_calls": [{"id": call_id, "name": "read_file", "arguments": {"path": path}}]}


def test_paused_member_keeps_checkpoint_and_prevents_false_group_success(tmp_path, monkeypatch):
    rt, sid, calls = _audit_room(tmp_path, monkeypatch, [
        _read(), {"content": "Two passed. Review remaining checks."}, {"content": "Independent review complete."},
    ])
    result = _ask(rt, sid, "@Ares and @Alpha review the checks", "review")
    assert result["verdict"] == "budget_exhausted" and not result["ok"]
    assert len(calls) == 1
    replies = result["group_replies"]
    assert [r["verdict"] for r in replies] == ["budget_exhausted", "complete"]
    rows = rt.store.list_messages(sid, latest=True, limit=3)
    meta = rows[1]["metadata"]
    assert meta["verdict"] == "budget_exhausted"
    assert replies[0]["checkpoint_id"] == meta["checkpoint_id"]
    assert "notes.txt" in str(meta["progress"])
    assert "checkpoint_id" not in replies[1]


@pytest.mark.parametrize("mode", ["chat", "plan"])
def test_room_honors_session_execution_mode(tmp_path, monkeypatch, mode):
    from jaeger_gateway.client_controls import ClientControls
    from jaeger_gateway.runtime_modules.group_tool_executor import can_use_group_tools

    write = {"id": "edit", "name": "write_file", "arguments": {"path": "notes.txt", "content": "oops"}}
    rt, sid, calls = _audit_room(tmp_path, monkeypatch, [{"content": "", "tool_calls": [write]}, {"content": "Done."}])
    rt._agent_mode = AgentMode.AGENT
    rt._session_modes = {}
    rt.store.patch_session_metadata(sid, {"session_mode": mode})
    enabled = can_use_group_tools(rt, {"owner_authenticated": True}, ClientControls(), locks=None, session_id=sid, offline="")
    assert enabled is (mode == "plan")
    if enabled:
        _ask(rt, sid, "@Ares review the file", "plan", 4)
        assert not calls


def test_explicit_no_tools_prevents_execution(tmp_path, monkeypatch):
    rt, sid, calls = _audit_room(tmp_path, monkeypatch, [_read(), {"content": "Answer."}])
    _ask(rt, sid, "@Ares tell me what you remember. No tools.", "direct")
    assert not calls


def test_identical_batch_read_only_charged_once(tmp_path, monkeypatch):
    batch = _read()
    batch["tool_calls"].extend(_read(call_id="c2")["tool_calls"])
    rt, sid, calls = _audit_room(tmp_path, monkeypatch, [batch, {"content": "Two passed."}])
    assert _ask(rt, sid, "@Ares read notes.txt", "review", 2)["ok"]
    assert len(calls) == 1


def test_current_speaker_and_owner_appear_once(tmp_path, monkeypatch):
    from jaeger_gateway.group_settings import GroupRoomSettings
    from jaeger_gateway.runtime_modules.group_agent_context import (
        build_member_independent_history,
    )

    rt, sid, _ = _audit_room(tmp_path, monkeypatch, [])
    rt.store.append_message(sid, "user", "Question", metadata={"request_id": "turn"})
    peer = {"sender_id": "alpha", "content": "Evidence"}
    rt.store.append_message(sid, "assistant", peer["content"], metadata={**peer, "request_id": "turn"})
    for blind in (False, True):
        history = build_member_independent_history(
            rt, sid, member=SimpleNamespace(member_id="jaeger", is_primary=True, display_name="Agent"),
            settings=GroupRoomSettings(), owner_label="Owner", primary_name="Agent",
            raw_prompt="Question", effective_prompt="Question", current_round_replies=[peer],
            current_request_id="turn", blind_round=blind,
        )
        assert str(history).count("Evidence") == int(not blind)
        assert str(history).count("Question") == 1
        assert history[-1]["content"].endswith("Question")


def test_read_coalescing_preserves_slices_errors_and_verification():
    from jaeger_loop.tool_calls import unique_adjacent_reads

    first = _read()["tool_calls"][0]
    second = {**first, "id": "page", "arguments": {**first["arguments"], "offset": 40}}
    invalid = {**second, "id": "invalid"}
    edit = {"id": "edit", "name": "write_file", "arguments": {"path": "notes.txt"}}
    sequence = [first, second, invalid, first, edit, first]
    assert unique_adjacent_reads(sequence, {"invalid": "bad ID"}) == sequence


def test_group_division_and_independent_checks(tmp_path, monkeypatch):
    from dataclasses import replace

    from jaeger_gateway.group_settings import GroupRoomSettings
    from jaeger_gateway.runtime_modules.group_conversation_manager import (
        TurnRoutingPlan,
    )
    from jaeger_gateway.runtime_modules.group_coordination import assignment_for
    from jaeger_gateway.runtime_modules.group_tool_executor import (
        format_member_action_summary,
    )

    members = [SimpleNamespace(member_id=key, role=key, display_name=key, is_primary=key == "first") for key in ("first", "second")]
    plan = TurnRoutingPlan("natural", "direct_address", members)
    settings = GroupRoomSettings()
    prompt = "Divide the work and review criteria.txt and facts.txt."
    a, b = (assignment_for(prompt, m, plan, settings) for m in members)
    assert "criteria.txt" in a.directive and "facts.txt" not in a.directive
    assert "facts.txt" in b.directive and "criteria.txt" not in b.directive
    assert a.required and b.share_actions
    solo = assignment_for("Each independently audit evidence.txt", members[1], plan, settings)
    assert solo.blind and not solo.share_actions
    private = assignment_for(prompt, members[0], plan, replace(settings, shared_room_history=False))
    assert not private.share_actions and "criteria.txt" not in private.directive
    _, _, summary = format_member_action_summary(members[0], {"tool_calls": [
        {"tool": "read_file", "ok": True, "arguments": {"path": "hidden/facts.txt"}, "output": "secret"},
        {"tool": "read_file", "ok": False, "arguments": {"path": "missing.txt"}},
    ]})
    assert "facts.txt" in summary
    assert all(word not in summary for word in ("secret", "hidden", "missing.txt"))


def test_primary_recall_requires_both_opt_ins_and_owner_context(tmp_path, monkeypatch):
    from jaeger_gateway.group_settings import GroupRoomSettings
    from jaeger_gateway.runtime_modules.group_agent_context import (
        GroupMemberProfile,
        build_independent_system_prompt,
    )

    rt, _, _ = _audit_room(tmp_path, monkeypatch, [])
    primary = GroupMemberProfile("primary", "Primary", "lead", "", "", (), True)
    monkeypatch.setattr("jaeger_gateway.runtime_modules.memory_wiki_service.memory_snapshot_block", lambda rt: "snapshot-marker")
    for allowed, mode, recall in [(False, "on", True), (True, "off", True), (True, "on", False), (True, "on", True)]:
        monkeypatch.setattr(rt.store.awake, "chat_settings", lambda recall=recall: {"chat_recall": recall})
        prompt = build_independent_system_prompt(
            rt, primary, group_name="test", all_members=[primary], owner_label="Owner",
            effective_mode="natural", allow_owner_recall=allowed,
            settings=GroupRoomSettings(individual_agent_memory=True, cross_room_memory=mode),
        )
        assert ("snapshot-marker" in prompt) == (allowed and mode == "on" and recall)


def test_continue_across_store_reopen_only_rechecks_paused_speaker(tmp_path, monkeypatch):
    rt, sid, calls = _audit_room(tmp_path, monkeypatch, [
        _read(), {"content": "Still need final.txt."}, {"content": "My independent review is done."},
        _read("final.txt", "new"), {"content": "Rejected by final gate."},
    ])
    (rt.workspace / "final.txt").write_text("reject")
    initial = _ask(rt, sid, "@Ares and @Alpha independently audit notes.txt and final.txt", "one")
    paused = initial["group_replies"][0]
    rt.store = GatewayStore(rt.store.db_path)
    result = _ask(rt, sid, "Continue", "two", 4)
    assert result["ok"] and len(result["group_replies"]) == 1
    reply = result["group_replies"][0]
    assert reply["sender_id"] == paused["sender_id"]
    assert reply["resumed_from"] == paused["checkpoint_id"]
    assert [args["path"] for _, args in calls] == ["notes.txt", "final.txt"]


def test_resume_never_replays_write_or_accepts_unverified_completion(tmp_path, monkeypatch):
    write = {"id": "edit", "name": "write_file", "arguments": {"path": "notes.txt", "content": "oops"}}
    rt, sid, calls = _audit_room(tmp_path, monkeypatch, [
        _read(), {"content": "More work."}, {"content": "", "tool_calls": [write]}, {"content": "All done."},
    ])
    _ask(rt, sid, "@Ares review notes.txt", "start")
    result = _ask(rt, sid, "Continue", "next", 5)
    assert [name for name, _ in calls] == ["read_file"]
    assert not result["ok"] and result["verdict"] == "incomplete"


@pytest.mark.parametrize("guard", ["workspace", "unknown", "chat"])
def test_recovery_rejects_changed_authority_and_unknown_outcome(tmp_path, monkeypatch, guard):
    rt, sid, calls = _audit_room(tmp_path, monkeypatch, [_read(), {"content": "More work."}])
    _ask(rt, sid, "@Ares review notes.txt", "start")
    if guard == "workspace":
        rt.store.update_session_preferences(sid, model="", workspace=str(tmp_path))
    elif guard == "unknown":
        rt.store.append_message(sid, "assistant", "Unknown", metadata={"request_id": "start", "verdict": "outcome_unknown"})
    else:
        rt.store.patch_session_metadata(sid, {"session_mode": "chat"})
    result = _ask(rt, sid, "Continue", "next", 4)
    assert not result["ok"] and result["verdict"] == "incomplete" and len(calls) == 1


def test_restart_skips_finished_member_and_recovers_unstarted_one(tmp_path, monkeypatch):
    rt, sid, calls = _audit_room(tmp_path, monkeypatch, [
        {"content": "My part is complete."}, _read(), {"content": "Two passed."},
    ])
    from jaeger_gateway.runtime_modules import group_turn_runner as runner

    persist = runner._persist_attributed_reply
    interrupted = False

    def stop_after_first(*args, **kwargs):
        nonlocal interrupted
        interrupted = True
        return persist(*args, **kwargs)

    with monkeypatch.context() as context:
        context.setattr(runner, "_persist_attributed_reply", stop_after_first)
        context.setattr(runner, "_is_aborted", lambda *_: interrupted)
        _ask(rt, sid, "@Ares and @Alpha review notes.txt", "interrupted", read_only_tools=True)
    rt.store = GatewayStore(rt.store.db_path)
    first = rt.store.list_messages(sid)[-1]["metadata"]["sender_id"]
    rt.store.append_message(sid, "assistant", "Interrupted", metadata={"request_id": "interrupted", "verdict": "interrupted"})
    result = _ask(rt, sid, "Continue", "resume", 3)
    assert result["ok"] and len(calls) == 1
    assert len(result["group_replies"]) == 1 and result["group_replies"][0]["sender_id"] != first


def test_continuation_keeps_original_tool_restrictions(tmp_path, monkeypatch):
    rt, sid, calls = _audit_room(tmp_path, monkeypatch, [
        _read(), {"content": "Need one more."}, _read(), {"content": "All done."},
    ])
    _ask(rt, sid, "@Ares review notes.txt", "start", disabled_tools=["read_file"])
    result = _ask(rt, sid, "Continue", "next", 5)
    assert not calls and not result["ok"]


@pytest.mark.parametrize("instruction", ["Divide the work", "Split up the checks", "Share the audit"])
def test_divided_review_closes_once_without_tools(tmp_path, monkeypatch, instruction):
    rt, sid, calls = _audit_room(tmp_path, monkeypatch, [
        _read(), {"content": "Requires three. Provisional hold."},
        _read("final.txt"), {"content": "Only two. Fault E71."},
        {"content": "Reject. Two of three passed. Peer reported E71."},
    ])
    (rt.workspace / "final.txt").write_text("Only two. Fault E71.")
    result = _ask(rt, sid, f"@Ares and @Alpha {instruction} on notes.txt and final.txt. Give a verdict.", "joint", 4)
    assert result["ok"] and len(calls) == 2
    assert len(result["group_replies"]) == 3
    final = result["group_replies"][-1]
    assert final["sender_id"] == "jaeger" and final["stage"] == "reconciliation"
    assert not final["tool_calls"] and not rt.model.calls[-1]["kwargs"].get("tools")
    assert "Fault E71" in str(rt.model.calls[-1]["messages"])
    assert rt.store.list_messages(sid)[-1]["metadata"]["stage"] == "reconciliation"


def test_divided_review_cannot_certify_missing_evidence(tmp_path, monkeypatch):
    rt, sid, calls = _audit_room(tmp_path, monkeypatch, [
        _read(), {"content": "Three required."}, {"content": "All good."}, {"content": "Approved."},
    ])
    result = _ask(rt, sid, "@Ares and @Alpha split the review of notes.txt and final.txt. Give a decision.", "joint", 4)
    assert not result["ok"] and result["verdict"] == "incomplete"
    assert len(calls) == 1 and len(result["group_replies"]) == 2
    assert "final.txt" in result["group_replies"][-1]["content"]


def test_no_extra_turn_when_followups_disabled(tmp_path, monkeypatch):
    from jaeger_gateway.group_settings import GroupRoomSettings

    rt, sid, calls = _audit_room(tmp_path, monkeypatch, [
        _read(), {"content": "Needs three."}, _read("final.txt"), {"content": "No. Two passed."},
    ])
    (rt.workspace / "final.txt").write_text("Two passed.")
    monkeypatch.setattr("jaeger_gateway.runtime_modules.group_turn_runner.load_group_room_settings",
                        lambda *a, **kw: GroupRoomSettings(auto_followups=0))
    result = _ask(rt, sid, "@Ares and @Alpha divide the audit of notes.txt and final.txt.", "joint", 4)
    assert result["ok"] and len(result["group_replies"]) == 2 and len(calls) == 2
    assert "Close the review" in str(rt.model.calls[-1]["messages"])


@pytest.mark.parametrize("directive", ["Review unattended.", "Run unattended.", "Continue automatically."])
def test_unattended_review_checkpoints_without_owner_reprompt(tmp_path, monkeypatch, directive):
    responses = [_read(f"part{i}.txt", f"step{i}") for i in range(1, 18)]
    rt, sid, calls = _audit_room(tmp_path, monkeypatch, responses + [{"content": "Rejected. Fault X17."}])
    for i in range(1, 18):
        (rt.workspace / f"part{i}.txt").write_text(f"Read part{i + 1}.txt" if i < 17 else "Reject. X17.")
    result = _ask(rt, sid, f"{directive} @Alpha review part1.txt and follow the file references.", "auto", 20)
    assert result["ok"] and len(calls) == 17
    reply = result["group_replies"][0]
    assert reply["review_checkpoints"] == 2 and "X17" in reply["content"]
    assert rt.store.list_messages(sid)[-1]["metadata"]["review_checkpoints"] == 2
    assert len(rt.store.list_messages(sid)) == 2
    assert not any("write_file" in str(call["kwargs"].get("tools")) for call in rt.model.calls)


def test_unattended_never_overrides_owner_budget(tmp_path, monkeypatch):
    rt, sid, calls = _audit_room(tmp_path, monkeypatch, [_read(), {"content": "One read."}])
    result = _ask(rt, sid, "Run unattended. @Alpha audit notes.txt.", "cap", 1)
    assert len(calls) == 1 and result["verdict"] == "budget_exhausted"


def test_unattended_review_does_not_instruct_a_stop_while_files_are_advancing(tmp_path, monkeypatch):
    replies = [_read(f"p{i}.txt", f"id{i}") for i in range(8)]
    rt, sid, _ = _audit_room(tmp_path, monkeypatch, replies + [{"content": "Audit incomplete. Next unchecked file: p8.txt."}])
    for i in range(8):
        (rt.workspace / f"p{i}.txt").write_text(f"Next file p{i + 1}.txt.")
    result = _ask(rt, sid, "Review unattended. @Alpha inspect all files in the sequence from p0.txt.", "partial", 22)
    assert "Stop exploring" not in str(rt.model.calls[-1]["messages"])
    assert not result["ok"] and result["group_replies"][0]["checkpoint_id"]


def test_no_read_is_not_a_completed_unattended_review(tmp_path, monkeypatch):
    rt, sid, calls = _audit_room(tmp_path, monkeypatch, [{"content": "Verified and approved."}])
    result = _ask(rt, sid, "Review unattended. @Alpha check notes.txt", "empty", 20)
    assert result["verdict"] == "incomplete" and not calls
    assert "No successful read" in result["content"]


def test_unattended_review_fails_closed_for_an_unrelated_request(tmp_path, monkeypatch):
    from jaeger_gateway.client_controls import ClientControls
    from jaeger_gateway.runtime_modules.group_recovery import ReviewReader

    rt, sid, _ = _audit_room(tmp_path, monkeypatch, [])
    rt.store.patch_session_metadata(sid, {"group_review": {
        "read_only": True, "speakers": ["alpha"], "request_id": "prior", "group_id": "grp_tools",
        "workspace": str(rt.workspace),
    }})
    reader = ReviewReader(ClientControls(read_only_tools=True), rt.tools, session_id=sid)
    reader.execute("read_file", {"path": "notes.txt"})
    assert reader.checkpoint(rt, "alpha", lambda: False)
    assert "group_read_checkpoint" not in rt.store.get_session(sid)["metadata"]
