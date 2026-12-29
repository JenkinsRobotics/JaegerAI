"""Progressive tool disclosure bridge (tool_search, tool_describe, tool_call)."""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from typing import Any

from jaeger_contracts import ToolResult

from .arg_coercion import extract_tool_call
from .registry import ToolRegistry, ToolSpec

logger = logging.getLogger(__name__)

def _tool_schemas(registry: Any) -> dict[str, Mapping[str, Any]]:
    """Visible tool name -> parameter schema, for attributing an unnamed bridge call."""
    out: dict[str, Mapping[str, Any]] = {}
    for row in registry.list_tools() or ():
        if isinstance(row, Mapping) and row.get("name") and isinstance(row.get("schema"), Mapping):
            out[str(row["name"])] = row["schema"]
    return out


def register_progressive_tool_bridge(
    registry: ToolRegistry,
    *,
    include_tool_call: bool = True,
) -> list[str]:
    """Bind ``tool_search``, ``tool_describe``, and optionally ``tool_call`` to ``registry``.

    Must be called per-registry (including isolated subagent registries) so tool
    discovery and ``tool_call`` dispatch strictly reflect that registry's allowed
    tools and wrappers rather than leaking the parent coordinator's registry.
    """
    added: list[str] = []

    def _add_meta(spec: ToolSpec) -> None:
        registry.register(spec)
        added.append(spec.name)

    def _tool_search(args: Mapping[str, Any]) -> ToolResult:
        query = str(args.get("query") or "").strip()
        limit = max(1, min(int(args.get("limit") or 8), 25))
        if not query or query == "*":
            matches = list(registry.list_tools(limit=limit))
        else:
            matches = list(registry.list_tools(query=query, limit=limit))
        items = [
            {
                "name": m["name"],
                "description": str(m.get("description") or "")[:180],
                "read_only": bool(m.get("read_only", False)),
                "tier": str(m.get("tier") or ""),
            }
            for m in matches
        ]
        return ToolResult(
            "tool_search",
            True,
            output=json.dumps({"query": query, "count": len(items), "tools": items}, ensure_ascii=False),
            metadata={"matched_tools": [m["name"] for m in matches]},
        )

    _add_meta(ToolSpec(
        name="tool_search",
        description="Search all registered tools by keyword/capability. Matched tools are automatically promoted for direct calling.",
        schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Keywords describing the capability or tool name"},
                "limit": {"type": "integer", "default": 8, "minimum": 1, "maximum": 25},
            },
            "required": ["query"],
        },
        handler=_tool_search,
        tier="read_only",
        read_only=True,
        tags=("meta", "search", "discover", "tools"),
    ))

    def _tool_describe(args: Mapping[str, Any]) -> ToolResult:
        raw_names = args.get("names") if "names" in args else args.get("name")
        if isinstance(raw_names, str):
            names = [n.strip() for n in raw_names.split(",") if n.strip()]
        elif isinstance(raw_names, list):
            names = [str(n).strip() for n in raw_names if str(n).strip()]
        else:
            names = []
        if not names:
            return ToolResult("tool_describe", False, error="names (list of tool names) is required")
        found: list[dict[str, Any]] = []
        missing: list[str] = []
        for nm in names[:10]:
            spec = registry.get_spec(nm)
            if spec is None or not spec.is_available():
                missing.append(nm)
                continue
            found.append({
                "name": spec.name,
                "description": spec.description,
                "schema": dict(spec.schema),
                "read_only": spec.read_only,
                "tier": spec.tier,
            })
        return ToolResult(
            "tool_describe",
            bool(found) or not missing,
            output=json.dumps({"tools": found, "missing": missing}, ensure_ascii=False),
            error=f"Unknown or unavailable tool(s): {', '.join(missing)}" if (missing and not found) else None,
            metadata={"matched_tools": [f["name"] for f in found]},
        )

    _add_meta(ToolSpec(
        name="tool_describe",
        description="Return exact JSON parameter schemas for one or more deferred tools by name and activate them for direct calling.",
        schema={
            "type": "object",
            "properties": {
                "names": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Up to 10 tool names to inspect",
                },
            },
            "required": ["names"],
        },
        handler=_tool_describe,
        tier="read_only",
        read_only=True,
        tags=("meta", "schema", "describe", "tools"),
    ))

    if include_tool_call:
        def _tool_call(args: Mapping[str, Any]) -> ToolResult:
            target_name, inner_args, err = extract_tool_call(args, _tool_schemas(registry))
            if err:
                return ToolResult(
                    "tool_call",
                    False,
                    error=err,
                    metadata={"error_code": "invalid_tool_call", "via_tool_call": True, "target_tool": target_name or "tool_call"},
                )
            if target_name == "tool_call":
                return ToolResult(
                    "tool_call",
                    False,
                    error="Recursive tool_call is not allowed",
                    metadata={"error_code": "invalid_tool_call", "via_tool_call": True, "target_tool": "tool_call"},
                )
            spec = registry.get_spec(target_name)
            if spec is None or not spec.is_available():
                query_hint = target_name.replace("mcp__", "").replace("__", " ").replace("_", " ").strip()
                suggestions = [
                    str(t["name"])
                    for t in registry.list_tools(query=query_hint, limit=5)
                    if isinstance(t, Mapping) and t.get("name")
                ]
                sug_msg = f" Did you mean one of: {', '.join(suggestions)}?" if suggestions else " Call tool_search to list available tools."
                return ToolResult(
                    "tool_call",
                    False,
                    error=f"Unknown or unavailable tool: {target_name!r}.{sug_msg}",
                    metadata={"error_code": "unknown_tool", "via_tool_call": True, "target_tool": target_name},
                )
            res = registry.execute_nested(target_name, inner_args)
            if not res.ok and isinstance(res.metadata, Mapping) and res.metadata.get("error_code") == "invalid_arguments":
                missing = [str(x) for x in (res.metadata.get("missing_required") or ()) if str(x)]
                example_args = {k: f"<{k}>" for k in missing} if missing else {}
                wrapper_hint = f' When using tool_call, pass: {json.dumps({"name": target_name, "arguments": example_args}, ensure_ascii=False)}'
                meta = {
                    **dict(res.metadata),
                    "via_tool_call": True,
                    "target_tool": target_name,
                    "matched_tools": [target_name],
                }
                return ToolResult(
                    res.tool_name,
                    False,
                    output=res.output,
                    error=f"{res.error}{wrapper_hint}",
                    metadata=meta,
                )
            return res

        _add_meta(ToolSpec(
            name="tool_call",
            description='Invoke any registered deferred tool by exact name and JSON arguments: {"name": "<tool>", "arguments": {...}} (enforces full policy and sandbox rules).',
            schema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Exact registered tool name"},
                    "arguments": {"type": "object", "description": "Arguments object for the target tool"},
                },
                "required": ["name"],
            },
            handler=_tool_call,
            tier="write_local",
            read_only=False,
            tags=("meta", "dispatch", "tools"),
        ))

    return added


__all__ = ["_tool_schemas", "register_progressive_tool_bridge"]
