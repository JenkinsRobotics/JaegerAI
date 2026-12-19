"""Persistence and registry bindings for the Gateway's local MCP catalog."""

from __future__ import annotations

import inspect
import json
import logging
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .budget import enforce_mcp_schema_budget
from .policy import MCPToolPolicy, agent_tool_name


@dataclass(frozen=True)
class MCPServerConfig:
    name: str
    transport: str = "stdio"  # "stdio" | "streamable_http" | "sse"
    command: str = ""
    args: tuple[str, ...] = ()
    env: Mapping[str, str] = field(default_factory=dict)
    url: str = ""
    headers: Mapping[str, str] = field(default_factory=dict)
    timeout_s: float = 30.0
    enabled: bool = True
    sandbox_workspace: str = ""
    tool_policy: MCPToolPolicy = field(default_factory=MCPToolPolicy)
    trust_annotations: bool = False
    account_label: str = ""
    instructions: str = ""
    preset_id: str = ""

    def cache_entry(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "command": self.command,
            "args": list(self.args),
            "url": self.url,
            "auth": "oauth" if self.headers.get("Authorization") else "",
            "sandbox": self.sandbox_workspace,
            "env": dict(self.env),
            "headers": dict(self.headers),
            "tools": {
                "include": list(self.tool_policy.include),
                "exclude": list(self.tool_policy.exclude),
                "max": self.tool_policy.max_tools,
                "gated": self.tool_policy.gated,
            },
        }


@dataclass
class MCPServerHealth:
    name: str
    transport: str
    connected: bool
    tools_count: int = 0
    error: str = ""
    last_checked_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "transport": self.transport,
            "connected": self.connected,
            "tools_count": self.tools_count,
            "error": self.error,
            "last_checked_at": self.last_checked_at,
        }


def load_mcp_server_configs(config_path: Path, *, include_disabled: bool = False) -> list[MCPServerConfig]:
    """Load MCP server specs from ``mcp_servers.json`` (supports Claude/Cursor/Jaeger schema)."""
    if not config_path.is_file():
        return []
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logging.getLogger(__name__).warning(
            "Cannot load MCP configuration (%s)", type(exc).__name__
        )
        return []
    servers_obj = (
        raw.get("mcpServers") if isinstance(raw, dict) and "mcpServers" in raw else raw
    )
    if not isinstance(servers_obj, dict):
        return []
    configs: list[MCPServerConfig] = []
    for name, spec in servers_obj.items():
        if not isinstance(spec, dict):
            continue
        enabled = spec.get("enabled") is not False
        if not enabled and not include_disabled:
            continue
        url = str(spec.get("url") or "").strip()
        cmd = str(spec.get("command") or "").strip()
        transport = (
            str(spec.get("transport") or ("streamable_http" if url else "stdio"))
            .strip()
            .lower()
        )
        configs.append(
            MCPServerConfig(
                name=str(name),
                transport=transport,
                command=cmd,
                args=tuple(str(a) for a in (spec.get("args") or ())),
                env={str(k): str(v) for k, v in (spec.get("env") or {}).items()},
                url=url,
                headers={
                    str(k): str(v) for k, v in (spec.get("headers") or {}).items()
                },
                timeout_s=float(spec.get("timeout_s") or 30.0),
                enabled=enabled,
                sandbox_workspace=str(spec.get("sandbox_workspace") or ""),
                tool_policy=MCPToolPolicy.from_dict(
                    spec.get("tools") if isinstance(spec.get("tools"), dict) else None
                ),
                trust_annotations=bool(spec.get("trust_annotations", False)),
                account_label=str(spec.get("account_label") or "").strip(),
                instructions=str(spec.get("instructions") or "").strip(),
                preset_id=str(spec.get("preset_id") or "").strip(),
            )
        )
    return configs


def _editable_servers(path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Edit either accepted layout without silently rewriting unrelated entries."""
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError) as exc:
        raise ValueError("Cannot edit an unreadable MCP configuration") from exc
    if not isinstance(data, dict):
        raise TypeError("MCP configuration must be an object")
    if not data:
        data["mcpServers"] = {}
    servers = data.get("mcpServers", data)
    if not isinstance(servers, dict):
        raise TypeError("mcpServers must be an object")
    return data, servers


def _store_servers(path: Path, data: dict[str, Any]) -> list[MCPServerConfig]:
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
    return load_mcp_server_configs(path)


def save_mcp_server_config(
    config_path: Path, cfg: MCPServerConfig
) -> list[MCPServerConfig]:
    """Persist or update one MCP server entry in ``mcp_servers.json`` (Claude/Cursor/Jaeger format)."""
    config_path.parent.mkdir(parents=True, exist_ok=True)
    raw, servers = _editable_servers(config_path)
    entry: dict[str, Any] = {
        "transport": cfg.transport,
        "enabled": cfg.enabled,
        "timeout_s": cfg.timeout_s,
    }
    if cfg.command:
        entry["command"] = cfg.command
        entry["args"] = list(cfg.args)
    if cfg.env:
        entry["env"] = dict(cfg.env)
    if cfg.url:
        entry["url"] = cfg.url
    if cfg.headers:
        entry["headers"] = dict(cfg.headers)
    if cfg.sandbox_workspace:
        entry["sandbox_workspace"] = cfg.sandbox_workspace
    if cfg.tool_policy != MCPToolPolicy():
        entry["tools"] = {
            **cfg.cache_entry()["tools"],
            "read_only": list(cfg.tool_policy.read_only),
        }
    if cfg.trust_annotations:
        entry["trust_annotations"] = True
    if cfg.account_label.strip():
        entry["account_label"] = cfg.account_label.strip()
    if cfg.instructions.strip():
        entry["instructions"] = cfg.instructions.strip()
    if cfg.preset_id.strip():
        entry["preset_id"] = cfg.preset_id.strip()
    # The enable switch supplies just a name and boolean. Preserve the saved
    # transport and permissions for that exact server, never for a new target.
    if not cfg.command and not cfg.url and isinstance(servers.get(cfg.name), dict):
        entry = {**servers[cfg.name], "enabled": cfg.enabled}
    servers[cfg.name] = entry
    return _store_servers(config_path, raw)


def remove_mcp_server_config(config_path: Path, name: str) -> list[MCPServerConfig]:
    """Remove an MCP server entry by name from ``mcp_servers.json``."""
    if not config_path.is_file():
        return []
    raw, servers = _editable_servers(config_path)
    servers.pop(name, None)
    return _store_servers(config_path, raw)


def sdk_field(record: Any, field: str, legacy: str = "") -> Any:
    """SDK 2 uses snake case, while SDK 1 mirrors the JSON-RPC field names."""
    read = (
        record.get
        if isinstance(record, Mapping)
        else lambda key: getattr(record, key, None)
    )
    value = read(field)
    return read(legacy) if value is None and legacy else value


def tool_annotations(tool: Any) -> dict[str, Any]:
    raw = sdk_field(tool, "annotations")
    names = {
        "title": "title",
        "readOnlyHint": "read_only_hint",
        "destructiveHint": "destructive_hint",
        "idempotentHint": "idempotent_hint",
        "openWorldHint": "open_world_hint",
    }
    return {
        wire: value
        for wire, attr in names.items()
        if (value := sdk_field(raw, attr, wire)) is not None
    }


async def discover_tools(
    session: Any, cfg: MCPServerConfig, max_pages: int
) -> list[dict[str, Any]]:
    tools: dict[str, Any] = {}
    cursor = None
    for _ in range(max_pages):
        if not cursor:
            page = await session.list_tools()
        elif "params" in inspect.signature(session.list_tools).parameters:
            from mcp.types import PaginatedRequestParams

            page = await session.list_tools(
                params=PaginatedRequestParams(cursor=cursor)
            )
        else:
            page = await session.list_tools(cursor=cursor)
        for tool in sdk_field(page, "tools") or ():
            name = sdk_field(tool, "name")
            if name:
                tools[name] = tool
        next_cursor = sdk_field(page, "next_cursor", "nextCursor")
        if not next_cursor or cursor == next_cursor:
            break
        cursor = next_cursor

    rows = []
    for name in cfg.tool_policy.filter_tools(list(tools)):
        tool = tools[name]
        schema = sdk_field(tool, "input_schema", "inputSchema")
        if not isinstance(schema, Mapping):
            raise TypeError(f"Missing MCP input schema for {name}")
        rows.append(
            {
                "server": cfg.name,
                "original_name": name,
                "name": agent_tool_name(cfg.name, name),
                "description": str(sdk_field(tool, "description") or ""),
                "schema": dict(schema),
                "annotations": tool_annotations(tool),
            }
        )
    return enforce_mcp_schema_budget(rows)[0]


class ToolBindings:
    """Track exact specs so old project registries and delayed approvals cannot dispatch after reload."""

    def __init__(self) -> None:
        self._entries: dict[str, tuple[Any, Any]] = {}

    def discard(self, server: str | None = None) -> None:
        for name, (registry, spec) in tuple(self._entries.items()):
            if server is None or spec.source == f"mcp:{server}":
                self._entries.pop(name)
                registry.unregister(spec)

    def publish(
        self,
        registry: Any,
        cfg: MCPServerConfig,
        row: dict[str, Any],
        call: Callable[..., Any],
    ) -> bool:
        from jaeger_contracts import ToolResult
        from jaeger_tools import ToolSpec

        name = row["name"]
        original = row["original_name"]
        if registry.get_spec(name) is not None:
            return False
        hints = row.get("annotations") or {}
        destructive = hints.get("destructiveHint") is True
        read_only = not destructive and (
            cfg.tool_policy.is_read_only(original)
            or (cfg.trust_annotations and hints.get("readOnlyHint") is True)
        )

        def current() -> bool:
            return (
                self._entries.get(name, (None, None))[1] is spec
                and registry.get_spec(name) is spec
            )

        def invoke(args: Mapping[str, Any]) -> ToolResult:
            result = call(cfg.name, original, args, current=current)
            if not result.get("ok"):
                return ToolResult(
                    name, False, error=str(result.get("error") or "MCP tool failed")
                )
            metadata = (
                {"images": list(result["images"])} if result.get("images") else {}
            )
            return ToolResult(
                name, True, output=str(result.get("output") or ""), metadata=metadata
            )

        spec = ToolSpec(
            name=name,
            description=row.get("description") or f"MCP tool {original} on {cfg.name}",
            schema=row["schema"],
            handler=invoke,
            read_only=read_only,
            tier="external_effect"
            if destructive
            else "read_only"
            if read_only
            else "write_local",
            source=f"mcp:{cfg.name}",
        )
        registry.register(spec)
        if registry.get_spec(name) is not spec:
            return False
        self._entries[name] = (registry, spec)
        return True
