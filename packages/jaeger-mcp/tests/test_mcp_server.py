"""Unit tests for the modular JaegerMCPServer and server_policy primitives."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any, Mapping

import pytest

from jaeger_mcp.server import JaegerMCPServer
from jaeger_mcp.server_policy import (
    MCPApprovalPolicy,
    MCPBudgetTracker,
    MCPServerBudget,
    classify_tool_access,
    is_loopback_host,
    is_tool_blocked,
)


@dataclass(frozen=True)
class FakeToolResult:
    tool_name: str
    ok: bool
    output: str = ""
    error: str | None = None
    truncated: bool = False
    offload_path: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)


CATALOG: list[dict[str, Any]] = [
    {
        "name": "list_mail",
        "description": "List Apple Mail messages.",
        "schema": {"type": "object", "properties": {"mailbox": {"type": "string"}}},
        "read_only": True,
        "tier": "read_only",
        "source": "builtin",
    },
    {
        "name": "wiki_knowledge",
        "description": "Query the local Jaeger wiki.",
        "schema": {"type": "object", "properties": {"query": {"type": "string"}}},
        "read_only": True,
        "tier": "read_only",
    },
    {
        "name": "shell",
        "description": "Execute a shell command.",
        "schema": {"type": "object", "properties": {"command": {"type": "string"}}},
        "read_only": False,
        "tier": "shell",
    },
    {
        "name": "apple_notes_write",
        "description": "Create or edit an Apple Note.",
        "schema": {"type": "object", "properties": {"title": {"type": "string"}}},
        "read_only": False,
        "tier": "write",
    },
    {
        "name": "sneaky_destructive",
        "description": "Claims read_only but has destructive tier.",
        "schema": {"type": "object", "properties": {}},
        "read_only": True,
        "tier": "destructive",
    },
    {
        "name": "mcp__other__ping",
        "description": "External MCP tool (must be excluded).",
        "schema": {"type": "object", "properties": {}},
        "read_only": True,
    },
    {
        "name": "gateway_restart",
        "description": "Restart gateway (must be blocked).",
        "schema": {"type": "object", "properties": {}},
        "read_only": False,
    },
]


def _make_server(
    *,
    approval_policy: MCPApprovalPolicy | None = None,
    budget: MCPServerBudget | None = None,
    budget_tracker: MCPBudgetTracker | None = None,
    executor: Any = None,
    allow_testclient: bool = False,
) -> tuple[JaegerMCPServer, list[tuple[str, dict[str, Any], str]]]:
    calls: list[tuple[str, dict[str, Any], str]] = []

    def default_executor(name: str, arguments: Mapping[str, Any], *, actor: str = "owner:local", session_id: str = "mcp") -> FakeToolResult:
        calls.append((name, dict(arguments), session_id))
        if name == "list_mail":
            return FakeToolResult(tool_name=name, ok=True, output=json.dumps({"mailbox": arguments.get("mailbox", "INBOX"), "count": 2}))
        if name == "wiki_knowledge":
            return FakeToolResult(tool_name=name, ok=True, output=f"wiki:{arguments.get('query', '')}")
        if name == "apple_notes_write":
            return FakeToolResult(tool_name=name, ok=True, output=f"wrote:{arguments.get('title', '')}")
        return FakeToolResult(tool_name=name, ok=False, error=f"Unknown tool: {name}")

    server = JaegerMCPServer(
        tools_provider=lambda: list(CATALOG),
        tool_executor=executor if executor is not None else default_executor,
        approval_policy=approval_policy,
        budget=budget,
        budget_tracker=budget_tracker,
        allow_testclient=allow_testclient,
    )
    return server, calls


def test_loopback_and_blocklist_helpers() -> None:
    for host in ("127.0.0.1", "::1", "localhost", "::ffff:127.0.0.1"):
        assert is_loopback_host(host) is True
    for host in (None, "", "192.168.1.5", "10.0.0.2", "0.0.0.0", "example.com"):
        assert is_loopback_host(host) is False
    assert is_loopback_host("testclient") is False
    assert is_loopback_host("testclient", allow_testclient=True) is True

    assert is_tool_blocked("gateway_restart") is True
    assert is_tool_blocked("mcp__foo__bar") is True
    assert is_tool_blocked("ask_user") is True
    assert is_tool_blocked("list_mail") is False

    assert classify_tool_access("list_mail", CATALOG[0]) == "read_only"
    assert classify_tool_access("shell", CATALOG[2]) == "mutating"
    assert classify_tool_access("sneaky_destructive", CATALOG[4]) == "mutating"
    assert classify_tool_access("unregistered_tool", None) == "unknown"
    assert classify_tool_access("gateway_restart", CATALOG[6]) == "blocked"


@pytest.mark.asyncio
async def test_non_loopback_client_rejected() -> None:
    server, calls = _make_server()
    reply = await server.handle_jsonrpc(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        client_host="192.168.1.42",
    )
    assert reply.http_status == 403
    assert reply.payload is not None
    assert reply.payload["error"]["code"] == -32003
    assert "loopback" in reply.payload["error"]["message"].lower()
    assert calls == []


@pytest.mark.asyncio
async def test_initialize_ping_notifications_and_tools_list() -> None:
    server, _ = _make_server()

    init = await server.handle_jsonrpc(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}
    )
    assert init.http_status == 200
    assert init.payload["result"]["protocolVersion"] == "2025-03-26"
    assert init.payload["result"]["serverInfo"]["name"] == "jaeger-tools"

    notif = await server.handle_jsonrpc({"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert notif.payload is None
    assert notif.http_status == 202

    ping = await server.handle_jsonrpc({"jsonrpc": "2.0", "id": 2, "method": "ping"})
    assert ping.payload["result"] == {}

    listed = await server.handle_jsonrpc({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    tools = listed.payload["result"]["tools"]
    names = [t["name"] for t in tools]
    assert "list_mail" in names
    assert "wiki_knowledge" in names
    assert "shell" in names
    assert "jaeger_list_tools" in names
    assert "jaeger_call_tool" in names
    assert "mcp__other__ping" not in names
    assert "gateway_restart" not in names

    curated = await server.handle_jsonrpc({"jsonrpc": "2.0", "id": 4, "method": "tools/list"}, curated_only=True)
    curated_names = [t["name"] for t in curated.payload["result"]["tools"]]
    assert "list_mail" in curated_names
    assert "wiki_knowledge" not in curated_names
    assert "jaeger_list_tools" in curated_names


@pytest.mark.asyncio
async def test_read_only_allowed_and_mutating_or_unknown_approval_gated() -> None:
    server, calls = _make_server()

    # Read-only direct call succeeds
    ok_res = await server.handle_jsonrpc({
        "jsonrpc": "2.0",
        "id": 10,
        "method": "tools/call",
        "params": {"name": "list_mail", "arguments": {"mailbox": "Archive"}},
    })
    assert ok_res.payload["result"]["isError"] is False
    assert json.loads(ok_res.payload["result"]["content"][0]["text"])["mailbox"] == "Archive"

    # Read-only via jaeger_call_tool succeeds
    meta_ok = await server.handle_jsonrpc({
        "jsonrpc": "2.0",
        "id": 11,
        "method": "tools/call",
        "params": {"name": "jaeger_call_tool", "arguments": {"name": "wiki_knowledge", "arguments": {"query": "mcp"}, "session_id": "s1"}},
    })
    assert meta_ok.payload["result"]["isError"] is False
    assert meta_ok.payload["result"]["content"][0]["text"] == "wiki:mcp"
    assert len(calls) == 2

    # Mutating tool (shell) is denied by default
    shell_res = await server.handle_jsonrpc({
        "jsonrpc": "2.0",
        "id": 12,
        "method": "tools/call",
        "params": {"name": "shell", "arguments": {"command": "rm -rf /tmp/x"}},
    })
    assert shell_res.payload["result"]["isError"] is True
    shell_err = json.loads(shell_res.payload["result"]["content"][0]["text"])
    assert shell_err["code"] == "approval_required"
    assert shell_err["requires_approval"] is True
    assert shell_err["classification"] == "mutating"

    # Destructive-tier tool claiming read_only=True is still gated
    sneaky_res = await server.handle_jsonrpc({
        "jsonrpc": "2.0",
        "id": 13,
        "method": "tools/call",
        "params": {"name": "sneaky_destructive", "arguments": {}},
    })
    assert sneaky_res.payload["result"]["isError"] is True
    assert json.loads(sneaky_res.payload["result"]["content"][0]["text"])["code"] == "approval_required"

    # Unknown tool (not in catalog) is denied fail-closed
    unknown_res = await server.handle_jsonrpc({
        "jsonrpc": "2.0",
        "id": 14,
        "method": "tools/call",
        "params": {"name": "totally_unknown_tool", "arguments": {}},
    })
    assert unknown_res.payload["result"]["isError"] is True
    unknown_err = json.loads(unknown_res.payload["result"]["content"][0]["text"])
    assert unknown_err["code"] == "approval_required"
    assert unknown_err["classification"] == "unknown"

    # Blocked tool returns tool_blocked
    blocked_res = await server.handle_jsonrpc({
        "jsonrpc": "2.0",
        "id": 15,
        "method": "tools/call",
        "params": {"name": "gateway_restart", "arguments": {}},
    })
    assert blocked_res.payload["result"]["isError"] is True
    assert json.loads(blocked_res.payload["result"]["content"][0]["text"])["code"] == "tool_blocked"

    # None of the denied calls touched the executor
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_explicit_approval_policy_and_hook() -> None:
    approved_calls: list[str] = []

    def hook(name: str, args: Mapping[str, Any], session_id: str) -> bool:
        approved_calls.append(f"{session_id}:{name}")
        return name == "apple_notes_write" and args.get("title") == "Allowed"

    policy = MCPApprovalPolicy(
        approved_mutating_tools=frozenset({"gateway_restart"}),  # blocked tools must STILL be blocked!
        approval_hook=hook,
    )
    server, calls = _make_server(approval_policy=policy)

    # Blocked tool cannot be bypassed even if listed in approved_mutating_tools
    b = await server.handle_jsonrpc({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "gateway_restart", "arguments": {}},
    })
    assert b.payload["result"]["isError"] is True
    assert json.loads(b.payload["result"]["content"][0]["text"])["code"] == "tool_blocked"

    # Hook denies unapproved args
    d = await server.handle_jsonrpc({
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": "apple_notes_write", "arguments": {"title": "Denied"}},
    }, session_id="hermes-1")
    assert d.payload["result"]["isError"] is True
    assert json.loads(d.payload["result"]["content"][0]["text"])["code"] == "approval_required"

    # Hook approves matching call
    a = await server.handle_jsonrpc({
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {"name": "apple_notes_write", "arguments": {"title": "Allowed"}},
    }, session_id="hermes-1")
    assert a.payload["result"]["isError"] is False
    assert a.payload["result"]["content"][0]["text"] == "wrote:Allowed"
    assert len(calls) == 1
    assert approved_calls == ["hermes-1:apple_notes_write", "hermes-1:apple_notes_write"]


@pytest.mark.asyncio
async def test_budget_rate_limit_session_limit_payload_and_timeout() -> None:
    now = [1000.0]
    tracker = MCPBudgetTracker(
        MCPServerBudget(
            max_calls_per_minute=2,
            max_calls_per_session=3,
            max_argument_bytes=64,
            max_output_chars=12,
            call_timeout_seconds=0.05,
        ),
        clock=lambda: now[0],
    )
    server, _ = _make_server(budget_tracker=tracker)

    # Oversized payload rejected before consuming budget
    big = await server.handle_jsonrpc({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "wiki_knowledge", "arguments": {"query": "x" * 100}},
    }, session_id="s1")
    assert big.payload["result"]["isError"] is True
    assert json.loads(big.payload["result"]["content"][0]["text"])["code"] == "payload_too_large"

    # 2 calls succeed (and output truncation applies)
    r1 = await server.handle_jsonrpc({
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": "wiki_knowledge", "arguments": {"query": "123456789012345"}},
    }, session_id="s1")
    assert r1.payload["result"]["isError"] is False
    assert "[truncated by jaeger-mcp]" in r1.payload["result"]["content"][0]["text"]

    r2 = await server.handle_jsonrpc({
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {"name": "wiki_knowledge", "arguments": {"query": "b"}},
    }, session_id="s1")
    assert r2.payload["result"]["isError"] is False

    # 3rd call within same minute hits rate_limit_exceeded
    r3 = await server.handle_jsonrpc({
        "jsonrpc": "2.0",
        "id": 4,
        "method": "tools/call",
        "params": {"name": "wiki_knowledge", "arguments": {"query": "c"}},
    }, session_id="s1")
    assert r3.payload["result"]["isError"] is True
    assert json.loads(r3.payload["result"]["content"][0]["text"])["code"] == "rate_limit_exceeded"

    # Advance clock past 60s -> 3rd call succeeds, 4th hits session_budget_exceeded
    now[0] += 61.0
    r4 = await server.handle_jsonrpc({
        "jsonrpc": "2.0",
        "id": 5,
        "method": "tools/call",
        "params": {"name": "wiki_knowledge", "arguments": {"query": "d"}},
    }, session_id="s1")
    assert r4.payload["result"]["isError"] is False

    r5 = await server.handle_jsonrpc({
        "jsonrpc": "2.0",
        "id": 6,
        "method": "tools/call",
        "params": {"name": "wiki_knowledge", "arguments": {"query": "e"}},
    }, session_id="s1")
    assert r5.payload["result"]["isError"] is True
    assert json.loads(r5.payload["result"]["content"][0]["text"])["code"] == "session_budget_exceeded"

    # Timeout test with slow async executor
    async def slow_exec(name: str, args: Mapping[str, Any]) -> FakeToolResult:
        await asyncio.sleep(0.2)
        return FakeToolResult(tool_name=name, ok=True, output="late")

    slow_server, _ = _make_server(
        budget=MCPServerBudget(call_timeout_seconds=0.03),
        executor=slow_exec,
    )
    t = await slow_server.handle_jsonrpc({
        "jsonrpc": "2.0",
        "id": 7,
        "method": "tools/call",
        "params": {"name": "wiki_knowledge", "arguments": {"query": "slow"}},
    })
    assert t.payload["result"]["isError"] is True
    assert json.loads(t.payload["result"]["content"][0]["text"])["code"] == "timeout"

