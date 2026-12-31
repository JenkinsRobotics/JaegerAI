"""Shared stateless request, authorization, and event helpers for Gateway route modules."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Mapping

from aiohttp import web

from .session_visibility import SessionVisibility
import logging

logger = logging.getLogger(__name__)

ACTOR_KEY: Any = web.RequestKey("actor", str) if hasattr(web, "RequestKey") else "actor"
SCOPES_KEY: Any = web.RequestKey("scopes", frozenset) if hasattr(web, "RequestKey") else "scopes"
STATE_DIR_KEY: Any = web.AppKey("state_dir", object) if hasattr(web, "AppKey") else "state_dir"
BOT_ROSTER_KEY: Any = web.AppKey("jaeger_bot_roster", object) if hasattr(web, "AppKey") else "jaeger_bot_roster"


def owner_local_only(request: web.Request) -> bool:
    return request.get(ACTOR_KEY) == "owner:loopback" and request.remote in ("127.0.0.1", "::1")


def is_authenticated_owner_session(request: web.Request) -> bool:
    """Allow local loopback owner, web_login owner session, or full-scope owner token (Mac/iPhone)."""
    if owner_local_only(request):
        return True
    from .web_login import WEB_USER
    if WEB_USER in request:
        return True
    return has_owner_access(request)


def is_owner_actor(request: web.Request) -> bool:
    return str(request.get(ACTOR_KEY) or "").startswith("owner:")


@dataclass(frozen=True)
class ApprovalAudience:
    """Apply identical owner and scope checks to decisions, snapshots and events."""

    owner: bool
    local: bool
    scopes: frozenset[str]

    @classmethod
    def from_request(cls, request: web.Request) -> ApprovalAudience:
        return cls(is_owner_actor(request), owner_local_only(request), request.get(SCOPES_KEY, frozenset()))

    @property
    def allowed(self) -> bool:
        # The LAN policy deliberately grants read/chat/observe only.
        return self.owner and "*" in self.scopes

    @property
    def sessions(self) -> SessionVisibility:
        return SessionVisibility(internal=self.allowed, scheduled=self.allowed and self.local)

    def accepts(self, row: Mapping[str, Any]) -> bool:
        tool = row.get("tool_name")
        return self.allowed and (self.local or bool(tool and tool != "schedule-proposal"))

    def visible(self, record: Mapping[str, Any]) -> bool:
        event = str(record.get("event") or "")
        payload = record.get("payload")
        sessions = self.sessions
        for row in (record, payload):
            if isinstance(row, Mapping) and not sessions.permits(str(row.get("session_id") or "")):
                return False
        if event.startswith(("subagent.", "agent_session.")):
            return sessions.internal
        if event.startswith("scheduled."):
            return sessions.scheduled
        if event.startswith("clarification."):
            return self.allowed and self.local
        if event.startswith("approval."):
            return isinstance(payload, Mapping) and self.accepts(payload)
        return True


def has_owner_access(request: web.Request) -> bool:
    """Check full owner permission, excluding guests and restricted LAN callers."""
    return ApprovalAudience.from_request(request).allowed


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


def valid_execution_choice(body: Mapping[str, Any]) -> bool:
    """Require an explicit mode/elevated choice and/or an auto_review policy object."""
    if "auto_review" in body and not isinstance(body["auto_review"], Mapping):
        return False
    has_elevated = "elevated" in body
    has_mode = "autonomy_mode" in body
    if has_elevated:
        return (not has_mode) and type(body["elevated"]) is bool
    if has_mode:
        return isinstance(body.get("autonomy_mode"), str) and bool(body["autonomy_mode"].strip())
    return "auto_review" in body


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
        logger.debug("Suppressed exception", exc_info=True)
        return {}


def is_external_channel_session(store: Any, sid: str) -> bool:
    session = store.get_session(sid)
    if session is None:
        return False
    metadata = session.get("metadata")
    return isinstance(metadata, dict) and metadata.get("source") == "external_channel"


def external_session_guard(store: Any, request: web.Request, sid: str) -> web.Response | None:
    if not ApprovalAudience.from_request(request).sessions.permits(sid):
        return web.json_response({"ok": False, "error": "session not found"}, status=404)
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
            logger.debug("Suppressed exception", exc_info=True)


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
            logger.debug("Suppressed exception", exc_info=True)
            return False
    return False


__all__ = [
    "ACTOR_KEY",
    "ApprovalAudience",
    "SCOPES_KEY",
    "emit_global",
    "external_session_guard",
    "governor_estop_active",
    "has_owner_access",
    "is_authenticated_owner_session",
    "is_external_channel_session",
    "is_owner_actor",
    "optional_json_body",
    "owner_local_only",
    "strict_json_object",
]
