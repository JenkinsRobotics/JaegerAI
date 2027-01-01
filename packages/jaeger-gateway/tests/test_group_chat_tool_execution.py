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
