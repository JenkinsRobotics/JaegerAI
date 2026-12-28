"""Live MCP client manager backed by the official ``mcp`` SDK (stdio, Streamable HTTP, SSE).

Combines Hermes-style server discovery, liveness tracking, secret redaction,
and Codex-style 8KB/64KB schema budgets with zero idle overhead when no servers
are configured. Runs its async client sessions on a dedicated daemon event-loop
thread so sync ``ToolRegistry`` handlers can call live MCP tools safely.
"""

from __future__ import annotations

import asyncio
import logging
import base64
import hashlib
import os
import re
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import AsyncExitStack, suppress
from pathlib import Path
from typing import Any

from .policy import MCPToolPolicy, agent_tool_name, redact_secrets
from .protocol import MCPPromptSpec, ReconnectPolicy
from .registry import (
    MCPServerConfig,
    MCPServerHealth,
    ToolBindings,
    discover_tools,
    load_mcp_server_configs,
    remove_mcp_server_config,
    save_mcp_server_config,
    sdk_field,
)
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


_AUTH_ERROR_MARKERS = (
    "401",
    "403",
    "unauthorized",
    "unauthenticated",
    "needs_auth",
    "needs auth",
    "token expired",
    "invalid_token",
    "oauth",
    "authorization required",
    "sign in",
)


def compute_mcp_auth_state(
    *,
    enabled: bool,
    connected: bool,
    error: str = "",
    oauth: Mapping[str, Any] | None = None,
    pending_oauth: bool = False,
) -> str:
    """Derive a normalized connector health/auth pill state."""
    if not enabled:
        return "disabled"
    if pending_oauth:
        return "pending"
    if connected:
        return "connected"
    err_low = str(error or "").strip().lower()
    if (isinstance(oauth, Mapping) and bool(oauth.get("expired"))) or any(
        marker in err_low for marker in _AUTH_ERROR_MARKERS
    ):
        return "needs_auth"
    if err_low:
        return "failed"
    return "unknown"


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
        self._updates = threading.RLock()
        self._bindings = ToolBindings()
        self._stacks: dict[str, AsyncExitStack] = {}
        self._sessions: dict[str, Any] = {}
        self._health: dict[str, MCPServerHealth] = {
            c.name: MCPServerHealth(name=c.name, transport=c.transport, connected=False)
            for c in self._configs.values()
        }
        self._discovered_tools: list[dict[str, Any]] = []

    def get_cached_tools(self, server_name: str) -> list[dict[str, Any]]:
        """Read discovery-only cached schemas for fast startup introspection (never cached auth)."""
        if self._schema_cache is None:
            return []
        cfg = self._configs.get(server_name)
        if cfg is None:
            return []
        digest = self._schema_cache.config_digest(cfg.cache_entry())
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
        try:
            return fut.result(timeout=timeout)
        except TimeoutError:
            fut.cancel()
            raise

    async def _connect_one(self, cfg: MCPServerConfig) -> list[dict[str, Any]]:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        stack = AsyncExitStack()
        effective_headers = dict(cfg.headers)
        oauth_secrets: set[str] = set()
        if self._oauth is not None and cfg.transport in ("streamable_http", "sse"):
            with suppress(Exception):
                tok = self._oauth.ensure_valid_token(cfg.name)
                if tok is not None and tok.access_token:
                    effective_headers["Authorization"] = f"{tok.token_type or 'Bearer'} {tok.access_token}"
                    oauth_secrets.add(tok.access_token)
                    if tok.refresh_token:
                        oauth_secrets.add(tok.refresh_token)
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
                        with suppress(Exception):
                            self._schema_cache.invalidate(cfg.name)

            try:
                session = await stack.enter_async_context(
                    ClientSession(read, write, message_handler=_on_server_message)
                )
            except TypeError:
                session = await stack.enter_async_context(ClientSession(read, write))
            await session.initialize()

            kept = await discover_tools(session, cfg, MAX_MCP_PAGES)
            if self._schema_cache is not None:
                with suppress(Exception):
                    digest = self._schema_cache.config_digest(cfg.cache_entry())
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
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            with suppress(Exception, asyncio.CancelledError):
                await stack.aclose()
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
        """Connect to all enabled configured MCP servers concurrently with bounded timeouts."""
        if not self._configs:
            return []
        configs = list(self._configs.values())

        async def _connect_bounded(cfg: MCPServerConfig) -> list[dict[str, Any]]:
            per_server_timeout = min(max(3.0, float(cfg.timeout_s)), 15.0)
            try:
                return await asyncio.wait_for(self._connect_one(cfg), timeout=per_server_timeout)
            except BaseException as exc:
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
                return []

        collected: list[dict[str, Any]] = []

        async def _connect_and_collect(cfg: MCPServerConfig) -> None:
            batch = await _connect_bounded(cfg)
            if batch:
                collected.extend(batch)

        async def _connect_all_parallel() -> list[dict[str, Any]]:
            await asyncio.gather(*(_connect_and_collect(cfg) for cfg in configs), return_exceptions=False)
            return list(collected)

        try:
            all_tools = self._run(_connect_all_parallel(), timeout=20.0)
        except (TimeoutError, OSError, RuntimeError) as exc:
            logging.getLogger(__name__).warning("MCP connect_all failed/timed out cleanly: %s", exc)
            now = time.time()
            for cfg in configs:
                existing = self._health.get(cfg.name)
                if existing is None or (not existing.connected and not existing.error):
                    self._health[cfg.name] = MCPServerHealth(
                        name=cfg.name,
                        transport=cfg.transport,
                        connected=False,
                        error=f"Connection timed out: {exc}"[:300],
                        last_checked_at=now,
                    )
            all_tools = list(collected)
        self._discovered_tools = all_tools
        return list(all_tools)

    def call_tool(
        self, server_name: str, tool_name: str, arguments: Mapping[str, Any],
        *, current: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        session = self._sessions.get(server_name)
        cfg = self._configs.get(server_name)
        if session is None or cfg is None:
            return {"ok": False, "error": f"MCP server '{server_name}' is not connected"}

        def active() -> bool:
            return (self._sessions.get(server_name) is session and self._configs.get(server_name) is cfg
                    and server_name not in self._dirty_servers and (current is None or current()))

        if not active() or not any(
            t["server"] == server_name and t["original_name"] == tool_name for t in self._discovered_tools
        ):
            return {"ok": False, "error": "MCP tool changed or unavailable. Refresh the server catalog."}
        known_secrets: set[str] = set()
        if cfg is not None:
            known_secrets.update(v for v in cfg.headers.values() if v)
            known_secrets.update(v for v in cfg.env.values() if v)

        async def _invoke() -> dict[str, Any]:
            if not active():
                return {"ok": False, "error": "MCP tool changed before dispatch. Refresh the server catalog."}
            res = await session.call_tool(tool_name, dict(arguments or {}))
            output, images = extract_mcp_content(
                sdk_field(res, "content") or [],
                image_dir=self._image_dir,
                server_name=server_name,
                tool_name=tool_name,
                secrets=known_secrets,
            )
            is_err = bool(sdk_field(res, "is_error", "isError"))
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
            and active()
            and self._oauth is not None
            and cfg is not None
            and cfg.transport in ("streamable_http", "sse")
            and any(k in err_low for k in ("401", "unauthorized", "expired", "invalid_token", "invalid token"))
        ):
            with suppress(Exception):
                refreshed = self._oauth.ensure_valid_token(server_name, force_refresh=True)
                if refreshed is not None and refreshed.access_token:
                    known_secrets.add(refreshed.access_token)
                    self._run(self._reconnect_one(cfg), timeout=cfg.timeout_s + 5.0)
                    session = self._sessions.get(server_name)
                    if session is not None:
                        result = self._run(_invoke(), timeout=timeout)
        # Safe bounded auto-reconnect for strictly read-only servers on transport/pipe break
        if (
            not result.get("ok")
            and active()
            and cfg is not None
            and any(k in err_low for k in ("broken pipe", "connection reset", "closed", "eof", "disconnected"))
        ):
            srv_tools = [t["original_name"] for t in self._discovered_tools if t.get("server") == server_name]
            strictly_ro = cfg.tool_policy.is_strictly_read_only_catalog(srv_tools)
            if self._reconnect_policy.can_auto_reconnect(server_name, strictly_read_only=strictly_ro):
                with suppress(Exception):
                    delay = self._reconnect_policy.next_delay(server_name)
                    if delay > 0:
                        time.sleep(min(delay, 2.0))
                    self._run(self._reconnect_one(cfg), timeout=cfg.timeout_s + 5.0)
                    session = self._sessions.get(server_name)
                    if session is not None:
                        result = self._run(_invoke(), timeout=timeout)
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
                        [{"type": "resource", "resource": {"mimeType": mime, "blob": c.blob}}],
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

    async def _disconnect_one(self, name: str) -> None:
        old_stack = self._stacks.pop(name, None)
        self._sessions.pop(name, None)
        if old_stack is not None:
            with suppress(Exception, asyncio.CancelledError):
                await old_stack.aclose()

    async def _reconnect_one(self, cfg: MCPServerConfig) -> list[dict[str, Any]]:
        if self._configs.get(cfg.name) is not cfg:
            return []
        await self._disconnect_one(cfg.name)
        if self._configs.get(cfg.name) is not cfg:
            return []
        tools = await self._connect_one(cfg)
        if tools != [t for t in self._discovered_tools if t["server"] == cfg.name]:
            with self._lock:
                self._dirty_servers.add(cfg.name)
        return tools

    def register_into_registry(self, registry: Any) -> int:
        """Connect configured MCP servers and register every discovered tool into a ToolRegistry."""
        with self._updates:
            self._bindings.discard()
            tools = self.connect_all()
            return sum(
                self._bindings.publish(registry, self._configs[tool["server"]], tool, self.call_tool)
                for tool in tools
            )

    def list_servers_health(self) -> list[dict[str, Any]]:
        oauth_map = self._oauth.store.list_public() if self._oauth is not None else {}
        pending_servers: set[str] = set()
        known_secrets: set[str] = set()
        if self._oauth is not None:
            list_flows = getattr(self._oauth, "list_flows", None)
            if callable(list_flows):
                for flow in list_flows():
                    if isinstance(flow, Mapping) and flow.get("status") == "pending":
                        sname = str(flow.get("server_name") or "").strip()
                        if sname:
                            pending_servers.add(sname)
            secrets_fn = getattr(self._oauth.store, "known_secrets", None)
            if callable(secrets_fn):
                known_secrets.update(secrets_fn())
        out: list[dict[str, Any]] = []
        for h in self._health.values():
            row = h.to_dict()
            cfg = self._configs.get(h.name)
            enabled = True
            row_secrets = set(known_secrets)
            if cfg is not None:
                enabled = cfg.enabled
                row["enabled"] = cfg.enabled
                row["tool_policy"] = cfg.tool_policy.to_dict()
                if cfg.url:
                    row["url"] = cfg.url
                if cfg.account_label:
                    row["account_label"] = cfg.account_label
                if cfg.instructions:
                    row["instructions"] = cfg.instructions
                if cfg.preset_id:
                    row["preset_id"] = cfg.preset_id
                row_secrets.update(v for v in cfg.headers.values() if v)
                row_secrets.update(v for v in cfg.env.values() if v)
            if row.get("error") and row_secrets:
                row["error"] = str(redact_secrets(row["error"], row_secrets))
            oauth_row = oauth_map.get(h.name)
            if oauth_row is not None:
                row["oauth"] = oauth_row
            row["auth_state"] = compute_mcp_auth_state(
                enabled=enabled,
                connected=bool(row.get("connected")),
                error=str(row.get("error") or ""),
                oauth=oauth_row if isinstance(oauth_row, Mapping) else None,
                pending_oauth=h.name in pending_servers,
            )
            out.append(row)
        return out

    def list_server_tools(
        self,
        server_name: str,
        *,
        cfg_override: MCPServerConfig | None = None,
    ) -> list[dict[str, Any]]:
        """List known tools for one MCP server along with effective allow/ask/block permissions."""
        cfg = cfg_override or self._configs.get(server_name)
        policy = cfg.tool_policy if cfg is not None else MCPToolPolicy()
        by_name: dict[str, str] = {}
        for row in self._discovered_tools:
            if row.get("server") == server_name:
                orig = str(row.get("original_name") or "").strip()
                if orig:
                    by_name[orig] = str(row.get("description") or "")
        for row in self.get_cached_tools(server_name):
            orig = str(row.get("original_name") or row.get("name") or "").strip()
            if orig and orig not in by_name:
                by_name[orig] = str(row.get("description") or "")
        for pat in (*policy.include, *policy.exclude, *policy.read_only):
            clean = str(pat).strip()
            if clean and not any(ch in clean for ch in ("*", "?", "[")):
                by_name.setdefault(clean, "")
        tools: list[dict[str, Any]] = []
        for orig in sorted(by_name):
            perm = policy.permission_for(orig)
            tools.append(
                {
                    "name": orig,
                    "agent_name": agent_tool_name(server_name, orig),
                    "description": by_name[orig],
                    "permission": perm,
                    "read_only": policy.is_read_only(orig),
                    "blocked": perm == "block",
                }
            )
        return tools

    def connector_instructions(self) -> list[dict[str, str]]:
        """Return active per-connector custom instructions for enabled MCP servers."""
        items: list[dict[str, str]] = []
        for cfg in self._configs.values():
            if not cfg.enabled or not cfg.instructions.strip():
                continue
            items.append(
                {
                    "name": cfg.name,
                    "account_label": cfg.account_label,
                    "preset_id": cfg.preset_id,
                    "instructions": cfg.instructions.strip(),
                }
            )
        return items

    def configure(self, configs: Sequence[MCPServerConfig]) -> list[dict[str, Any]]:
        """Save-only changes revoke affected sessions without starting any other servers."""
        with self._updates:
            incoming = {c.name: c for c in configs if c.enabled}
            for name, old in tuple(self._configs.items()):
                if incoming.get(name) == old:
                    incoming[name] = old
                    continue
                self._configs.pop(name)
                self._bindings.discard(name)
                self._health.pop(name, None)
                self._discovered_tools = [t for t in self._discovered_tools if t["server"] != name]
                with self._lock:
                    self._dirty_servers.discard(name)
                if name in self._sessions:
                    self._run(self._disconnect_one(name), timeout=5.0)
                if self._schema_cache is not None:
                    self._schema_cache.invalidate(name)
            self._configs = incoming
            for cfg in incoming.values():
                self._health.setdefault(cfg.name, MCPServerHealth(cfg.name, cfg.transport, False))
            return self.list_servers_health()

    def reload(self, configs: Sequence[MCPServerConfig], *, registry: Any = None) -> list[dict[str, Any]]:
        """Hot-reload MCP connections & tools without restarting the host Gateway."""
        with self._updates:
            self.configure(configs)
            self.close()
            if registry is not None:
                self.register_into_registry(registry)
            else:
                self.connect_all()
            return self.list_servers_health()

    def close(self) -> None:
        self._bindings.discard()
        self._discovered_tools = []
        if self._loop is None:
            return

        async def _shutdown() -> None:
            for name in tuple(self._stacks):
                await self._disconnect_one(name)
            self._sessions.clear()

        with suppress(Exception):
            self._run(_shutdown(), timeout=5.0)
        self._loop.call_soon_threadsafe(self._loop.stop)
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        self._loop = None
        self._thread = None


__all__ = [
    "MAX_MCP_IMAGE_BYTES",
    "LiveMCPManager",
    "MCPServerConfig",
    "MCPServerHealth",
    "extract_mcp_content",
    "load_mcp_server_configs",
    "remove_mcp_server_config",
    "save_mcp_server_config",
]
