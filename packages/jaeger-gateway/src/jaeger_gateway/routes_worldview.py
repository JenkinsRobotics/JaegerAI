"""Owner-guarded HTTP routes for the modular Worldview geospatial extension.

All routes enforce owner authorization and emit `Cache-Control: no-store`.
Events (`worldview.eventSelected`, `worldview.command`) are published through the
existing `SessionEventHub` onto `/v1/rpc/ws` without touching Hermes compatibility contracts.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Mapping

from aiohttp import web

from .routes_helpers import is_owner_actor
from .store import GatewayStore
from .stream import SessionEventHub

logger = logging.getLogger(__name__)

_NO_STORE = {"Cache-Control": "no-store"}
_WORLDVIEW_EXC = (ValueError, KeyError, RuntimeError, PermissionError)


async def _read_json(request: web.Request) -> Any:
    try:
        return await request.json()
    except (ValueError, TypeError):
        logger.debug("Malformed JSON body on Worldview route", exc_info=True)
        return None


def _json_no_store(payload: Mapping[str, Any], *, status: int = 200) -> web.Response:
    return web.json_response(dict(payload), status=status, headers=_NO_STORE)


def _resolve_session_id(store: GatewayStore, raw_sid: Any) -> str | None:
    sid = str(raw_sid or "").strip()
    if not sid:
        return None
    if store.get_session(sid) is None:
        return None
    return sid


def _map_worldview_error(exc: Exception) -> web.Response:
    name = type(exc).__name__
    if name == "WorldviewDisabledError":
        return _json_no_store({"ok": False, "error": str(exc), "code": "worldview_disabled"}, status=503)
    if name == "WorldviewSafetyBlockedError":
        return _json_no_store({"ok": False, "error": str(exc), "code": "estop_blocked"}, status=423)
    if name == "WorldviewNotFoundError":
        return _json_no_store({"ok": False, "error": str(exc), "code": "not_found"}, status=404)
    if name == "WorldviewValidationError":
        return _json_no_store({"ok": False, "error": str(exc), "code": "invalid_request"}, status=400)
    logger.warning("Unexpected Worldview error: %s", exc, exc_info=True)
    return _json_no_store({"ok": False, "error": "Worldview extension error."}, status=500)


def register_worldview_routes(
    app: web.Application,
    *,
    store: GatewayStore,
    hub: SessionEventHub,
    worldview_provider: Callable[[], Any] | None = None,
) -> None:
    """Mount `/v1/worldview/*` routes cleanly; degrades gracefully to 503 if extension is unavailable."""

    def _service() -> Any:
        return worldview_provider() if callable(worldview_provider) else None

    def _require_owner(request: web.Request) -> web.Response | None:
        if not is_owner_actor(request):
            return _json_no_store({"ok": False, "error": "Owner authorization required."}, status=403)
        return None

    async def worldview_state(request: web.Request) -> web.Response:
        if denied := _require_owner(request):
            return denied
        svc = _service()
        if svc is None:
            return _json_no_store({"ok": False, "error": "Worldview extension is not installed."}, status=503)
        sid = _resolve_session_id(store, request.query.get("session_id"))
        if not sid:
            return _json_no_store({"ok": False, "error": "Valid `session_id` query parameter is required."}, status=404)
        try:
            state = svc.get_state(sid)
        except _WORLDVIEW_EXC as exc:
            return _map_worldview_error(exc)
        return _json_no_store({"ok": True, **state})

    async def worldview_select(request: web.Request) -> web.Response:
        if denied := _require_owner(request):
            return denied
        svc = _service()
        if svc is None:
            return _json_no_store({"ok": False, "error": "Worldview extension is not installed."}, status=503)
        body = await _read_json(request)
        if not isinstance(body, Mapping):
            return _json_no_store({"ok": False, "error": "JSON object body required."}, status=400)
        sid = _resolve_session_id(store, body.get("session_id"))
        if not sid:
            return _json_no_store({"ok": False, "error": "Unknown or missing `session_id`."}, status=404)
        event_id = body.get("event_id")
        if event_id is not None and not isinstance(event_id, str):
            return _json_no_store({"ok": False, "error": "`event_id` must be a string or null."}, status=400)
        try:
            selected_ev, state = svc.select_event(sid, event_id)
        except _WORLDVIEW_EXC as exc:
            return _map_worldview_error(exc)
        hub.publish(
            sid,
            "worldview.eventSelected",
            {
                "session_id": sid,
                "event_id": state.get("selected_event_id"),
                "event": selected_ev,
                "camera": state.get("camera"),
            },
        )
        return _json_no_store({"ok": True, "selected_event": selected_ev, "state": state})

    async def worldview_command(request: web.Request) -> web.Response:
        if denied := _require_owner(request):
            return denied
        svc = _service()
        if svc is None:
            return _json_no_store({"ok": False, "error": "Worldview extension is not installed."}, status=503)
        body = await _read_json(request)
        if not isinstance(body, Mapping):
            return _json_no_store({"ok": False, "error": "JSON object body required."}, status=400)
        sid = _resolve_session_id(store, body.get("session_id"))
        if not sid:
            return _json_no_store({"ok": False, "error": "Unknown or missing `session_id`."}, status=404)
        cmd_kind = str(body.get("command") or body.get("kind") or "").strip()
        payload = body.get("payload") if isinstance(body.get("payload"), Mapping) else {
            k: v for k, v in body.items() if k not in ("session_id", "command", "kind")
        }
        try:
            receipt, event_payload = svc.dispatch_command(sid, kind=cmd_kind, payload=payload)
        except _WORLDVIEW_EXC as exc:
            return _map_worldview_error(exc)
        hub.publish(sid, "worldview.command", event_payload)
        return _json_no_store({"ok": True, "receipt": receipt.to_dict(), "event": event_payload})

    async def worldview_ack(request: web.Request) -> web.Response:
        if denied := _require_owner(request):
            return denied
        svc = _service()
        if svc is None:
            return _json_no_store({"ok": False, "error": "Worldview extension is not installed."}, status=503)
        body = await _read_json(request)
        if not isinstance(body, Mapping):
            return _json_no_store({"ok": False, "error": "JSON object body required."}, status=400)
        sid = _resolve_session_id(store, body.get("session_id"))
        if not sid:
            return _json_no_store({"ok": False, "error": "Unknown or missing `session_id`."}, status=404)
        command_id = str(body.get("command_id") or "").strip()
        applied = bool(body.get("applied", True))
        camera = body.get("camera") if isinstance(body.get("camera"), Mapping) else None
        detail = str(body.get("detail") or "")
        try:
            receipt = svc.ack_command(sid, command_id, applied=applied, camera=camera, detail=detail)
        except _WORLDVIEW_EXC as exc:
            return _map_worldview_error(exc)
        return _json_no_store({"ok": True, "receipt": receipt.to_dict()})

    async def worldview_presence(request: web.Request) -> web.Response:
        if denied := _require_owner(request):
            return denied
        svc = _service()
        if svc is None:
            return _json_no_store({"ok": False, "error": "Worldview extension is not installed."}, status=503)
        body = await _read_json(request)
        if not isinstance(body, Mapping):
            return _json_no_store({"ok": False, "error": "JSON object body required."}, status=400)
        sid = _resolve_session_id(store, body.get("session_id"))
        if not sid:
            return _json_no_store({"ok": False, "error": "Unknown or missing `session_id`."}, status=404)
        client_id = str(body.get("client_id") or "").strip()
        action = str(body.get("action") or "attach").strip().lower()
        try:
            info = svc.detach_client(sid, client_id) if action == "detach" else svc.attach_client(sid, client_id)
        except _WORLDVIEW_EXC as exc:
            return _map_worldview_error(exc)
        return _json_no_store({"ok": True, **info})

    app.router.add_get("/v1/worldview/state", worldview_state)
    app.router.add_post("/v1/worldview/select", worldview_select)
    app.router.add_post("/v1/worldview/command", worldview_command)
    app.router.add_post("/v1/worldview/ack", worldview_ack)
    app.router.add_post("/v1/worldview/presence", worldview_presence)
