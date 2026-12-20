"""Integration tests for the owner-local Jaeger Gateway POST /v1/mcp route."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Mapping

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.routes_helpers import ACTOR_KEY, SCOPES_KEY
from jaeger_gateway.routes_mcp_server import register_mcp_server_routes
from jaeger_mcp.server_policy import MCPApprovalPolicy, MCPServerBudget


@dataclass(frozen=True)
class FakeToolResult:
    tool_name: str
    ok: bool
    output: str = ""
    error: str | None = None
    truncated: bool = False
    offload_path: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)


SAMPLE_TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_mail",
        "description": "List Apple Mail messages.",
        "schema": {"type": "object", "properties": {"mailbox": {"type": "string"}}},
        "read_only": True,
    },
    {
        "name": "wiki_knowledge",
        "description": "Query the local Jaeger wiki.",
        "schema": {"type": "object", "properties": {"query": {"type": "string"}}},
        "read_only": True,
    },
    {
        "name": "apple_calendar",
        "description": "Read or create macOS Calendar events.",
        "schema": {
            "type": "object",
            "properties": {"action": {"type": "string"}},
            "required": ["action"],
        },
        "read_only": False,
    },
    {
        "name": "mcp__shared-brain__brain_search",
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


def _make_app(
    *,
    actor: str = "owner:loopback",
    approval_policy: MCPApprovalPolicy | None = None,
    budget: MCPServerBudget | None = None,
) -> tuple[web.Application, list[tuple[str, dict[str, Any], str]]]:
    calls: list[tuple[str, dict[str, Any], str]] = []

    def fake_executor(name: str, arguments: Mapping[str, Any], *, actor: str = "owner:local", session_id: str = "mcp") -> FakeToolResult:
        calls.append((name, dict(arguments), session_id))
        if name == "list_mail":
            return FakeToolResult(tool_name=name, ok=True, output=json.dumps({"mailbox": arguments.get("mailbox", "INBOX")}))
        if name == "wiki_knowledge":
            return FakeToolResult(tool_name=name, ok=True, output=f"wiki:{arguments.get('query', '')}")
        if name == "apple_calendar":
            return FakeToolResult(tool_name=name, ok=True, output=json.dumps({"action": arguments.get("action")}))
        return FakeToolResult(tool_name=name, ok=False, error=f"Unknown tool: {name}")

    @web.middleware
    async def auth_mw(request: web.Request, handler: Any) -> web.StreamResponse:
        request[ACTOR_KEY] = actor
        request[SCOPES_KEY] = frozenset({"*"}) if actor.startswith("owner:") else frozenset({"read"})
        return await handler(request)

    app = web.Application(middlewares=[auth_mw])
    register_mcp_server_routes(
        app,
        tools_provider=lambda: list(SAMPLE_TOOLS),
        tool_executor=fake_executor,
        approval_policy=approval_policy,
        budget=budget,
    )
    return app, calls


@pytest.mark.asyncio
async def test_non_owner_rejected_on_v1_mcp() -> None:
    app, calls = _make_app(actor="lan:guest")
    async with TestClient(TestServer(app)) as client:
        res = await client.post("/v1/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert res.status == 403
    assert calls == []


@pytest.mark.asyncio
async def test_v1_mcp_lifecycle_read_only_and_approval_gate() -> None:
    app, calls = _make_app()
    async with TestClient(TestServer(app)) as client:
        # initialize
        init_res = await client.post("/v1/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        assert init_res.status == 200
        assert (await init_res.json())["result"]["serverInfo"]["name"] == "jaeger-tools"

        # notification -> 202
        notif_res = await client.post("/v1/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"})
        assert notif_res.status == 202

        # tools/list returns full non-blocked catalog + meta tools
        list_res = await client.post("/v1/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        assert list_res.status == 200
        names = [t["name"] for t in (await list_res.json())["result"]["tools"]]
        assert "list_mail" in names
        assert "wiki_knowledge" in names
        assert "apple_calendar" in names
        assert "jaeger_list_tools" in names
        assert "jaeger_call_tool" in names
        assert "mcp__shared-brain__brain_search" not in names
        assert "gateway_restart" not in names

        # tools/list?curated=1 narrows to curated tools + meta tools
        cur_res = await client.post("/v1/mcp?curated=1", json={"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
        cur_names = [t["name"] for t in (await cur_res.json())["result"]["tools"]]
        assert "list_mail" in cur_names
        assert "wiki_knowledge" not in cur_names

        # read-only tool succeeds
        ro_res = await client.post(
            "/v1/mcp",
            headers={"X-Jaeger-MCP-Session": "hermes-session"},
            json={"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "list_mail", "arguments": {"mailbox": "Sent"}}},
        )
        assert ro_res.status == 200
        ro_body = await ro_res.json()
        assert ro_body["result"]["isError"] is False
        assert json.loads(ro_body["result"]["content"][0]["text"])["mailbox"] == "Sent"
        assert calls == [("list_mail", {"mailbox": "Sent"}, "hermes-session")]

        # mutating tool (apple_calendar read_only=False) is approval-gated by default
        mut_res = await client.post(
            "/v1/mcp",
            json={"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "apple_calendar", "arguments": {"action": "create"}}},
        )
        assert mut_res.status == 200
        mut_body = await mut_res.json()
        assert mut_body["result"]["isError"] is True
        err_payload = json.loads(mut_body["result"]["content"][0]["text"])
        assert err_payload["code"] == "approval_required"
        assert err_payload["requires_approval"] is True
        assert len(calls) == 1


@pytest.mark.asyncio
async def test_v1_mcp_budget_and_preapproved_mutating_tool() -> None:
    app, calls = _make_app(
        approval_policy=MCPApprovalPolicy(approved_mutating_tools=frozenset({"apple_calendar"})),
        budget=MCPServerBudget(max_calls_per_minute=2, max_calls_per_session=2),
    )
    async with TestClient(TestServer(app)) as client:
        hdr = {"X-Jaeger-MCP-Session": "budget-sess"}
        r1 = await client.post(
            "/v1/mcp",
            headers=hdr,
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "apple_calendar", "arguments": {"action": "list"}}},
        )
        assert (await r1.json())["result"]["isError"] is False

        r2 = await client.post(
            "/v1/mcp",
            headers=hdr,
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "wiki_knowledge", "arguments": {"query": "hi"}}},
        )
        assert (await r2.json())["result"]["isError"] is False

        r3 = await client.post(
            "/v1/mcp",
            headers=hdr,
            json={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "wiki_knowledge", "arguments": {"query": "over"}}},
        )
        r3_body = await r3.json()
        assert r3_body["result"]["isError"] is True
        assert json.loads(r3_body["result"]["content"][0]["text"])["code"] == "session_budget_exceeded"
    assert len(calls) == 2

