#!/usr/bin/env python3
"""Read-only stdio MCP adapter that lists the live JaegerAI gateway's tools.

Hermes (config-only MCP client) launches this on demand over stdio. It fronts the
live Jaeger gateway on loopback and exposes discovery/listing of Jaeger's tools
(tools/list plus the jaeger_list_tools meta tool). It never executes Jaeger
tools: any other tools/call is refused, so the bridge stays read-only.

Environment:
  JAEGER_GATEWAY_URL  loopback gateway base URL (default http://127.0.0.1:33418)
"""
from __future__ import annotations

import json
import os
import sys
import urllib.parse
import urllib.request
from typing import Any, Mapping

SERVER_NAME = "jaeger-gateway-tools"
SERVER_VERSION = "0.1.0"
PROTOCOL_VERSION = "2024-11-05"
DEFAULT_GATEWAY = "http://127.0.0.1:33418"
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}

LIST_TOOL: dict[str, Any] = {
    "name": "jaeger_list_tools",
    "description": (
        "List the tools registered in the live JaegerAI gateway (read-only). "
        "Optional 'query' filters by case-insensitive substring of name or description; "
        "'read_only_only' limits results to tools marked read_only."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "read_only_only": {"type": "boolean", "default": False},
        },
    },
    "annotations": {"readOnlyHint": True},
}


def gateway_base() -> str:
    url = (os.environ.get("JAEGER_GATEWAY_URL") or DEFAULT_GATEWAY).rstrip("/")
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "http" or (parts.hostname or "") not in LOOPBACK_HOSTS:
        raise ValueError("refusing non-loopback gateway URL: %r" % (url,))
    return url


def fetch_tools(timeout: float = 6.0) -> list[dict[str, Any]]:
    req = urllib.request.Request(gateway_base() + "/v1/tools", headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read())
    tools = data.get("tools") if isinstance(data, Mapping) else None
    return [t for t in (tools or []) if isinstance(t, Mapping) and t.get("name")]


def to_mcp_tool(item: Mapping[str, Any]) -> dict[str, Any]:
    schema = item.get("schema")
    if not isinstance(schema, Mapping) or schema.get("type") != "object":
        schema = {"type": "object", "properties": {}}
    tool: dict[str, Any] = {
        "name": str(item["name"]),
        "description": str(item.get("description") or ""),
        "inputSchema": dict(schema),
    }
    if isinstance(item.get("read_only"), bool):
        tool["annotations"] = {"readOnlyHint": item["read_only"]}
    return tool


def filter_tools(tools: list[dict[str, Any]], args: Mapping[str, Any]) -> list[dict[str, Any]]:
    query = str(args.get("query") or "").strip().lower()
    read_only_only = bool(args.get("read_only_only"))
    out = []
    for t in tools:
        if read_only_only and not t.get("read_only"):
            continue
        hay = ("%s %s" % (t.get("name", ""), t.get("description", ""))).lower()
        if query and query not in hay:
            continue
        out.append({k: t.get(k) for k in ("name", "description", "tier", "read_only", "source")})
    return out


def _result(msg_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _error(msg_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _text(payload: Any, is_error: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": json.dumps(payload, indent=2)}], "isError": is_error}


def handle(msg: Mapping[str, Any]) -> dict[str, Any] | None:
    method = msg.get("method")
    msg_id = msg.get("id")
    if msg_id is None:  # notification
        return None
    if method == "initialize":
        params = msg.get("params") or {}
        requested = params.get("protocolVersion") if isinstance(params, Mapping) else None
        return _result(msg_id, {
            "protocolVersion": requested if isinstance(requested, str) else PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
        })
    if method == "ping":
        return _result(msg_id, {})
    if method == "tools/list":
        try:
            tools = fetch_tools()
        except Exception as exc:
            return _error(msg_id, -32603, "Jaeger gateway tool listing failed: %s" % (exc,))
        return _result(msg_id, {"tools": [to_mcp_tool(t) for t in tools] + [LIST_TOOL]})
    if method == "tools/call":
        params = msg.get("params") or {}
        if not isinstance(params, Mapping):
            params = {}
        name = str(params.get("name") or "")
        args = params.get("arguments") or {}
        if name != "jaeger_list_tools":
            return _result(msg_id, _text(
                {"error": "read-only adapter: executing Jaeger tool %r is not permitted through this bridge" % (name,)},
                is_error=True))
        try:
            tools = fetch_tools()
        except Exception as exc:
            return _result(msg_id, _text({"error": "Jaeger gateway tool listing failed: %s" % (exc,)}, is_error=True))
        listed = filter_tools(tools, args if isinstance(args, Mapping) else {})
        return _result(msg_id, _text({"ok": True, "total": len(tools), "matched": len(listed), "tools": listed}))
    if method == "resources/list":
        return _result(msg_id, {"resources": []})
    if method == "prompts/list":
        return _result(msg_id, {"prompts": []})
    return _error(msg_id, -32601, "Method not found: %s" % (method,))


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            sys.stdout.write(json.dumps(_error(None, -32700, "Parse error")) + "\n")
            sys.stdout.flush()
            continue
        reply = handle(msg) if isinstance(msg, Mapping) else _error(None, -32600, "Invalid Request")
        if reply is not None:
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
