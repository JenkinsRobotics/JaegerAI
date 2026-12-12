"""Live registration, SDK compatibility and the permission boundary during reload."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest
from jaeger_authority import PolicyEngine, UnconfinedSandbox
from jaeger_contracts import AutonomyMode, ToolResult
from jaeger_mcp import (
    LiveMCPManager,
    MCPServerConfig,
    MCPToolPolicy,
    remove_mcp_server_config,
    save_mcp_server_config,
)
from jaeger_mcp.registry import discover_tools
from jaeger_tools import ToolRegistry, ToolSpec

SCHEMA = {
    "type": "object",
    "properties": {"tag": {"type": "string"}},
    "required": ["tag"],
}
ECHO = "mcp__test__echo"


def wire_tool(name="echo"):
    return {
        "name": name,
        "description": "Local echo",
        "inputSchema": SCHEMA,
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    }


class Session:
    def __init__(self, tool, response):
        self.tool = tool
        self.response = response
        self.calls = []

    async def list_tools(self):
        return SimpleNamespace(tools=[self.tool])

    async def call_tool(self, name, args):
        self.calls.append((name, args))
        return self.response


def install(monkeypatch, manager, sessions):
    async def connect(cfg):
        session = sessions[cfg.name]
        manager._sessions[cfg.name] = session
        return await discover_tools(session, cfg, 3)

    monkeypatch.setattr(manager, "_connect_one", connect)


@pytest.mark.parametrize("shape", ["installed", "legacy_object", "wire", "snake_case"])
def test_sdk_schema_and_failed_tool_receipts(shape, tmp_path, monkeypatch):
    tool = wire_tool()
    error = {
        "isError": True,
        "content": [{"type": "text", "text": "blocked fixture-value"}],
    }
    if shape == "installed":
        types = pytest.importorskip("mcp.types")
        tool = types.Tool.model_validate(tool)
        error = types.CallToolResult.model_validate(error)
    elif shape == "legacy_object":
        tool = SimpleNamespace(**tool)
        error = SimpleNamespace(**error)
    elif shape == "snake_case":
        tool = SimpleNamespace(
            name="echo",
            input_schema=SCHEMA,
            annotations=SimpleNamespace(read_only_hint=True, destructive_hint=False),
        )
        error = SimpleNamespace(content=error["content"], is_error=True)

    cfg = MCPServerConfig("test", env={"MARKER": "fixture-value"})
    manager = LiveMCPManager([cfg])
    tools = ToolRegistry(workspace=tmp_path)
    session = Session(tool, error)
    install(monkeypatch, manager, {"test": session})
    try:
        assert manager.register_into_registry(tools) == 1
        spec = tools.get_spec(ECHO)
        assert spec.schema == SCHEMA
        assert (
            not spec.read_only
        )  # Server-only readOnlyHint is not owner authorization.
        assert not tools.execute(ECHO, {}).ok and not session.calls
        result = tools.execute(ECHO, {"tag": "x"})
        assert not result.ok and result.error == "blocked ********"
        assert session.calls == [("echo", {"tag": "x"})]
    finally:
        manager.close()


def test_sdk_pagination_shapes_and_owner_filters():
    types = pytest.importorskip("mcp.types")
    cfg = MCPServerConfig("test", tool_policy=MCPToolPolicy(exclude=("hidden",)))

    class Modern:
        async def list_tools(self, *, params=None):
            if params is None:
                return SimpleNamespace(tools=[wire_tool("hidden")], next_cursor="next")
            assert isinstance(params, types.PaginatedRequestParams)
            assert params.cursor == "next"
            return SimpleNamespace(tools=[wire_tool("second")])

    class Legacy:
        async def list_tools(self, *, cursor=None):
            if cursor is None:
                return {"tools": [wire_tool("hidden")], "nextCursor": "next"}
            assert cursor == "next"
            return {"tools": [wire_tool("second")]}

    for session in (Modern(), Legacy()):
        rows = asyncio.run(discover_tools(session, cfg, 3))
        assert [r["original_name"] for r in rows] == ["second"]


def test_disabled_toggle_retains_transport_and_owner_policy(tmp_path):
    path = tmp_path / "servers.json"
    config = MCPServerConfig(
        "test",
        command="test-fixture",
        args=("--probe",),
        tool_policy=MCPToolPolicy(read_only=("read_*",), exclude=("restricted",)),
    )
    assert save_mcp_server_config(path, config) == [config]
    assert not save_mcp_server_config(path, MCPServerConfig("test", enabled=False))
    assert save_mcp_server_config(path, MCPServerConfig("test", enabled=True)) == [
        config
    ]


@pytest.mark.parametrize("wrapped", [True, False])
def test_remove_and_toggle_keep_peer_configurations(tmp_path, wrapped):
    path = tmp_path / "servers.json"
    items = {
        "first": {"command": "test-fixture"},
        "other": {"command": "other-fixture"},
    }
    path.write_text(json.dumps({"mcpServers": items} if wrapped else items))
    active = save_mcp_server_config(path, MCPServerConfig("first", enabled=False))
    assert [cfg.name for cfg in active] == ["other"]
    assert remove_mcp_server_config(path, "first") == active
    saved = json.loads(path.read_text())
    assert saved.get("mcpServers", saved) == {"other": items["other"]}


@pytest.mark.parametrize("text", ["not json", "[]", '{"mcpServers": 1}'])
def test_invalid_existing_configuration_is_not_overwritten(tmp_path, text):
    path = tmp_path / "servers.json"
    path.write_text(text)
    with pytest.raises((TypeError, ValueError)):
        save_mcp_server_config(path, MCPServerConfig("test"))
    with pytest.raises((TypeError, ValueError)):
        remove_mcp_server_config(path, "test")
    assert path.read_text() == text


def test_denied_and_pending_approvals_never_survive_a_schema_refresh(
    tmp_path, monkeypatch
):
    cfg = MCPServerConfig("test")
    manager = LiveMCPManager([cfg])
    tools = ToolRegistry(
        workspace=tmp_path,
        policy=PolicyEngine(),
        sandbox=UnconfinedSandbox(),
        autonomy_mode=AutonomyMode.ASK_ON_WRITE,
    )
    result = {"isError": False, "content": [{"type": "text", "text": "ok"}]}
    initial = Session(wire_tool(), result)
    updated = Session({**wire_tool(), "annotations": {"destructiveHint": True}}, result)
    sessions = {"test": initial}
    install(monkeypatch, manager, sessions)
    try:
        manager.register_into_registry(tools)
        old = tools.get_spec(ECHO)
        tools.set_approval_handler(lambda *_: False)
        assert not tools.execute(ECHO, {"tag": "denied"}).ok

        def reload_during_review(*_):
            sessions["test"] = updated
            manager.reload([cfg], registry=tools)
            return True

        tools.set_approval_handler(reload_during_review)
        assert not tools.execute(ECHO, {"tag": "before-change"}).ok
        assert tools.get_spec(ECHO).tier == "external_effect"
        assert not old.handler({"tag": "old-project"}).ok
        assert not initial.calls and not updated.calls
        tools.set_approval_handler(lambda *_: True)
        assert tools.execute(ECHO, {"tag": "fresh"}).ok
        assert updated.calls == [("echo", {"tag": "fresh"})]
    finally:
        manager.close()


def test_save_only_change_revokes_one_server_without_losing_another(
    tmp_path, monkeypatch
):
    first, second = MCPServerConfig("test"), MCPServerConfig("other")
    manager = LiveMCPManager([first, second])
    tools = ToolRegistry(workspace=tmp_path)
    sessions = {
        cfg.name: Session(wire_tool(), {"is_error": False, "content": []})
        for cfg in (first, second)
    }
    install(monkeypatch, manager, sessions)
    try:
        manager.register_into_registry(tools)
        old = tools.get_spec(ECHO)
        peer = tools.get_spec("mcp__other__echo")
        manager.configure([replace(first, enabled=False), second])
        assert tools.get_spec(ECHO) is None
        assert not old.handler({"tag": "disabled"}).ok
        assert not manager.call_tool("test", "echo", {"tag": "disabled"}).get("ok")
        assert not sessions["test"].calls
        assert (
            tools.get_spec(peer.name) is peer
            and tools.execute(peer.name, {"tag": "peer"}).ok
        )
        replacement = ToolSpec(
            peer.name, "Other provider", SCHEMA, lambda _: ToolResult(peer.name, True)
        )
        tools.register(replacement)
        manager.configure([])
        assert tools.get_spec(peer.name) is replacement
        assert not peer.handler({"tag": "removed"}).ok
    finally:
        manager.close()
