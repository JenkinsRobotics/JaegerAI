"""Live MCP client manager backed by the official ``mcp`` SDK (stdio, Streamable HTTP, SSE).

Combines Hermes-style server discovery, liveness tracking, secret redaction,
and Codex-style 8KB/64KB schema budgets with zero idle overhead when no servers
are configured. Runs its async client sessions on a dedicated daemon event-loop
thread so sync ``ToolRegistry`` handlers can call live MCP tools safely.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import threading
import time
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

from .budget import enforce_mcp_schema_budget
from .policy import MCPToolPolicy, agent_tool_name, redact_secrets
from .protocol import MCPPromptSpec, ReconnectPolicy
from .sandbox import wrap_stdio_with_seatbelt
from .schema_cache import CachedToolEntry, MCPSchemaCache

MAX_MCP_PAGES = 50

MAX_MCP_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MiB hard cap per image block
_MIME_EXT: dict[str, str] = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/webp": "webp",
    "image/gif": "gif",
    "image/svg+xml": "svg",
}


def extract_mcp_content(
    content_items: Sequence[Any],
    *,
    image_dir: Path | None = None,
    server_name: str = "",
    tool_name: str = "",
    secrets: set[str] | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Extract text and preserve MCP ImageContent/Resource blocks without base64 context bloat.

    When ``image_dir`` is provided, decoded image bytes are persisted to disk so
    vision tools and UIs can inspect rendered geometry (e.g. Aether-CAD viewport PNGs)
    without dumping raw base64 payloads into the LLM prompt.
    """
    parts: list[str] = []
    images: list[dict[str, Any]] = []
    safe_srv = re.sub(r"[^a-zA-Z0-9_-]+", "_", server_name or "mcp")[:24]
    safe_tool = re.sub(r"[^a-zA-Z0-9_-]+", "_", tool_name or "tool")[:32]

    for idx, item in enumerate(content_items or ()):
        itype = str(getattr(item, "type", None) or (item.get("type") if isinstance(item, Mapping) else "") or "").lower()
        mime = str(
            getattr(item, "mimeType", None)
            or getattr(item, "mime_type", None)
            or (item.get("mimeType") if isinstance(item, Mapping) else None)
            or (item.get("mime_type") if isinstance(item, Mapping) else None)
            or ""
        ).lower()
        data_b64 = getattr(item, "data", None)
        if data_b64 is None and isinstance(item, Mapping):
            data_b64 = item.get("data")

        # Handle embedded binary resource images too
        res_obj = getattr(item, "resource", None)
        if res_obj is None and isinstance(item, Mapping):
            res_obj = item.get("resource")
        if res_obj is not None and not data_b64:
            r_mime = str(
                getattr(res_obj, "mimeType", None)
                or (res_obj.get("mimeType") if isinstance(res_obj, Mapping) else "")
                or ""
            ).lower()
            r_blob = getattr(res_obj, "blob", None)
            if r_blob is None and isinstance(res_obj, Mapping):
                r_blob = res_obj.get("blob")
            if r_mime.startswith("image/") and isinstance(r_blob, str) and r_blob:
                mime = r_mime
                data_b64 = r_blob
                itype = "image"

        if (itype == "image" or mime.startswith("image/")) and isinstance(data_b64, str) and data_b64.strip():
            resolved_mime = mime if mime.startswith("image/") else "image/png"
            ext = _MIME_EXT.get(resolved_mime, "png")
            raw_bytes: bytes | None = None
            try:
                raw_bytes = base64.b64decode(data_b64.strip(), validate=False)
            except Exception:  # noqa: BLE001
                raw_bytes = None
            if raw_bytes is not None and len(raw_bytes) <= MAX_MCP_IMAGE_BYTES:
                sha = hashlib.sha256(raw_bytes).hexdigest()[:16]
                saved_path = ""
                if image_dir is not None:
                    try:
                        image_dir.mkdir(parents=True, exist_ok=True)
                        fname = f"{safe_srv}_{safe_tool}_{int(time.time() * 1000)}_{idx}_{sha[:8]}.{ext}"
                        target = image_dir / fname
                        target.write_bytes(raw_bytes)
                        saved_path = str(target)
                    except OSError:
                        saved_path = ""
                meta = {
                    "mime_type": resolved_mime,
                    "bytes": len(raw_bytes),
                    "sha256": sha,
                    "path": saved_path,
                    "server": server_name,
                    "tool": tool_name,
                }
                images.append(meta)
                if saved_path:
                    parts.append(f"[MCP Image saved: {saved_path} ({resolved_mime}, {len(raw_bytes)} bytes)]")
                else:
                    parts.append(f"[MCP Image received: {resolved_mime}, {len(raw_bytes)} bytes, sha256={sha}]")
                continue

        txt = getattr(item, "text", None)
        if txt is None and isinstance(item, Mapping):
            txt = item.get("text")
        parts.append(str(txt) if txt is not None else str(item))

    return redact_secrets("\n".join(parts), secrets or set()), images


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


def _extract_tool_annotations(tool_obj: Any) -> dict[str, Any]:
    """Normalize MCP ToolAnnotations (readOnlyHint, destructiveHint, idempotentHint, openWorldHint)."""
    raw = getattr(tool_obj, "annotations", None)
    if raw is None and isinstance(tool_obj, Mapping):
        raw = tool_obj.get("annotations")
    if raw is None:
        return {}
    out: dict[str, Any] = {}
    for key in ("title", "readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"):
        val = getattr(raw, key, None)
        if val is None and isinstance(raw, Mapping):
            val = raw.get(key)
        if val is not None:
            out[key] = val
    return out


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


def load_mcp_server_configs(config_path: Path) -> list[MCPServerConfig]:
    """Load MCP server specs from ``mcp_servers.json`` (supports Claude/Cursor/Jaeger schema)."""
    if not config_path.is_file():
        return []
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    servers_obj = raw.get("mcpServers") if isinstance(raw, dict) and "mcpServers" in raw else raw
    if not isinstance(servers_obj, dict):
        return []
    configs: list[MCPServerConfig] = []
    for name, spec in servers_obj.items():
        if not isinstance(spec, dict) or spec.get("enabled") is False:
            continue
        url = str(spec.get("url") or "").strip()
        cmd = str(spec.get("command") or "").strip()
        transport = str(spec.get("transport") or ("streamable_http" if url else "stdio")).strip().lower()
        configs.append(
            MCPServerConfig(
                name=str(name),
                transport=transport,
                command=cmd,
                args=tuple(str(a) for a in (spec.get("args") or ())),
                env={str(k): str(v) for k, v in (spec.get("env") or {}).items()},
                url=url,
                headers={str(k): str(v) for k, v in (spec.get("headers") or {}).items()},
                timeout_s=float(spec.get("timeout_s") or 30.0),
                enabled=True,
                sandbox_workspace=str(spec.get("sandbox_workspace") or ""),
                tool_policy=MCPToolPolicy.from_dict(spec.get("tools") if isinstance(spec.get("tools"), dict) else None),
                trust_annotations=bool(spec.get("trust_annotations", False)),
            )
        )
    return configs


def save_mcp_server_config(config_path: Path, cfg: MCPServerConfig) -> list[MCPServerConfig]:
    """Persist or update one MCP server entry in ``mcp_servers.json`` (Claude/Cursor/Jaeger format)."""
    config_path.parent.mkdir(parents=True, exist_ok=True)
    raw: dict[str, Any] = {}
    if config_path.is_file():
        try:
            loaded = json.loads(config_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw = loaded
        except Exception:  # noqa: BLE001
            raw = {}
    servers = raw.get("mcpServers") if isinstance(raw.get("mcpServers"), dict) else {}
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
    servers[cfg.name] = entry
    raw["mcpServers"] = servers
    tmp = config_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, config_path)
    return load_mcp_server_configs(config_path)


def remove_mcp_server_config(config_path: Path, name: str) -> list[MCPServerConfig]:
    """Remove an MCP server entry by name from ``mcp_servers.json``."""
    if not config_path.is_file():
        return []
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    if isinstance(raw, dict) and isinstance(raw.get("mcpServers"), dict):
        raw["mcpServers"].pop(name, None)
        tmp = config_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, config_path)
    return load_mcp_server_configs(config_path)


class LiveMCPManager:
    """Manages live MCP client sessions, schema budgets, health probes, and tool calls."""

    def __init__(
        self,
        configs: Sequence[MCPServerConfig] = (),
        *,
        image_dir: Path | None = None,
        oauth_manager: Any | None = None,
        schema_cache_path: Path | None = None,
    ) -> None:
        self._configs: dict[str, MCPServerConfig] = {c.name: c for c in configs if c.enabled}
        self._image_dir: Path | None = Path(image_dir).expanduser().resolve() if image_dir is not None else None
        self._oauth = oauth_manager
        self._schema_cache: MCPSchemaCache | None = (
            MCPSchemaCache(schema_cache_path) if schema_cache_path is not None else None
        )
        self._reconnect_policy = ReconnectPolicy()
        self._dirty_servers: set[str] = set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._stacks: dict[str, AsyncExitStack] = {}
        self._sessions: dict[str, Any] = {}
        self._health: dict[str, MCPServerHealth] = {
            c.name: MCPServerHealth(name=c.name, transport=c.transport, connected=False)
            for c in self._configs.values()
        }
        self._discovered_tools: list[dict[str, Any]] = []

    @staticmethod
    def _config_cache_entry(cfg: MCPServerConfig) -> dict[str, Any]:
        return {
            "name": cfg.name,
            "command": cfg.command,
            "args": list(cfg.args),
            "url": cfg.url,
            "auth": "oauth" if cfg.headers.get("Authorization") else "",
            "sandbox": cfg.sandbox_workspace,
            "env": dict(cfg.env),
            "headers": dict(cfg.headers),
            "tools": {
                "include": list(cfg.tool_policy.include),
                "exclude": list(cfg.tool_policy.exclude),
                "max": cfg.tool_policy.max_tools,
                "gated": cfg.tool_policy.gated,
            },
        }

    def get_cached_tools(self, server_name: str) -> list[dict[str, Any]]:
        """Read discovery-only cached schemas for fast startup introspection (never cached auth)."""
        if self._schema_cache is None:
            return []
        cfg = self._configs.get(server_name)
        digest = self._schema_cache.config_digest(self._config_cache_entry(cfg)) if cfg is not None else None
        entries = self._schema_cache.get(server_name, expected_digest=digest)
        if not entries:
            return []
        return [
            {
                "server": e.server_name,
                "original_name": e.tool_name,
                "name": e.agent_name,
                "description": e.description,
                "schema": e.input_schema,
            }
            for e in entries
        ]

    def dirty_servers(self) -> list[str]:
        """Return server names that emitted ``notifications/tools/list_changed`` since last refresh."""
        with self._lock:
            return sorted(self._dirty_servers)

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        with self._lock:
            if self._loop is None:
                loop = asyncio.new_event_loop()
                t = threading.Thread(target=loop.run_forever, name="jaeger-mcp-loop", daemon=True)
                t.start()
                self._loop = loop
                self._thread = t
            return self._loop

    def _run(self, coro: Any, timeout: float = 35.0) -> Any:
        loop = self._ensure_loop()
        fut = asyncio.run_coroutine_threadsafe(coro, loop)
        return fut.result(timeout=timeout)

    async def _connect_one(self, cfg: MCPServerConfig) -> list[dict[str, Any]]:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        stack = AsyncExitStack()
        effective_headers = dict(cfg.headers)
        oauth_secrets: set[str] = set()
        if self._oauth is not None and cfg.transport in ("streamable_http", "sse"):
            try:
                tok = self._oauth.ensure_valid_token(cfg.name)
                if tok is not None and tok.access_token:
                    effective_headers["Authorization"] = f"{tok.token_type or 'Bearer'} {tok.access_token}"
                    oauth_secrets.add(tok.access_token)
                    if tok.refresh_token:
                        oauth_secrets.add(tok.refresh_token)
            except Exception:  # noqa: BLE001
                pass
        try:
            if cfg.transport == "stdio":
                cmd = cfg.command
                args = list(cfg.args)
                if cfg.sandbox_workspace and os.uname().sysname == "Darwin":
                    cmd, args, _ = wrap_stdio_with_seatbelt(cmd, args)
                env = {**os.environ, **dict(cfg.env)} if cfg.env else None
                params = StdioServerParameters(command=cmd, args=args, env=env)
                read, write = await stack.enter_async_context(stdio_client(params))
            elif cfg.transport == "streamable_http":
                from mcp.client.streamable_http import streamablehttp_client

                read, write, _ = await stack.enter_async_context(
                    streamablehttp_client(cfg.url, headers=effective_headers or None)
                )
            elif cfg.transport == "sse":
                from mcp.client.sse import sse_client

                read, write = await stack.enter_async_context(
                    sse_client(cfg.url, headers=effective_headers or None)
                )
            else:
                raise ValueError(f"Unsupported MCP transport: {cfg.transport!r}")

            async def _on_server_message(message: Any) -> None:
                # Detect MCP notifications/tools/list_changed and invalidate discovery cache
                root = getattr(message, "root", message)
                method = str(getattr(root, "method", "") or "")
                cls_name = type(root).__name__
                if method == "notifications/tools/list_changed" or "ToolListChanged" in cls_name:
                    with self._lock:
                        self._dirty_servers.add(cfg.name)
                    if self._schema_cache is not None:
                        try:
                            self._schema_cache.invalidate(cfg.name)
                        except Exception:  # noqa: BLE001
                            pass

            try:
                session = await stack.enter_async_context(
                    ClientSession(read, write, message_handler=_on_server_message)
                )
            except TypeError:
                session = await stack.enter_async_context(ClientSession(read, write))
            await session.initialize()

            # Paginate list_tools across nextCursor (MCP 2025-03-26 pagination spec)
            sdk_tools: list[Any] = []
            cursor: str | None = None
            for _ in range(MAX_MCP_PAGES):
                try:
                    listed = await session.list_tools(cursor=cursor) if cursor else await session.list_tools()
                except TypeError:
                    listed = await session.list_tools()
                    sdk_tools.extend(getattr(listed, "tools", []) or [])
                    break
                sdk_tools.extend(getattr(listed, "tools", []) or [])
                next_cur = getattr(listed, "nextCursor", None) or getattr(listed, "next_cursor", None)
                if not next_cur or next_cur == cursor:
                    break
                cursor = str(next_cur)

            allowed_names = set(cfg.tool_policy.filter_tools([str(getattr(t, "name", "")) for t in sdk_tools]))
            raw_tools: list[dict[str, Any]] = []
            for t in sdk_tools:
                if t.name not in allowed_names:
                    continue
                raw_tools.append({
                    "server": cfg.name,
                    "original_name": t.name,
                    "name": agent_tool_name(cfg.name, t.name),
                    "description": str(t.description or ""),
                    "schema": dict(getattr(t, "inputSchema", None) or {"type": "object", "properties": {}}),
                    "annotations": _extract_tool_annotations(t),
                })
            kept, _report = enforce_mcp_schema_budget(raw_tools)
            if self._schema_cache is not None:
                try:
                    digest = self._schema_cache.config_digest(self._config_cache_entry(cfg))
                    self._schema_cache.put(
                        cfg.name,
                        digest,
                        [
                            CachedToolEntry(
                                server_name=cfg.name,
                                tool_name=str(item["original_name"]),
                                agent_name=str(item["name"]),
                                description=str(item.get("description") or ""),
                                input_schema=dict(item.get("schema") or {}),
                            )
                            for item in kept
                        ],
                    )
                except Exception:  # noqa: BLE001
                    pass
            with self._lock:
                self._dirty_servers.discard(cfg.name)
            self._reconnect_policy.record_success(cfg.name)
            self._stacks[cfg.name] = stack
            self._sessions[cfg.name] = session
            self._health[cfg.name] = MCPServerHealth(
                name=cfg.name,
                transport=cfg.transport,
                connected=True,
                tools_count=len(kept),
                last_checked_at=time.time(),
            )
            return list(kept)
        except BaseException as exc:  # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            try:
                await stack.aclose()
            except BaseException:  # noqa: BLE001 — anyio cancel-scope teardown after HTTP/transport failure
                pass
            known_secrets = {v for v in effective_headers.values() if v} | {v for v in cfg.env.values() if v} | oauth_secrets
            err_msg = self._format_connect_error(exc, known_secrets)
            self._health[cfg.name] = MCPServerHealth(
                name=cfg.name,
                transport=cfg.transport,
                connected=False,
                error=err_msg[:300],
                last_checked_at=time.time(),
            )
            return []

    @staticmethod
    def _format_connect_error(exc: BaseException, known_secrets: set[str] | None = None) -> str:
        """Unwrap Python 3.12 BaseExceptionGroup / anyio CancelledError into a clear redacted error."""
        parts: list[str] = []
        sub = getattr(exc, "exceptions", None)
        if sub:
            for item in sub[:3]:
                text = f"{type(item).__name__}: {item}".strip(": ")
                if text:
                    parts.append(text)
        raw = "; ".join(parts) if parts else (f"{type(exc).__name__}: {exc}".strip(": ") or type(exc).__name__)
        return redact_secrets(raw, known_secrets)

    def connect_all(self) -> list[dict[str, Any]]:
        """Connect to all enabled configured MCP servers and return budget-enforced tool specs."""
        if not self._configs:
            return []
        all_tools: list[dict[str, Any]] = []
        for cfg in self._configs.values():
            try:
                all_tools.extend(self._run(self._connect_one(cfg), timeout=cfg.timeout_s + 5.0))
            except BaseException as exc:  # noqa: BLE001
                if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                    raise
                oauth_sec = self._oauth.store.known_secrets() if self._oauth is not None else set()
                known_secrets = {v for v in cfg.headers.values() if v} | {v for v in cfg.env.values() if v} | oauth_sec
                self._health[cfg.name] = MCPServerHealth(
                    name=cfg.name,
                    transport=cfg.transport,
                    connected=False,
                    error=self._format_connect_error(exc, known_secrets)[:300],
                    last_checked_at=time.time(),
                )
        self._discovered_tools = all_tools
        return list(all_tools)

    def call_tool(self, server_name: str, tool_name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        session = self._sessions.get(server_name)
        if session is None:
            return {"ok": False, "error": f"MCP server '{server_name}' is not connected"}

        cfg = self._configs.get(server_name)
        known_secrets: set[str] = set()
        if cfg is not None:
            known_secrets.update(v for v in cfg.headers.values() if v)
            known_secrets.update(v for v in cfg.env.values() if v)

        async def _invoke() -> dict[str, Any]:
            res = await session.call_tool(tool_name, dict(arguments or {}))
            output, images = extract_mcp_content(
                getattr(res, "content", []) or [],
                image_dir=self._image_dir,
                server_name=server_name,
                tool_name=tool_name,
                secrets=known_secrets,
            )
            is_err = bool(getattr(res, "isError", False))
            return {
                "ok": not is_err,
                "output": output,
                "images": images,
                "error": output if is_err else None,
            }

        timeout = cfg.timeout_s if cfg else 30.0
        try:
            result = self._run(_invoke(), timeout=timeout)
        except Exception as exc:  # noqa: BLE001
            result = {"ok": False, "error": redact_secrets(str(exc), known_secrets)}

        # Transparent 1-shot OAuth refresh + reconnect on expired/401 token errors
        err_low = str(result.get("error") or "").lower()
        if (
            not result.get("ok")
            and self._oauth is not None
            and cfg is not None
            and cfg.transport in ("streamable_http", "sse")
            and any(k in err_low for k in ("401", "unauthorized", "expired", "invalid_token", "invalid token"))
        ):
            try:
                refreshed = self._oauth.ensure_valid_token(server_name, force_refresh=True)
                if refreshed is not None and refreshed.access_token:
                    known_secrets.add(refreshed.access_token)
                    self._run(self._reconnect_one(cfg), timeout=cfg.timeout_s + 5.0)
                    session = self._sessions.get(server_name)
                    if session is not None:
                        result = self._run(_invoke(), timeout=timeout)
            except Exception:  # noqa: BLE001
                pass
        # Safe bounded auto-reconnect for strictly read-only servers on transport/pipe break
        if (
            not result.get("ok")
            and cfg is not None
            and any(k in err_low for k in ("broken pipe", "connection reset", "closed", "eof", "disconnected"))
        ):
            srv_tools = [t["original_name"] for t in self._discovered_tools if t.get("server") == server_name]
            strictly_ro = cfg.tool_policy.is_strictly_read_only_catalog(srv_tools)
            if self._reconnect_policy.can_auto_reconnect(server_name, strictly_read_only=strictly_ro):
                try:
                    delay = self._reconnect_policy.next_delay(server_name)
                    if delay > 0:
                        time.sleep(min(delay, 2.0))
                    self._run(self._reconnect_one(cfg), timeout=cfg.timeout_s + 5.0)
                    session = self._sessions.get(server_name)
                    if session is not None:
                        result = self._run(_invoke(), timeout=timeout)
                except Exception:  # noqa: BLE001
                    pass
        return result

    def list_resources(self, server_name: str) -> dict[str, Any]:
        """List MCP resources exposed by a connected server (with nextCursor pagination)."""
        session = self._sessions.get(server_name)
        if session is None:
            return {"ok": False, "error": f"MCP server '{server_name}' is not connected", "resources": []}
        cfg = self._configs.get(server_name)
        timeout = cfg.timeout_s if cfg else 30.0

        async def _list() -> list[dict[str, Any]]:
            out: list[dict[str, Any]] = []
            cursor: str | None = None
            for _ in range(MAX_MCP_PAGES):
                try:
                    res = await session.list_resources(cursor=cursor) if cursor else await session.list_resources()
                except TypeError:
                    res = await session.list_resources()
                    for item in getattr(res, "resources", []) or []:
                        out.append({
                            "uri": str(getattr(item, "uri", "")),
                            "name": str(getattr(item, "name", "")),
                            "description": str(getattr(item, "description", "") or ""),
                            "mimeType": str(getattr(item, "mimeType", "") or ""),
                        })
                    break
                for item in getattr(res, "resources", []) or []:
                    out.append({
                        "uri": str(getattr(item, "uri", "")),
                        "name": str(getattr(item, "name", "")),
                        "description": str(getattr(item, "description", "") or ""),
                        "mimeType": str(getattr(item, "mimeType", "") or ""),
                    })
                next_cur = getattr(res, "nextCursor", None) or getattr(res, "next_cursor", None)
                if not next_cur or next_cur == cursor:
                    break
                cursor = str(next_cur)
            return out

        try:
            resources = self._run(_list(), timeout=timeout)
            return {"ok": True, "server": server_name, "count": len(resources), "resources": resources}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "server": server_name, "error": str(exc), "resources": []}

    def read_resource(self, server_name: str, uri: str) -> dict[str, Any]:
        """Read a single MCP resource URI from a connected server."""
        session = self._sessions.get(server_name)
        if session is None:
            return {"ok": False, "error": f"MCP server '{server_name}' is not connected"}
        cfg = self._configs.get(server_name)
        known_secrets: set[str] = set()
        if cfg is not None:
            known_secrets.update(v for v in cfg.headers.values() if v)
            known_secrets.update(v for v in cfg.env.values() if v)
        if self._oauth is not None:
            known_secrets.update(self._oauth.store.known_secrets())
        timeout = cfg.timeout_s if cfg else 30.0

        async def _read() -> dict[str, Any]:
            res = await session.read_resource(uri)
            contents = getattr(res, "contents", []) or []
            parts: list[str] = []
            blobs: list[dict[str, Any]] = []
            for c in contents:
                txt = getattr(c, "text", None)
                if txt is not None:
                    parts.append(str(txt))
                elif getattr(c, "blob", None):
                    mime = str(getattr(c, "mimeType", "") or "application/octet-stream")
                    b_out, imgs = extract_mcp_content(
                        [{"type": "resource", "resource": {"mimeType": mime, "blob": getattr(c, "blob")}}],
                        image_dir=self._image_dir,
                        server_name=server_name,
                        tool_name="read_resource",
                        secrets=known_secrets,
                    )
                    if b_out:
                        parts.append(b_out)
                    blobs.extend(imgs)
            return {
                "ok": True,
                "server": server_name,
                "uri": uri,
                "content": redact_secrets("\n".join(parts), known_secrets),
                "images": blobs,
            }

        try:
            return self._run(_read(), timeout=timeout)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "server": server_name, "uri": uri, "error": redact_secrets(str(exc), known_secrets)}

    def list_prompts(self, server_name: str) -> dict[str, Any]:
        """List MCP prompts exposed by a connected server (with nextCursor pagination)."""
        session = self._sessions.get(server_name)
        if session is None:
            return {"ok": False, "error": f"MCP server '{server_name}' is not connected", "prompts": []}
        cfg = self._configs.get(server_name)
        timeout = cfg.timeout_s if cfg else 30.0

        async def _list() -> list[dict[str, Any]]:
            specs: list[MCPPromptSpec] = []
            cursor: str | None = None
            for _ in range(MAX_MCP_PAGES):
                try:
                    res = await session.list_prompts(cursor=cursor) if cursor else await session.list_prompts()
                except TypeError:
                    res = await session.list_prompts()
                    for p in getattr(res, "prompts", []) or []:
                        args = tuple(
                            {
                                "name": str(getattr(a, "name", "")),
                                "description": str(getattr(a, "description", "") or ""),
                                "required": bool(getattr(a, "required", False)),
                            }
                            for a in (getattr(p, "arguments", None) or ())
                        )
                        specs.append(MCPPromptSpec(
                            server_name=server_name,
                            name=str(getattr(p, "name", "")),
                            description=str(getattr(p, "description", "") or ""),
                            arguments=args,
                        ))
                    break
                for p in getattr(res, "prompts", []) or []:
                    args = tuple(
                        {
                            "name": str(getattr(a, "name", "")),
                            "description": str(getattr(a, "description", "") or ""),
                            "required": bool(getattr(a, "required", False)),
                        }
                        for a in (getattr(p, "arguments", None) or ())
                    )
                    specs.append(MCPPromptSpec(
                        server_name=server_name,
                        name=str(getattr(p, "name", "")),
                        description=str(getattr(p, "description", "") or ""),
                        arguments=args,
                    ))
                next_cur = getattr(res, "nextCursor", None) or getattr(res, "next_cursor", None)
                if not next_cur or next_cur == cursor:
                    break
                cursor = str(next_cur)
            return [
                {
                    "name": s.name,
                    "qualified_name": s.qualified_name,
                    "description": s.description,
                    "arguments": list(s.arguments),
                }
                for s in specs
            ]

        try:
            prompts = self._run(_list(), timeout=timeout)
            return {"ok": True, "server": server_name, "count": len(prompts), "prompts": prompts}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "server": server_name, "error": str(exc), "prompts": []}

    def get_prompt(
        self,
        server_name: str,
        prompt_name: str,
        arguments: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """Resolve an MCP prompt template from a connected server."""
        session = self._sessions.get(server_name)
        if session is None:
            return {"ok": False, "error": f"MCP server '{server_name}' is not connected"}
        cfg = self._configs.get(server_name)
        timeout = cfg.timeout_s if cfg else 30.0

        async def _get() -> dict[str, Any]:
            res = await session.get_prompt(prompt_name, dict(arguments or {}))
            msgs: list[dict[str, Any]] = []
            for m in getattr(res, "messages", []) or []:
                role = str(getattr(m, "role", "user"))
                content = getattr(m, "content", None)
                text = getattr(content, "text", None) if content is not None else None
                msgs.append({"role": role, "content": str(text if text is not None else content or "")})
            return {
                "ok": True,
                "server": server_name,
                "prompt": prompt_name,
                "description": str(getattr(res, "description", "") or ""),
                "messages": msgs,
            }

        try:
            return self._run(_get(), timeout=timeout)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "server": server_name, "prompt": prompt_name, "error": str(exc)}

    async def _reconnect_one(self, cfg: MCPServerConfig) -> list[dict[str, Any]]:
        old_stack = self._stacks.pop(cfg.name, None)
        self._sessions.pop(cfg.name, None)
        if old_stack is not None:
            try:
                await old_stack.aclose()
            except BaseException:  # noqa: BLE001
                pass
        return await self._connect_one(cfg)

    def register_into_registry(self, registry: Any) -> int:
        """Connect configured MCP servers and register every discovered tool into a ToolRegistry."""
        tools = self.connect_all()
        count = 0
        for spec in tools:
            srv = spec["server"]
            orig = spec["original_name"]
            namespaced = spec["name"]

            from jaeger_contracts import ToolResult
            from jaeger_tools import ToolSpec

            def _make_handler(s: str, o: str, n: str):
                def _handler(args: Mapping[str, Any]) -> ToolResult:
                    res = self.call_tool(s, o, args)
                    if not res.get("ok"):
                        return ToolResult(tool_name=n, ok=False, error=str(res.get("error") or "MCP tool failed"))
                    meta = {"images": list(res.get("images") or [])} if res.get("images") else {}
                    return ToolResult(tool_name=n, ok=True, output=str(res.get("output") or ""), metadata=meta)

                return _handler

            cfg = self._configs.get(srv)
            annotations = spec.get("annotations") if isinstance(spec.get("annotations"), Mapping) else {}
            policy_ro = cfg.tool_policy.is_read_only(orig) if cfg is not None else False
            trust_ann = bool(cfg.trust_annotations) if cfg is not None else False
            is_destructive = annotations.get("destructiveHint") is True
            if policy_ro and not is_destructive:
                is_read_only = True
                tier = "read_only"
            elif is_destructive:
                is_read_only = False
                tier = "external_effect"
            elif trust_ann and annotations.get("readOnlyHint") is True:
                is_read_only = True
                tier = "read_only"
            else:
                is_read_only = False
                tier = "write_local"

            registry.register(
                ToolSpec(
                    name=namespaced,
                    description=spec.get("description") or f"MCP tool {orig} on {srv}",
                    schema=spec.get("schema") or {"type": "object", "properties": {}},
                    handler=_make_handler(srv, orig, namespaced),
                    read_only=is_read_only,
                    tier=tier,
                    source=f"mcp:{srv}",
                )
            )
            count += 1
        return count

    def list_servers_health(self) -> list[dict[str, Any]]:
        oauth_map = self._oauth.store.list_public() if self._oauth is not None else {}
        out: list[dict[str, Any]] = []
        for h in self._health.values():
            row = h.to_dict()
            cfg = self._configs.get(h.name)
            if cfg is not None and cfg.url:
                row["url"] = cfg.url
            if h.name in oauth_map:
                row["oauth"] = oauth_map[h.name]
            out.append(row)
        return out

    def reload(self, configs: Sequence[MCPServerConfig], *, registry: Any = None) -> list[dict[str, Any]]:
        """Hot-reload MCP connections & tools without restarting the host Gateway."""
        self.close()
        self._configs = {c.name: c for c in configs if c.enabled}
        self._health = {
            c.name: MCPServerHealth(name=c.name, transport=c.transport, connected=False)
            for c in self._configs.values()
        }
        self._discovered_tools = []
        if self._configs:
            if registry is not None:
                self.register_into_registry(registry)
            else:
                self.connect_all()
        return self.list_servers_health()

    def close(self) -> None:
        if self._loop is None:
            return

        async def _shutdown() -> None:
            for stack in list(self._stacks.values()):
                try:
                    await stack.aclose()
                except Exception:  # noqa: BLE001
                    pass
            self._stacks.clear()
            self._sessions.clear()

        try:
            self._run(_shutdown(), timeout=5.0)
        except Exception:  # noqa: BLE001
            pass
        self._loop.call_soon_threadsafe(self._loop.stop)
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        self._loop = None
        self._thread = None


__all__ = [
    "LiveMCPManager",
    "MAX_MCP_IMAGE_BYTES",
    "MCPServerConfig",
    "MCPServerHealth",
    "extract_mcp_content",
    "load_mcp_server_configs",
    "remove_mcp_server_config",
    "save_mcp_server_config",
]
