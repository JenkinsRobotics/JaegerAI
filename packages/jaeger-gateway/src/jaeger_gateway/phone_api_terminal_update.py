"""Jaeger-backed terminal/PTY WebSockets, display WS, update status, and non-destructive ops import."""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time
from pathlib import Path
from typing import Any, Callable

from aiohttp import WSMsgType, web

from .phone_api_state import PhoneBridgeState, json_error, no_store_json, read_json_object
from .runtime_modules.runtime_config_helpers import probe_git_commit

logger = logging.getLogger(__name__)

async def _dispatch_pty_frame(terminal_manager: Any, pty_id: str, raw: str, ws: web.WebSocketResponse) -> None:
    try:
        frame = json.loads(raw)
    except ValueError:
        frame = {"type": "input", "data": raw}
    ftype = frame.get("type") if isinstance(frame, dict) else "input"
    if ftype == "resize" and hasattr(terminal_manager, "resize"):
        await asyncio.to_thread(terminal_manager.resize, pty_id, int(frame.get("cols", 80)), int(frame.get("rows", 24)))
        return
    if ftype == "read" and hasattr(terminal_manager, "read"):
        out = await asyncio.to_thread(terminal_manager.read, pty_id)
        await ws.send_json({"type": "output", "data": out})
        return
    if hasattr(terminal_manager, "send"):
        await asyncio.to_thread(terminal_manager.send, pty_id, str(frame.get("data") or ""))
        if hasattr(terminal_manager, "read"):
            out = await asyncio.to_thread(terminal_manager.read, pty_id)
            await ws.send_json({"type": "output", "data": out})


def register_phone_terminal_update_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    state: PhoneBridgeState,
    store: Any = None,
    workspace_root: Path | None = None,
    terminal_manager: Any = None,
) -> None:
    """Register Jaeger terminal/display WebSockets, git-backed update status, and additive ops import."""
    root = (workspace_root or Path.cwd()).resolve()

    async def update_check(request: web.Request) -> web.Response:
        await require_auth(request)
        commit = await asyncio.to_thread(probe_git_commit, root)
        channel = str(state.get_section("update_settings").get("channel") or "0.0.9-dev")
        return no_store_json({
            "current_version": "0.0.9",
            "git_commit": commit,
            "channel": channel,
            "update_available": False,
            "backend": "jaeger",
        })

    async def update_active_work(request: web.Request) -> web.Response:
        await require_auth(request)
        sessions = await asyncio.to_thread(store.list_sessions) if (store is not None and hasattr(store, "list_sessions")) else []
        return no_store_json({"active_runs": 0, "sessions_count": len(sessions or []), "safe_to_restart": True, "backend": "jaeger"})

    async def update_receipt(request: web.Request) -> web.Response:
        await require_auth(request)
        commit = await asyncio.to_thread(probe_git_commit, root)
        return no_store_json({"version": "0.0.9", "git_commit": commit, "status": "current", "backend": "jaeger"})

    async def update_channel(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        channel = str(body.get("channel") or "").strip()
        if not channel:
            return json_error(400, "channel is required.")
        sec = dict(state.get_section("update_settings"))
        sec["channel"] = channel
        state.set_section("update_settings", sec)
        return no_store_json({"ok": True, "channel": channel, "backend": "jaeger"})

    async def ops_import(request: web.Request) -> web.Response:
        await require_auth(request)
        ctype = (request.headers.get("Content-Type") or "").lower()
        payload: dict[str, Any]
        if "multipart/form-data" in ctype:
            reader = await request.multipart()
            raw_bytes = b""
            filename = "import.json"
            while (field := await reader.next()) is not None:
                if field.filename:
                    filename = field.filename
                    raw_bytes = await field.read(decode=False)
                    break
            try:
                parsed = json.loads(raw_bytes.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                return json_error(400, "Import upload must be valid UTF-8 JSON.")
            payload = parsed if isinstance(parsed, dict) else {"items": parsed, "filename": filename}
        else:
            payload = await read_json_object(request)
        sanitized = {k: v for k, v in payload.items() if not any(s in str(k).lower() for s in ("secret", "token", "password", "api_key", "env"))}
        iid = f"imp_{secrets.token_hex(6)}"
        sec = dict(state.get_section("imported_bundles"))
        sec[iid] = {"import_id": iid, "imported_at": time.time(), "keys": sorted(sanitized.keys()), "overwrote_existing": False}
        state.set_section("imported_bundles", sec)
        return no_store_json({"ok": True, "import_id": iid, "overwrote_existing": False, "keys": sorted(sanitized.keys()), "backend": "jaeger"}, status=201)

    async def terminal_ws(request: web.Request) -> web.StreamResponse:
        await require_auth(request)
        if terminal_manager is None or not hasattr(terminal_manager, "start"):
            return no_store_json(
                {"detail": "Jaeger PTY terminal_manager is unavailable on this host.", "reason": "not_supported", "backend": "jaeger"},
                status=503,
            )
        ws = web.WebSocketResponse(max_msg_size=1024 * 1024)
        await ws.prepare(request)
        sid = f"phone_pty_{secrets.token_hex(5)}"
        try:
            started = await asyncio.to_thread(terminal_manager.start, command="/bin/zsh", cwd=str(root))
            pty_id = str((started or {}).get("session_id") or (started or {}).get("id") or sid) if isinstance(started, dict) else str(started or sid)
        except Exception as exc:
            logger.exception("Failed to start Jaeger PTY session")
            await ws.send_json({"type": "error", "detail": f"PTY start failed: {exc}"})
            await ws.close()
            return ws
        await ws.send_json({"type": "ready", "session_id": pty_id, "cwd": str(root), "backend": "jaeger"})
        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    await _dispatch_pty_frame(terminal_manager, pty_id, msg.data, ws)
        finally:
            if hasattr(terminal_manager, "stop"):
                try:
                    await asyncio.to_thread(terminal_manager.stop, pty_id)
                except Exception:
                    logger.exception("Error stopping PTY session %s", pty_id)
        return ws

    async def display_ws(request: web.Request) -> web.StreamResponse:
        await require_auth(request)
        ws = web.WebSocketResponse(max_msg_size=1024 * 1024)
        await ws.prepare(request)
        await ws.send_json({"type": "display.status", "available": True, "backend": "jaeger", "ts": time.time()})
        async for msg in ws:
            if msg.type == WSMsgType.TEXT:
                await ws.send_json({"type": "display.pong", "backend": "jaeger", "ts": time.time()})
        return ws

    app.router.add_get("/api/hermes/update/check", update_check)
    app.router.add_get("/api/hermes/update/active-work", update_active_work)
    app.router.add_get("/api/hermes/update/receipt", update_receipt)
    app.router.add_post("/api/hermes/update/channel", update_channel)
    app.router.add_post("/api/ops/import", ops_import)
    app.router.add_post("/api/ops/import-upload", ops_import)
    app.router.add_get("/api/console", terminal_ws)
    app.router.add_get("/api/host-terminal", terminal_ws)
    app.router.add_get("/api/pty", terminal_ws)
    app.router.add_get("/api/display/ws", display_ws)
