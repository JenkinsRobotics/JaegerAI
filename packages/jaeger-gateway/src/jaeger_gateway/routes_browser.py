"""Owner-local aiohttp routes for Jaeger's local-Chromium supervised browser (G10 / H28)."""

from __future__ import annotations

import asyncio
import time
from typing import Any, Callable

from aiohttp import web

from .routes_helpers import owner_local_only, strict_json_object
from .supervised_browser import (
    ACTIONS,
    OWNER_ACTIONS,
    BrowserSessionStopped,
    CrossOriginBlocked,
    EStopActive,
    GrantDenied,
    NoActiveGrant,
    SupervisedBrowserError,
)
import logging

logger = logging.getLogger(__name__)


def _error_response(exc: Exception, fallback: str) -> web.Response:
    if isinstance(exc, EStopActive):
        return web.json_response({"ok": False, "error": str(exc), "code": "estop_active"}, status=423)
    if isinstance(exc, BrowserSessionStopped):
        return web.json_response({"ok": False, "error": str(exc), "code": "session_stopped"}, status=409)
    if isinstance(exc, NoActiveGrant):
        return web.json_response({"ok": False, "error": str(exc), "code": "no_active_grant"}, status=409)
    if isinstance(exc, CrossOriginBlocked):
        return web.json_response({"ok": False, "error": str(exc), "code": "cross_origin_blocked"}, status=403)
    if isinstance(exc, GrantDenied):
        return web.json_response({"ok": False, "error": str(exc), "code": "grant_denied"}, status=403)
    if isinstance(exc, SupervisedBrowserError):
        return web.json_response({"ok": False, "error": str(exc), "code": "browser_error"}, status=400)
    return web.json_response({"ok": False, "error": fallback, "code": "browser_error"}, status=400)


def _emit(global_bus: Any, kind: str, payload: dict[str, Any]) -> None:
    if global_bus is None:
        return
    try:
        global_bus.publish(kind, payload)
    except Exception:  # noqa: BLE001
        logger.debug("Suppressed exception", exc_info=True)


def register_browser_routes(
    app: web.Application,
    *,
    store: Any,
    global_bus: Any = None,
    browser_status: Callable[[str | None], dict[str, Any]] | None = None,
    browser_grant: Callable[..., dict[str, Any]] | None = None,
    browser_action: Callable[..., dict[str, Any]] | None = None,
    browser_revoke: Callable[[str, str], dict[str, Any]] | None = None,
    browser_stop: Callable[[str], dict[str, Any]] | None = None,
) -> None:
    """Register /v1/browser/status and /v1/sessions/{session_id}/browser/* routes."""

    async def get_browser_status(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Browser status is owner-local only."}, status=403)
        if browser_status is None:
            return web.json_response({
                "ok": True,
                "local_only": True,
                "worker": {"mode": "unconfigured", "running": False, "port": None},
            })
        try:
            result = await asyncio.to_thread(browser_status, None)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return _error_response(exc, "browser status failed")
        return web.json_response({"ok": True, "local_only": True, **result})

    async def get_session_browser_status(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Browser status is owner-local only."}, status=403)
        sid = request.match_info["session_id"]
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        if browser_status is None:
            return web.json_response({"ok": False, "error": "browser status unavailable"}, status=503)
        try:
            result = await asyncio.to_thread(browser_status, sid)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return _error_response(exc, "browser status failed")
        return web.json_response({"ok": True, "local_only": True, **result})

    async def grant_supervised_browser(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Browser grants are owner-local only."}, status=403)
        sid = request.match_info["session_id"]
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        if browser_grant is None:
            return web.json_response({"ok": False, "error": "browser consent unavailable"}, status=503)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        url = body.get("url")
        if not isinstance(url, str) or not url.strip():
            return web.json_response({"ok": False, "error": "url is required and must be a string"}, status=400)
        interactive = body.get("interactive", False)
        if type(interactive) is not bool:
            return web.json_response({"ok": False, "error": "interactive must be boolean"}, status=400)
        try:
            result = await (
                asyncio.to_thread(browser_grant, sid, url.strip(), True)
                if interactive
                else asyncio.to_thread(browser_grant, sid, url.strip())
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return _error_response(exc, "browser grant failed")
        _emit(global_bus, "browser.grant", {
            "session_id": sid,
            "origin": result.get("origin"),
            "page_id": result.get("page_id"),
            "interactive": bool(result.get("interactive", False)),
            "ts": time.time(),
        })
        return web.json_response({"ok": True, "grant": result})

    async def execute_browser_action(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Browser actions are owner-local only."}, status=403)
        sid = request.match_info["session_id"]
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        if browser_action is None:
            return web.json_response({"ok": False, "error": "browser actions unavailable"}, status=503)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        action = body.get("action")
        if not isinstance(action, str) or action.strip().lower() not in ACTIONS | OWNER_ACTIONS:
            return web.json_response(
                {"ok": False, "error": f"action must be one of {sorted(ACTIONS)}"},
                status=400,
            )
        act = action.strip().lower()
        direction = str(body.get("direction") or "down").strip().lower()
        selector = str(body.get("selector") or "")
        raw_el = body.get("element")
        element: int | None = None
        if raw_el is not None:
            if isinstance(raw_el, bool) or not isinstance(raw_el, int):
                return web.json_response({"ok": False, "error": "element must be an integer"}, status=400)
            element = raw_el
        text = str(body.get("text") or "")
        try:
            result = await asyncio.to_thread(
                browser_action,
                sid,
                act,
                direction,
                selector=selector,
                element=element,
                text=text,
                **({"page_id": str(body["page_id"])} if "page_id" in body else {}),
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return _error_response(exc, "browser action failed")
        return web.json_response({"ok": True, "result": result})

    async def revoke_browser_grant(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Browser revoke is owner-local only."}, status=403)
        sid = request.match_info["session_id"]
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        if browser_revoke is None:
            return web.json_response({"ok": False, "error": "browser revoke unavailable"}, status=503)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        page_id = body.get("page_id")
        if not isinstance(page_id, str) or not page_id.strip():
            return web.json_response({"ok": False, "error": "page_id is required and must be a string"}, status=400)
        try:
            result = await asyncio.to_thread(browser_revoke, sid, page_id.strip())
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return _error_response(exc, "browser revoke failed")
        _emit(global_bus, "browser.revoke", {
            "session_id": sid,
            "page_id": result.get("page_id"),
            "origin": result.get("origin"),
            "ts": time.time(),
        })
        return web.json_response({"ok": True, "revoked": result})

    async def stop_supervised_browser(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Browser stop is owner-local only."}, status=403)
        sid = request.match_info["session_id"]
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        if browser_stop is None:
            return web.json_response({"ok": False, "error": "browser consent unavailable"}, status=503)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            result = await asyncio.to_thread(browser_stop, sid)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return _error_response(exc, "browser stop failed")
        _emit(global_bus, "browser.stop", {
            "session_id": sid,
            "closed_pages": result.get("closed_pages", []),
            "ts": time.time(),
        })
        return web.json_response({"ok": True, "stopped": result})

    app.router.add_get("/v1/browser/status", get_browser_status)
    app.router.add_get("/v1/sessions/{session_id}/browser/status", get_session_browser_status)
    app.router.add_post("/v1/sessions/{session_id}/browser/grant", grant_supervised_browser)
    app.router.add_post("/v1/sessions/{session_id}/browser/action", execute_browser_action)
    app.router.add_post("/v1/sessions/{session_id}/browser/revoke", revoke_browser_grant)
    app.router.add_post("/v1/sessions/{session_id}/browser/stop", stop_supervised_browser)


__all__ = ["register_browser_routes"]
