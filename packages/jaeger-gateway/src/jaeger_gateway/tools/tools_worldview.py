"""Scoped Gateway agent tools for the modular Worldview geospatial extension.

Provides read-only inspection (`worldview_get_selected_event`, `worldview_list_events`)
and Gateway-validated UI focus/layer commands (`worldview_focus_event`,
`worldview_set_layer_visibility`). Never performs external network requests or host
computer control; respects session ownership and E-Stop.
"""

from __future__ import annotations

from typing import Any, Mapping

from jaeger_tools.registry import _tool_session

from ..coordinator import ACTIVE_RUN_CONTEXT
from ..store import MAIN_CHAT_SESSION_ID
from . import ToolRegFn


def _resolve_session(args: Mapping[str, Any]) -> str:
    explicit = str(args.get("session_id") or "").strip()
    if explicit:
        return explicit
    bound = str(_tool_session.get("") or "").strip()
    if bound:
        return bound
    ctx = ACTIVE_RUN_CONTEXT.get() or {}
    ctx_sid = str(ctx.get("session_id") or "").strip()
    return ctx_sid or MAIN_CHAT_SESSION_ID


def register_worldview_tools(runtime: Any, reg: ToolRegFn) -> None:
    """Register the 4 scoped Worldview tools when the optional extension is present."""
    if getattr(runtime, "worldview", None) is None:
        return

    def _svc() -> Any:
        svc = getattr(runtime, "worldview", None)
        if svc is None or not getattr(svc, "enabled", False):
            raise RuntimeError("Worldview extension is currently disabled or unavailable.")
        return svc

    def _get_selected(args: Mapping[str, Any]) -> dict[str, Any]:
        sid = _resolve_session(args)
        svc = _svc()
        state = svc.get_state(sid)
        return {
            "session_id": sid,
            "is_live": state["is_live"],
            "is_fixture": state["is_fixture"],
            "client_available": state["client_available"],
            "selected_event_id": state["selected_event_id"],
            "selected_event": state["selected_event"],
            "visible_layers": state["visible_layers"],
            "attribution": state["attribution"],
        }

    def _list_events(args: Mapping[str, Any]) -> dict[str, Any]:
        sid = _resolve_session(args)
        svc = _svc()
        layer_id = str(args.get("layer_id") or "").strip() or None
        visible_only = bool(args.get("visible_only", False))
        events = svc.list_events(sid, layer_id=layer_id, visible_only=visible_only)
        state = svc.get_state(sid)
        return {
            "session_id": sid,
            "is_live": state["is_live"],
            "is_fixture": state["is_fixture"],
            "count": len(events),
            "selected_event_id": state["selected_event_id"],
            "visible_layers": state["visible_layers"],
            "events": events,
            "attribution": state["attribution"],
        }

    def _focus_event(args: Mapping[str, Any]) -> dict[str, Any]:
        sid = _resolve_session(args)
        svc = _svc()
        event_id = str(args.get("event_id") or "").strip()
        receipt, event_payload = svc.dispatch_command(
            sid,
            kind="worldview.focusEvent",
            payload={"event_id": event_id},
        )
        runtime.hub.publish(sid, "worldview.command", event_payload)
        return {
            "ok": True,
            "receipt": receipt.to_dict(),
            "event": event_payload.get("event"),
        }

    def _set_layer_visibility(args: Mapping[str, Any]) -> dict[str, Any]:
        sid = _resolve_session(args)
        svc = _svc()
        layer_id = str(args.get("layer_id") or "").strip()
        visible = args.get("visible")
        if not isinstance(visible, bool):
            raise ValueError("`visible` must be a boolean (true or false).")
        receipt, event_payload = svc.dispatch_command(
            sid,
            kind="worldview.setLayerVisibility",
            payload={"layer_id": layer_id, "visible": visible},
        )
        runtime.hub.publish(sid, "worldview.command", event_payload)
        return {
            "ok": True,
            "receipt": receipt.to_dict(),
        }

    reg(
        "worldview_get_selected_event",
        "Inspect the currently selected sourced geographic event on the Worldview globe for the active session, including provenance, timestamps, freshness, verification status, and fixture/live disclosure.",
        {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Optional session ID (defaults to current chat session)."},
            },
        },
        _get_selected,
        read_only=True,
        source="jaeger-worldview",
    )
    reg(
        "worldview_list_events",
        "List available sourced geographic events in the Worldview extension (with coordinates, precision, source provenance, freshness, and fixture disclosure).",
        {
            "type": "object",
            "properties": {
                "layer_id": {"type": "string", "description": "Optional layer filter (e.g. 'seismic')."},
                "visible_only": {"type": "boolean", "description": "If true, only include events from currently visible layers."},
                "session_id": {"type": "string", "description": "Optional session ID (defaults to current chat session)."},
            },
        },
        _list_events,
        read_only=True,
        source="jaeger-worldview",
    )
    reg(
        "worldview_focus_event",
        "Request that the Worldview globe camera focus a validated geographic event by event_id for the current session. Returns honest accepted/delivered/applied receipt and client availability.",
        {
            "type": "object",
            "properties": {
                "event_id": {"type": "string", "description": "Exact Worldview event_id to focus (e.g. 'wv-eq-tokyo-01')."},
                "session_id": {"type": "string", "description": "Optional session ID (defaults to current chat session)."},
            },
            "required": ["event_id"],
        },
        _focus_event,
        read_only=False,
        source="jaeger-worldview",
    )
    reg(
        "worldview_set_layer_visibility",
        "Toggle visibility of a validated Worldview geographic layer (e.g. 'seismic') for the current session.",
        {
            "type": "object",
            "properties": {
                "layer_id": {"type": "string", "description": "Worldview layer_id (e.g. 'seismic')."},
                "visible": {"type": "boolean", "description": "True to show the layer, false to hide it."},
                "session_id": {"type": "string", "description": "Optional session ID (defaults to current chat session)."},
            },
            "required": ["layer_id", "visible"],
        },
        _set_layer_visibility,
        read_only=False,
        source="jaeger-worldview",
    )
