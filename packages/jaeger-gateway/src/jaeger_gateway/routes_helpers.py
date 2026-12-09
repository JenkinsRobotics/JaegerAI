"""Shared stateless request, authorization, and event helpers for Gateway route modules."""

from __future__ import annotations

import json
from typing import Any, Mapping

from aiohttp import web

ACTOR_KEY: Any = web.RequestKey("actor", str) if hasattr(web, "RequestKey") else "actor"
SCOPES_KEY: Any = web.RequestKey("scopes", frozenset) if hasattr(web, "RequestKey") else "scopes"


def owner_local_only(request: web.Request) -> bool:
    return request.get(ACTOR_KEY) == "owner:loopback" and request.remote in ("127.0.0.1", "::1")


def is_owner_actor(request: web.Request) -> bool:
    return str(request.get(ACTOR_KEY) or "").startswith("owner:")


async def strict_json_object(request: web.Request) -> dict[str, Any] | web.Response:
    if request.content_type != "application/json":
        return web.json_response({"ok": False, "error": "application/json body required"}, status=400)
    try:
        body = await request.json()
    except json.JSONDecodeError:
        return web.json_response({"ok": False, "error": "invalid JSON body"}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"ok": False, "error": "JSON object required"}, status=400)
    return body


async def optional_json_body(request: web.Request) -> dict[str, Any]:
    if not request.can_read_body:
        return {}
    try:
        raw = await request.read()
        if not raw or not raw.strip():
            return {}
        parsed = json.loads(raw.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def is_external_channel_session(store: Any, sid: str) -> bool:
    session = store.get_session(sid)
    if session is None:
        return False
    metadata = session.get("metadata")
    return isinstance(metadata, dict) and metadata.get("source") == "external_channel"


def external_session_guard(store: Any, request: web.Request, sid: str) -> web.Response | None:
    if owner_local_only(request):
        return None
    if is_external_channel_session(store, sid):
        return web.json_response({"ok": False, "error": "session not found"}, status=404)
    return None


def emit_global(global_bus: Any, event: str, payload: Mapping[str, Any] | None = None) -> None:
    if global_bus is not None:
        try:
            global_bus.publish(event, dict(payload or {}))
        except Exception:  # noqa: BLE001
            pass


def governor_estop_active(governor: Any) -> bool:
    if governor is None:
        return False
    if hasattr(governor, "estop_active"):
        return bool(governor.estop_active)
    if hasattr(governor, "_estop_active"):
        return bool(governor._estop_active)
    if hasattr(governor, "snapshot"):
        try:
            return bool(governor.snapshot().get("estop_active"))
        except Exception:  # noqa: BLE001
            return False
    return False


__all__ = [
    "ACTOR_KEY",
    "SCOPES_KEY",
    "emit_global",
    "external_session_guard",
    "governor_estop_active",
    "is_external_channel_session",
    "is_owner_actor",
    "optional_json_body",
    "owner_local_only",
    "strict_json_object",
]
