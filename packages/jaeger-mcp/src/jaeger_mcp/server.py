"""Transport-agnostic JSON-RPC 2.0 MCP Server exposing JaegerAI's live tool catalog.

Reuses the curated tool list, result normalization, and recursive-loop blocklist
from the Jaeger MCP tool-server design, while separating loopback, approval, and
budget enforcement into replaceable policy components.
"""

from __future__ import annotations

import asyncio
import inspect
import json
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from .server_policy import (
    MCPApprovalPolicy,
    MCPBudgetTracker,
    MCPServerBudget,
    is_loopback_host,
    is_tool_blocked,
)

MCP_PROTOCOL_VERSION = "2024-11-05"

CURATED_DIRECT_TOOLS: tuple[str, ...] = (
    "apple_calendar",
    "apple_reminders",
    "apple_notes",
    "apple_apps",
    "apple_home",
    "list_mail",
    "list_mailboxes",
    "batch_move_mail",
    "droid_look",
    "droid_act",
    "droid_capture",
    "droid_devices",
    "self_health",
)

META_LIST_TOOL: dict[str, Any] = {
    "name": "jaeger_list_tools",
    "description": (
        "Search or list available Jaeger AI tools exposed by the live gateway (read-only). "
        "Supports optional 'query', 'read_only_only', 'include_schemas', and 'limit'."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Optional case-insensitive substring filter matched against tool name and description.",
            },
            "read_only_only": {
                "type": "boolean",
                "description": "Limit results to tools marked read_only.",
                "default": False,
            },
            "include_schemas": {
                "type": "boolean",
                "description": "Include full JSON input schemas (default false for compact listing).",
                "default": False,
            },
            "limit": {
                "type": "integer",
                "description": "Maximum number of tools to return (default 50, max 200).",
                "default": 50,
            },
        },
    },
    "annotations": {"readOnlyHint": True},
}

META_CALL_TOOL: dict[str, Any] = {
    "name": "jaeger_call_tool",
    "description": (
        "Invoke a Jaeger AI tool by name inside the live Jaeger Gateway process. "
        "Read-only tools run by default; mutating tools require explicit approval."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "name": {
                "type": "string",
                "description": "Exact Jaeger tool name to invoke.",
            },
            "arguments": {
                "type": "object",
                "description": "Arguments object matching the tool's schema.",
                "default": {},
            },
            "session_id": {
                "type": "string",
                "description": "Optional session identifier for budget & audit attribution (default 'mcp').",
            },
        },
        "required": ["name"],
    },
}


@dataclass(frozen=True)
class MCPResponse:
    """Transport-neutral JSON-RPC reply envelope."""

    payload: dict[str, Any] | None
    http_status: int = 200


def normalize_schema(schema: Any) -> dict[str, Any]:
    if isinstance(schema, Mapping) and schema.get("type") == "object":
        return dict(schema)
    if isinstance(schema, Mapping):
        out = dict(schema)
        out.setdefault("type", "object")
        out.setdefault("properties", {})
        return out
    return {"type": "object", "properties": {}}


def to_mcp_tool(item: Mapping[str, Any]) -> dict[str, Any]:
    tool: dict[str, Any] = {
        "name": str(item.get("name") or ""),
        "description": str(item.get("description") or ""),
        "inputSchema": normalize_schema(item.get("schema")),
    }
    if isinstance(item.get("read_only"), bool):
        tool["annotations"] = {"readOnlyHint": item["read_only"]}
    return tool


def normalize_tool_result(tool_name: str, raw: Any, *, max_output_chars: int = 32_000) -> dict[str, Any]:
    if isinstance(raw, Mapping):
        ok = bool(raw.get("ok", True))
        output = str(raw.get("output") or "")
        error = raw.get("error")
        metadata = dict(raw.get("metadata") or {}) if isinstance(raw.get("metadata"), Mapping) else {}
        truncated = bool(raw.get("truncated", False))
        offload_path = raw.get("offload_path")
    else:
        ok = bool(getattr(raw, "ok", False))
        output = str(getattr(raw, "output", "") or "")
        error = getattr(raw, "error", None)
        raw_meta = getattr(raw, "metadata", None)
        metadata = dict(raw_meta) if isinstance(raw_meta, Mapping) else {}
        truncated = bool(getattr(raw, "truncated", False))
        offload_path = getattr(raw, "offload_path", None)
    if len(output) > max_output_chars:
        output = output[:max_output_chars] + "\n...[truncated by jaeger-mcp]"
        truncated = True
    return {
        "tool_name": tool_name,
        "ok": ok,
        "output": output,
        "error": str(error) if error is not None else None,
        "truncated": truncated,
        "offload_path": offload_path,
        "metadata": metadata,
    }


def _jsonrpc_result(msg_id: Any, result: Any, *, http_status: int = 200) -> MCPResponse:
    return MCPResponse(payload={"jsonrpc": "2.0", "id": msg_id, "result": result}, http_status=http_status)


def _jsonrpc_error(msg_id: Any, code: int, message: str, *, http_status: int = 200) -> MCPResponse:
    return MCPResponse(
        payload={"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}},
        http_status=http_status,
    )


def _tool_text_result(msg_id: Any, text: str, *, is_error: bool = False) -> MCPResponse:
    return _jsonrpc_result(
        msg_id,
        {"content": [{"type": "text", "text": text}], "isError": is_error},
    )


def _tool_json_result(msg_id: Any, payload: Mapping[str, Any], *, is_error: bool = False) -> MCPResponse:
    return _tool_text_result(msg_id, json.dumps(payload, indent=2), is_error=is_error)


class JaegerMCPServer:
    """Modular JSON-RPC 2.0 MCP Server with loopback, approval, and budget gates."""

    def __init__(
        self,
        *,
        tools_provider: Callable[[], Sequence[Mapping[str, Any]]] | None = None,
        tool_executor: Callable[..., Any] | None = None,
        approval_policy: MCPApprovalPolicy | None = None,
        budget: MCPServerBudget | None = None,
        budget_tracker: MCPBudgetTracker | None = None,
        server_name: str = "jaeger-tools",
        server_version: str = "0.1.0",
        allow_testclient: bool = False,
    ) -> None:
        self._tools_provider = tools_provider
        self._tool_executor = tool_executor
        self._approval_policy = approval_policy or MCPApprovalPolicy()
        self._budget_tracker = budget_tracker or MCPBudgetTracker(budget or MCPServerBudget())
        self._server_name = server_name
        self._server_version = server_version
        self._allow_testclient = allow_testclient

    @property
    def approval_policy(self) -> MCPApprovalPolicy:
        return self._approval_policy

    @property
    def budget_tracker(self) -> MCPBudgetTracker:
        return self._budget_tracker

    def available_tools(self) -> list[dict[str, Any]]:
        if self._tools_provider is None:
            return []
        return [
            dict(item)
            for item in self._tools_provider()
            if isinstance(item, Mapping) and not is_tool_blocked(str(item.get("name") or ""))
        ]

    def _run_meta_list(self, args: Mapping[str, Any]) -> dict[str, Any]:
        query = str(args.get("query") or "").strip().lower()
        read_only_only = bool(args.get("read_only_only", False))
        include_schemas = bool(args.get("include_schemas", False))
        try:
            limit = max(1, min(200, int(args.get("limit", 50))))
        except (TypeError, ValueError):
            limit = 50
        all_tools = self.available_tools()
        matched: list[dict[str, Any]] = []
        for item in all_tools:
            if read_only_only and item.get("read_only") is not True:
                continue
            name = str(item.get("name") or "")
            desc = str(item.get("description") or "")
            if query and query not in name.lower() and query not in desc.lower():
                continue
            entry: dict[str, Any] = {
                "name": name,
                "description": desc,
                "read_only": bool(item.get("read_only", False)),
            }
            if item.get("tier") is not None:
                entry["tier"] = item["tier"]
            if item.get("source") is not None:
                entry["source"] = item["source"]
            if include_schemas:
                entry["inputSchema"] = normalize_schema(item.get("schema"))
            matched.append(entry)
        return {
            "ok": True,
            "total": len(all_tools),
            "matched": len(matched),
            "tools": matched[:limit],
        }

    async def _execute_tool(
        self,
        name: str,
        arguments: Mapping[str, Any],
        session_id: str,
    ) -> dict[str, Any]:
        if self._tool_executor is None:
            return {
                "tool_name": name,
                "ok": False,
                "output": "",
                "error": "Tool executor unavailable on this gateway.",
                "code": "executor_unavailable",
                "truncated": False,
                "offload_path": None,
                "metadata": {},
            }

        catalog = {str(item.get("name") or ""): item for item in self.available_tools()}
        tool_meta = catalog.get(name)

        approval = self._approval_policy.evaluate(name, arguments, session_id, tool_meta)
        if not approval.allowed:
            return {
                "tool_name": name,
                "ok": False,
                "output": "",
                "error": approval.reason,
                "code": approval.code,
                "classification": approval.classification,
                "requires_approval": approval.code == "approval_required",
                "truncated": False,
                "offload_path": None,
                "metadata": {"code": approval.code, "classification": approval.classification},
            }

        try:
            arg_bytes = len(json.dumps(arguments, default=str).encode("utf-8"))
        except Exception:  # noqa: BLE001  # health: allow JH003 -- boundary handler returns structured error without crashing caller
            arg_bytes = self._budget_tracker.budget.max_argument_bytes + 1

        budget_decision = self._budget_tracker.check_and_record(session_id, arg_bytes)
        if not budget_decision.allowed:
            return {
                "tool_name": name,
                "ok": False,
                "output": "",
                "error": budget_decision.reason,
                "code": budget_decision.code,
                "remaining_minute": budget_decision.remaining_minute,
                "remaining_session": budget_decision.remaining_session,
                "truncated": False,
                "offload_path": None,
                "metadata": {"code": budget_decision.code},
            }

        timeout_s = self._budget_tracker.budget.call_timeout_seconds
        args_copy = dict(arguments)

        async def _call() -> Any:
            accepts_ctx = False
            try:
                sig = inspect.signature(self._tool_executor)
                params = sig.parameters
                accepts_ctx = (
                    ("actor" in params and "session_id" in params)
                    or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
                )
            except (TypeError, ValueError):
                accepts_ctx = False
            if inspect.iscoroutinefunction(self._tool_executor):
                if accepts_ctx:
                    return await self._tool_executor(name, args_copy, actor="owner:loopback", session_id=session_id)
                return await self._tool_executor(name, args_copy)
            if accepts_ctx:
                return await asyncio.to_thread(
                    self._tool_executor,
                    name,
                    args_copy,
                    actor="owner:loopback",
                    session_id=session_id,
                )
            return await asyncio.to_thread(self._tool_executor, name, args_copy)

        try:
            raw = await asyncio.wait_for(_call(), timeout=timeout_s)
        except asyncio.TimeoutError:
            return {
                "tool_name": name,
                "ok": False,
                "output": "",
                "error": f"Tool {name!r} timed out after {timeout_s:g}s.",
                "code": "timeout",
                "truncated": False,
                "offload_path": None,
                "metadata": {"code": "timeout"},
            }
        except Exception as exc:  # noqa: BLE001  # health: allow JH003 -- boundary handler returns structured error without crashing caller
            return {
                "tool_name": name,
                "ok": False,
                "output": "",
                "error": f"{type(exc).__name__}: {exc}",
                "code": "execution_error",
                "truncated": False,
                "offload_path": None,
                "metadata": {"code": "execution_error"},
            }

        return normalize_tool_result(
            name,
            raw,
            max_output_chars=self._budget_tracker.budget.max_output_chars,
        )

    async def handle_jsonrpc(
        self,
        msg: Mapping[str, Any],
        *,
        session_id: str = "mcp",
        client_host: str | None = "127.0.0.1",
        curated_only: bool = False,
    ) -> MCPResponse:
        """Process one JSON-RPC 2.0 MCP message and return an MCPResponse."""
        msg_id = msg.get("id")
        if not is_loopback_host(client_host, allow_testclient=self._allow_testclient):
            return _jsonrpc_error(
                msg_id,
                -32003,
                f"Forbidden: MCP server accepts loopback requests only (got {client_host!r}).",
                http_status=403,
            )

        method = msg.get("method")
        if not isinstance(method, str) or not method:
            return _jsonrpc_error(msg_id, -32600, "Invalid JSON-RPC request: missing method.")

        if msg_id is None:
            return MCPResponse(payload=None, http_status=202)

        raw_params = msg.get("params")
        params: Mapping[str, Any] = raw_params if isinstance(raw_params, Mapping) else {}

        if method == "initialize":
            requested = params.get("protocolVersion")
            version = requested if isinstance(requested, str) and requested else MCP_PROTOCOL_VERSION
            return _jsonrpc_result(
                msg_id,
                {
                    "protocolVersion": version,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": self._server_name, "version": self._server_version},
                },
            )

        if method == "ping":
            return _jsonrpc_result(msg_id, {})

        if method == "resources/list":
            return _jsonrpc_result(msg_id, {"resources": []})

        if method == "prompts/list":
            return _jsonrpc_result(msg_id, {"prompts": []})

        if method == "tools/list":
            available = self.available_tools()
            if curated_only:
                by_name = {str(item.get("name") or ""): item for item in available}
                listed = [to_mcp_tool(by_name[n]) for n in CURATED_DIRECT_TOOLS if n in by_name]
            else:
                listed = [to_mcp_tool(item) for item in available]
            listed.extend([META_LIST_TOOL, META_CALL_TOOL])
            return _jsonrpc_result(msg_id, {"tools": listed})

        if method == "tools/call":
            name = str(params.get("name") or "").strip()
            raw_args = params.get("arguments")
            if raw_args is None:
                args: Mapping[str, Any] = {}
            elif isinstance(raw_args, Mapping):
                args = raw_args
            else:
                return _tool_json_result(
                    msg_id,
                    {"ok": False, "code": "invalid_arguments", "error": "'arguments' must be a JSON object."},
                    is_error=True,
                )

            if not name:
                return _tool_json_result(
                    msg_id,
                    {"ok": False, "code": "missing_tool_name", "error": "Tool 'name' is required."},
                    is_error=True,
                )

            if name == "jaeger_list_tools":
                return _tool_json_result(msg_id, self._run_meta_list(args), is_error=False)

            if name == "jaeger_call_tool":
                target = str(args.get("name") or "").strip()
                if not target:
                    return _tool_json_result(
                        msg_id,
                        {"ok": False, "code": "missing_tool_name", "error": "'name' is required."},
                        is_error=True,
                    )
                target_args = args.get("arguments")
                if target_args is None:
                    target_args = {}
                elif not isinstance(target_args, Mapping):
                    return _tool_json_result(
                        msg_id,
                        {"ok": False, "code": "invalid_arguments", "error": "'arguments' must be a JSON object."},
                        is_error=True,
                    )
                # Always enforce transport-bound session_id for budgets/approvals; never trust caller-supplied session_id.
                effective_session = str(session_id or "mcp").strip() or "mcp"
                result = await self._execute_tool(target, target_args, effective_session)
            else:
                result = await self._execute_tool(name, args, session_id or "mcp")

            if result["ok"]:
                text = result["output"] or json.dumps(result)
                return _tool_text_result(msg_id, text, is_error=False)

            err_payload: dict[str, Any] = {
                "ok": False,
                "tool": result.get("tool_name", name),
                "error": result.get("error") or result.get("output") or "Tool call failed.",
            }
            for extra_key in ("code", "classification", "requires_approval", "remaining_minute", "remaining_session"):
                if extra_key in result:
                    err_payload[extra_key] = result[extra_key]
            return _tool_json_result(msg_id, err_payload, is_error=True)

        return _jsonrpc_error(msg_id, -32601, f"Method not found: {method}")


__all__ = [
    "CURATED_DIRECT_TOOLS",
    "JaegerMCPServer",
    "MCPResponse",
    "MCP_PROTOCOL_VERSION",
    "META_CALL_TOOL",
    "META_LIST_TOOL",
    "normalize_schema",
    "normalize_tool_result",
    "to_mcp_tool",
]
