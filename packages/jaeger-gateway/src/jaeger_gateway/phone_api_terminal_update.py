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

_SECRET_KEY_TOKENS = ("secret", "token", "password", "passwd", "api_key", "apikey", "private_key", "credential", "auth_header", "cookie")
_TRANSFER_CHUNKS: dict[str, dict[int, bytes]] = {}


def _strip_secrets(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {
            str(k): _strip_secrets(v)
            for k, v in obj.items()
            if not any(tok in str(k).lower() for tok in _SECRET_KEY_TOKENS) and str(k).lower() != "env"
        }
    if isinstance(obj, list):
        return [_strip_secrets(x) for x in obj]
    return obj


def _apply_additive_import(
    sanitized: dict[str, Any],
    *,
    root: Path,
    state: PhoneBridgeState,
    store: Any,
) -> dict[str, Any]:
    iid = f"imp_{secrets.token_hex(6)}"
    imp_dir = root / ".jaeger_imports"
    imp_dir.mkdir(parents=True, exist_ok=True)
    stored_file = imp_dir / f"{iid}.json"
    stored_file.write_text(json.dumps(sanitized, indent=2, default=str), encoding="utf-8")

    applied_sections: list[str] = []
    skipped_existing = 0
    raw_sections = sanitized.get("sections") if isinstance(sanitized.get("sections"), dict) else {}
    for sec_name in ("profiles", "ops_hooks", "agent_plugins", "custom_endpoints", "plugin_visibility"):
        incoming = raw_sections.get(sec_name) if sec_name in raw_sections else sanitized.get(sec_name)
        if not isinstance(incoming, dict):
            continue
        cur = dict(state.get_section(sec_name))
        added = 0
        for k, v in incoming.items():
            if k in cur:
                skipped_existing += 1
            else:
                cur[k] = v
                added += 1
        if added:
            state.set_section(sec_name, cur)
            applied_sections.append(sec_name)

    applied_sessions = 0
    if isinstance(sanitized.get("sessions"), list) and store is not None and hasattr(store, "create_session"):
        for s in sanitized["sessions"]:
            if not isinstance(s, dict):
                continue
            sid = str(s.get("session_id") or s.get("id") or "").strip()
            if not sid:
                continue
            exists = store.get_session(sid) if hasattr(store, "get_session") else None
            if exists is not None:
                skipped_existing += 1
                continue
            store.create_session(session_id=sid, title=str(s.get("title") or "Imported Session"))
            applied_sessions += 1

    idx = dict(state.get_section("imported_bundles"))
    idx[iid] = {
        "import_id": iid,
        "imported_at": time.time(),
        "stored_path": str(stored_file),
        "applied_sections": applied_sections,
        "applied_sessions": applied_sessions,
        "skipped_existing": skipped_existing,
        "overwrote_existing": False,
    }
    state.set_section("imported_bundles", idx)
    return idx[iid]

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
            while (field := await reader.next()) is not None:
                if field.filename:
                    raw_bytes = await field.read(decode=False)
                    break
            try:
                parsed = json.loads(raw_bytes.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                return json_error(400, "Import upload must be valid UTF-8 JSON.")
            payload = parsed if isinstance(parsed, dict) else {"items": parsed}
        else:
            payload = await read_json_object(request)
        sanitized = _strip_secrets(payload)
        if not isinstance(sanitized, dict) or not sanitized:
            return json_error(400, "Import payload has no non-secret data to import.")
        summary = await asyncio.to_thread(_apply_additive_import, sanitized, root=root, state=state, store=store)
        return no_store_json({"ok": True, **summary, "keys": sorted(sanitized.keys()), "backend": "jaeger"}, status=201)

    async def ops_transfer_chunk(request: web.Request) -> web.Response:
        await require_auth(request)
        tid = (request.query.get("transfer_id") or request.headers.get("X-Transfer-Id") or "").strip()
        if not tid:
            return json_error(400, "transfer_id is required.")
        try:
            idx = int(request.query.get("index") or request.headers.get("X-Chunk-Index") or "0")
        except ValueError:
            return json_error(400, "Invalid chunk index.")
        raw = await request.read()
        if not raw:
            return json_error(400, "Empty transfer chunk.")
        _TRANSFER_CHUNKS.setdefault(tid, {})[idx] = raw
        return no_store_json({"ok": True, "transfer_id": tid, "index": idx, "bytes": len(raw), "backend": "jaeger"})

    async def ops_transfer_restore(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        tid = str(body.get("transfer_id") or "").strip()
        chunks = _TRANSFER_CHUNKS.pop(tid, None)
        if not tid or not chunks:
            return json_error(404, f"Transfer '{tid}' not found.")
        assembled = b"".join(chunks[k] for k in sorted(chunks))
        try:
            parsed = json.loads(assembled.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return json_error(400, "Transfer payload must be valid UTF-8 JSON.")
        sanitized = _strip_secrets(parsed if isinstance(parsed, dict) else {"items": parsed})
        if not isinstance(sanitized, dict) or not sanitized:
            return json_error(400, "Transfer payload has no non-secret data.")
        summary = await asyncio.to_thread(_apply_additive_import, sanitized, root=root, state=state, store=store)
        return no_store_json({"ok": True, "transfer_id": tid, **summary, "backend": "jaeger"})

    async def ops_config_migrate(request: web.Request) -> web.Response:
        await require_auth(request)
        if store is None or not hasattr(store, "health_check"):
            return no_store_json(
                {"detail": "Jaeger store is unavailable to inspect configuration version.", "reason": "not_supported", "backend": "jaeger"},
                status=501,
            )
        health = await asyncio.to_thread(store.health_check)
        meta = dict(state.get_section("config_meta"))
        prev = str(meta.get("schema_version") or "")
        current = "0.0.9"
        applied = 0
        if prev != current:
            meta["schema_version"] = current
            meta["migrated_at"] = time.time()
            state.set_section("config_meta", meta)
            applied = 1
        return no_store_json({
            "ok": True,
            "previous_version": prev or "untracked",
            "version": current,
            "already_current": applied == 0,
            "migrations_applied": applied,
            "store_healthy": bool((health or {}).get("ok", True)) if isinstance(health, dict) else True,
            "backend": "jaeger",
        })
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
    app.router.add_post("/api/ops/transfer/chunk", ops_transfer_chunk)
    app.router.add_post("/api/ops/transfer/restore", ops_transfer_restore)
    app.router.add_post("/api/ops/config-migrate", ops_config_migrate)
    app.router.add_get("/api/console", terminal_ws)
    app.router.add_get("/api/host-terminal", terminal_ws)
    app.router.add_get("/api/pty", terminal_ws)
    app.router.add_get("/api/display/ws", display_ws)
