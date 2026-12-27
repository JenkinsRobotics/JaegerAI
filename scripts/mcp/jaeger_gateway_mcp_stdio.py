#!/usr/bin/env python3
"""Stdio MCP bridge for the live JaegerAI gateway (loopback-only).

Hermes (config-only MCP client) launches this on demand over stdio. It fronts the
live Jaeger gateway on loopback:
- When the gateway exposes POST /v1/mcp, tools/list and tools/call are forwarded
  cleanly so safe read-only (and policy-approved) Jaeger tools execute inside the
  gateway under its loopback, approval, and budget gates.
- Against older running gateways that do not expose /v1/mcp (HTTP 404/405/501),
  it degrades safely to read-only tool discovery via GET /v1/tools and refuses
  tools/call cleanly without crashing.

Environment:
  JAEGER_GATEWAY_URL  loopback gateway base URL (default http://127.0.0.1:33418)
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Mapping

SERVER_NAME = "jaeger-gateway-tools"
SERVER_VERSION = "0.2.0"
PROTOCOL_VERSION = "2024-11-05"
DEFAULT_GATEWAY = "http://127.0.0.1:33418"
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
UNSUPPORTED_MCP_STATUSES = {404, 405, 501}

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


def _session_id() -> str:
    return "stdio-%d" % (os.getpid(),)


def fetch_tools(timeout: float = 6.0) -> list[dict[str, Any]]:
    req = urllib.request.Request(gateway_base() + "/v1/tools", headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read())
    tools = data.get("tools") if isinstance(data, Mapping) else None
    return [t for t in (tools or []) if isinstance(t, Mapping) and t.get("name")]


def post_mcp(msg: Mapping[str, Any], timeout: float = 30.0) -> tuple[int, dict[str, Any] | None]:
    """POST a JSON-RPC 2.0 payload to /v1/mcp and return (http_status, parsed_json)."""
    payload = json.dumps(msg).encode("utf-8")
    req = urllib.request.Request(
        gateway_base() + "/v1/mcp",
        data=payload,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-Jaeger-MCP-Session": _session_id(),
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            if not raw:
                return resp.status, None
            parsed = json.loads(raw)
            return resp.status, parsed if isinstance(parsed, dict) else None
    except urllib.error.HTTPError as exc:
        raw = b""
        try:
            raw = exc.read()
        except Exception:  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
            pass
        parsed = None
        if raw:
            try:
                data = json.loads(raw)
                if isinstance(data, dict):
                    parsed = data
            except json.JSONDecodeError:
                parsed = None
        return exc.code, parsed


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


def _fallback_tools_list(msg_id: Any) -> dict[str, Any]:
    try:
        tools = fetch_tools()
    except Exception as exc:  # health: allow JH003 -- boundary handler returns structured error without crashing caller
        return _error(msg_id, -32603, "Jaeger gateway tool listing failed: %s" % (exc,))
    return _result(msg_id, {"tools": [to_mcp_tool(t) for t in tools] + [LIST_TOOL]})


def _fallback_meta_list(msg_id: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    try:
        tools = fetch_tools()
    except Exception as exc:  # health: allow JH003 -- boundary handler returns structured error without crashing caller
        return _result(msg_id, _text({"error": "Jaeger gateway tool listing failed: %s" % (exc,)}, is_error=True))
    listed = filter_tools(tools, args)
    return _result(msg_id, _text({"ok": True, "total": len(tools), "matched": len(listed), "tools": listed}))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _review_request(msg: Mapping[str, Any]) -> dict[str, Any]:
    """Opt-in scoped bridge. Never borrow a login cookie or owner token."""
    token = os.environ.get("JAEGER_REVIEW_TOKEN", "")
    valid = token.isascii() and token.isprintable() and " " not in token and bool(token)
    msg_id = msg["id"]
    tool = {"name": "assignment_status", "description": "Read Jaeger assignment status",
            "inputSchema": {"type": "object", "properties": {"assignment_id": {"type": "string"}},
                            "additionalProperties": False}}
    if msg["method"] == "tools/list":
        return _result(msg_id, {"tools": [tool] if valid else []})
    params = msg.get("params")
    denied = _result(msg_id, _text({"error": "review_access_denied"}, is_error=True))
    if not valid or not isinstance(params, Mapping) or params.get("name") != tool["name"]:
        return denied
    args = params.get("arguments", {})
    if not isinstance(args, dict) or set(args) - {"assignment_id"} or not isinstance(args.get("assignment_id", ""), str):
        return denied
    payload = {"jsonrpc": "2.0", "id": msg_id, "method": "tools/call",
               "params": {"name": tool["name"], "arguments": args}}
    try:
        base = gateway_base()
        parts = urllib.parse.urlsplit(base)
        if parts.username is not None or parts.path or parts.query or parts.fragment:
            return denied
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
        request = urllib.request.Request(base + "/v1/mcp", data=json.dumps(payload).encode(), headers={
            "Authorization": "Bearer " + token, "Content-Type": "application/json",
            "Accept": "application/json", "X-Jaeger-MCP-Session": _session_id()})
        with opener.open(request, timeout=30) as response:
            raw = response.read().decode()
            if response.status != 200 or token in raw:
                return denied
            body = json.loads(raw)
    except urllib.error.HTTPError as exc:
        exc.close()
        return _result(msg_id, _text({"error": "review_http_error", "status": exc.code}, is_error=True))
    except (OSError, ValueError):
        return denied
    if not isinstance(body, dict) or not isinstance(body.get("result"), dict) or "error" in body:
        return denied
    return _result(msg_id, body["result"])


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
    if method in ("tools/list", "tools/call") and ("JAEGER_MCP_MODE" in os.environ or "JAEGER_REVIEW_TOKEN" in os.environ):
        if os.environ.get("JAEGER_MCP_MODE") != "review":
            return _error(msg_id, -32603, "invalid review mode")
        return _review_request(msg)
    if method == "tools/list":
        try:
            status, body = post_mcp({"jsonrpc": "2.0", "id": msg_id, "method": "tools/list"})
        except Exception:  # health: allow JH003 -- boundary handler returns structured error without crashing caller
            return _fallback_tools_list(msg_id)
        if status == 200 and isinstance(body, Mapping) and "result" in body:
            reply = dict(body)
            reply["id"] = msg_id
            return reply
        if status in UNSUPPORTED_MCP_STATUSES:
            return _fallback_tools_list(msg_id)
        if isinstance(body, Mapping) and "error" in body:
            reply = dict(body)
            reply["id"] = msg_id
            return reply
        return _fallback_tools_list(msg_id)
    if method == "tools/call":
        params = msg.get("params") or {}
        if not isinstance(params, Mapping):
            params = {}
        name = str(params.get("name") or "")
        args = params.get("arguments") or {}
        args_map = args if isinstance(args, Mapping) else {}
        try:
            status, body = post_mcp({
                "jsonrpc": "2.0",
                "id": msg_id,
                "method": "tools/call",
                "params": {"name": name, "arguments": dict(args_map)},
            })
        except Exception as exc:  # health: allow JH003 -- boundary handler returns structured error without crashing caller
            if name == "jaeger_list_tools":
                return _fallback_meta_list(msg_id, args_map)
            return _result(msg_id, _text(
                {"ok": False, "code": "gateway_unreachable", "error": "Jaeger gateway MCP call failed: %s" % (exc,)},
                is_error=True,
            ))

        if status == 200 and isinstance(body, Mapping) and ("result" in body or "error" in body):
            reply = dict(body)
            reply["id"] = msg_id
            return reply
        if status in UNSUPPORTED_MCP_STATUSES:
            if name == "jaeger_list_tools":
                return _fallback_meta_list(msg_id, args_map)
            return _result(msg_id, _text(
                {
                    "ok": False,
                    "code": "mcp_endpoint_unsupported",
                    "read_only_fallback": True,
                    "error": (
                        "Running Jaeger gateway does not expose /v1/mcp (HTTP %d); "
                        "degraded to read-only discovery mode. Executing tool %r is unavailable."
                    ) % (status, name),
                },
                is_error=True,
            ))
        err_msg = (
            str(body.get("error")) if isinstance(body, Mapping) and body.get("error")
            else "Gateway /v1/mcp returned HTTP %d" % (status,)
        )
        return _result(msg_id, _text({"ok": False, "code": "gateway_http_error", "status": status, "error": err_msg}, is_error=True))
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
