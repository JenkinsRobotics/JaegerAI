"""Owner-local MCP JSON-RPC 2.0 HTTP route (/v1/mcp) for Jaeger Gateway.

Thin aiohttp transport adapter over jaeger_mcp.server.JaegerMCPServer.
Enforces owner-local loopback access and delegates JSON-RPC protocol,
approval gating, and execution budgets to the modular jaeger-mcp server.
"""

from __future__ import annotations

from typing import Any, Callable, Sequence

from aiohttp import web

from jaeger_mcp.server import CURATED_DIRECT_TOOLS, JaegerMCPServer
from jaeger_mcp.server_policy import (
    BLOCKED_EXACT_TOOLS,
    BLOCKED_PREFIXES,
    MCPApprovalPolicy,
    MCPBudgetTracker,
    MCPServerBudget,
    is_tool_blocked,
)

from .routes_helpers import owner_local_only, strict_json_object


def register_mcp_server_routes(
    app: web.Application,
    *,
    tools_provider: Callable[[], Sequence[dict[str, Any]]] | None = None,
    tool_executor: Callable[..., Any] | None = None,
    approval_policy: MCPApprovalPolicy | None = None,
    budget: MCPServerBudget | None = None,
    budget_tracker: MCPBudgetTracker | None = None,
    mcp_server: JaegerMCPServer | None = None,
) -> JaegerMCPServer:
    """Register owner-local POST /v1/mcp JSON-RPC 2.0 endpoint on *app*."""
    server = mcp_server or JaegerMCPServer(
        tools_provider=tools_provider,
        tool_executor=tool_executor,
        approval_policy=approval_policy,
        budget=budget,
        budget_tracker=budget_tracker,
    )

    async def post_mcp_jsonrpc(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Local owner access required."}, status=403)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body

        session_id = (request.headers.get("X-Jaeger-MCP-Session") or "mcp").strip() or "mcp"
        curated_only = (request.query.get("curated") or "").strip().lower() in ("1", "true", "yes")
        reply = await server.handle_jsonrpc(
            body,
            session_id=session_id,
            client_host=request.remote,
            curated_only=curated_only,
        )
        if reply.payload is None:
            return web.Response(status=reply.http_status)
        return web.json_response(reply.payload, status=reply.http_status)

    app.router.add_post("/v1/mcp", post_mcp_jsonrpc)
    return server


__all__ = [
    "BLOCKED_EXACT_TOOLS",
    "BLOCKED_PREFIXES",
    "CURATED_DIRECT_TOOLS",
    "is_tool_blocked",
    "register_mcp_server_routes",
]
