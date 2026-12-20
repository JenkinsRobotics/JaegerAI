"""Nexus footer & account compatibility routes (/v1/notifications, /v1/updates, /v1/account)."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from pathlib import Path
from typing import Any, Callable

from aiohttp import web

from .routes_helpers import has_owner_access

logger = logging.getLogger(__name__)
_TARGET_RE = re.compile(r"^[a-zA-Z0-9._-]{1,64}$")


def _read_gateway_version() -> str:
    try:
        from . import __version__  # type: ignore[attr-defined]
        if isinstance(__version__, str) and __version__.strip():
            return __version__.strip()
    except ImportError:
        logger.debug("jaeger_gateway.__version__ unavailable", exc_info=True)
    return "0.0.9"


def _read_identity(state_dir: Path | None) -> dict[str, Any]:
    if state_dir is not None:
        id_path = state_dir / "identity.json"
        if id_path.is_file():
            try:
                data = json.loads(id_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except (OSError, json.JSONDecodeError):
                logger.debug("Failed to read identity.json at %s", id_path, exc_info=True)
    return {}


def register_footer_compat_routes(
    app: web.Application,
    *,
    autonomy_subagents_handler: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    state_dir: Path | None = None,
) -> None:
    dismissed_ids: set[str] = set()

    async def notifications_get(request: web.Request) -> web.Response:
        items: list[dict[str, Any]] = []
        if autonomy_subagents_handler is not None:
            res = await asyncio.to_thread(
                autonomy_subagents_handler, "board_notifications_list", {"limit": "50"}
            )
            raw_list = res.get("notifications") if isinstance(res, dict) else None
            if isinstance(raw_list, list):
                for entry in raw_list:
                    if not isinstance(entry, dict):
                        continue
                    nid = str(entry.get("notification_id") or entry.get("id") or "").strip()
                    if not nid or nid in dismissed_ids:
                        continue
                    title = str(entry.get("title") or entry.get("event_type") or "Notification").strip()
                    body = str(entry.get("body") or "").strip()
                    unread = entry.get("read_at") in (None, "", 0)
                    items.append({"id": nid, "title": title, "body": body, "unread": unread})
        return web.json_response({"ok": True, "items": items})

    async def notifications_read_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        try:
            body = await request.json() if request.can_read_body else {}
        except (ValueError, json.JSONDecodeError):
            return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        ids = body.get("ids") if isinstance(body, dict) else None
        if not isinstance(ids, list):
            return web.json_response({"ok": False, "error": "'ids' must be a list."}, status=400)
        acked: list[str] = []
        if autonomy_subagents_handler is not None:
            for raw_id in ids:
                nid = str(raw_id or "").strip()
                if not nid:
                    continue
                await asyncio.to_thread(
                    autonomy_subagents_handler,
                    "board_notification_ack",
                    {"notification_id": nid},
                )
                acked.append(nid)
        return web.json_response({"ok": True, "ids": acked})

    async def notifications_dismiss_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        try:
            body = await request.json() if request.can_read_body else {}
        except (ValueError, json.JSONDecodeError):
            return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        nid = str(body.get("id") or "").strip() if isinstance(body, dict) else ""
        if not nid:
            return web.json_response({"ok": False, "error": "'id' is required."}, status=400)
        dismissed_ids.add(nid)
        if autonomy_subagents_handler is not None:
            await asyncio.to_thread(
                autonomy_subagents_handler,
                "board_notification_ack",
                {"notification_id": nid},
            )
        return web.json_response({"ok": True, "id": nid})

    async def updates_get(request: web.Request) -> web.Response:
        target = request.match_info.get("target", "").strip()
        if not _TARGET_RE.match(target):
            return web.json_response({"ok": False, "error": "Invalid update target."}, status=400)
        version = _read_gateway_version()
        return web.json_response({
            "ok": True,
            "target": target,
            "current": version,
            "latest": version,
            "available": False,
            "notes": f"Jaeger Gateway {version} is running locally and up to date.",
        })

    async def updates_apply_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        target = request.match_info.get("target", "").strip()
        if not _TARGET_RE.match(target):
            return web.json_response({"ok": False, "error": "Invalid update target."}, status=400)
        try:
            body = await request.json() if request.can_read_body else {}
        except (ValueError, json.JSONDecodeError):
            body = {}
        req_version = str(body.get("version") or _read_gateway_version()).strip() if isinstance(body, dict) else _read_gateway_version()
        return web.json_response({
            "ok": True,
            "accepted": True,
            "target": target,
            "version": req_version,
            "status": "up_to_date",
        })

    async def account_get(request: web.Request) -> web.Response:
        ident = _read_identity(state_dir)
        return web.json_response({
            "ok": True,
            "authenticated": True,
            "mode": "local_owner",
            "owner_name": str(ident.get("owner_name") or "Owner"),
            "ai_name": str(ident.get("ai_name") or "Jaeger"),
        })

    async def account_sign_in_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        try:
            body = await request.json() if request.can_read_body else {}
        except (ValueError, json.JSONDecodeError):
            body = {}
        return_to = str(body.get("return_to") or "/").strip() if isinstance(body, dict) else "/"
        if not return_to.startswith("/"):
            return_to = "/"
        return web.json_response({
            "ok": True,
            "path": "/v1/account/session",
            "return_to": return_to,
        })

    app.router.add_get("/v1/notifications", notifications_get)
    app.router.add_post("/v1/notifications/read", notifications_read_post)
    app.router.add_post("/v1/notifications/dismiss", notifications_dismiss_post)
    app.router.add_get("/v1/updates/{target}", updates_get)
    app.router.add_post("/v1/updates/{target}/apply", updates_apply_post)
    app.router.add_get("/v1/account", account_get)
    app.router.add_get("/v1/account/session", account_get)
    app.router.add_post("/v1/account/sign-in", account_sign_in_post)
