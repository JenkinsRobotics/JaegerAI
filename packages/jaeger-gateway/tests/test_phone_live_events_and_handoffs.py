"""Tests for live subagent/streaming event mapping, handoffs, connection.respond, process.kill, and real /api/logs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from jaeger_gateway.phone_api_state import PhoneBridgeState
from jaeger_gateway.phone_protocol import event_params, post_rpc_push_event
from jaeger_gateway.phone_ws_rpc_dispatch import dispatch_extended_phone_ws_rpc
from jaeger_gateway.store import GatewayStore


class _FakeAuthority:
    instance_id = "jaeger-test"

    def __init__(self) -> None:
        self.dispatched: list[tuple[str, dict[str, Any]]] = []

    def dispatch(self, method: str, params: dict[str, Any], _emit: Any, caller: Any = None) -> dict[str, Any]:
        self.dispatched.append((method, dict(params)))
        return {"ok": True}


def test_event_params_maps_jaeger_subagent_and_streaming_events() -> None:
    cases = [
        ("subagent.started", "subagent.start"),
        ("subagent.step", "subagent.progress"),
        ("subagent.tool_call", "subagent.tool"),
        ("subagent.thought", "subagent.thinking"),
        ("subagent.completed", "subagent.complete"),
        ("todo.changed", "todo.updated"),
        ("turn.started", "message.start"),
        ("thinking.delta", "reasoning.delta"),
        ("usage.updated", "session.usage"),
    ]
    for src, expected in cases:
        out = event_params({"event": src, "payload": {"id": "1"}, "authority_epoch": 1}, hermes_wire=True)
        assert out["type"] == expected


def test_handoff_connection_process_and_image_rpcs(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.db")
    state = PhoneBridgeState(tmp_path)
    auth = _FakeAuthority()

    req = dispatch_extended_phone_ws_rpc(
        "handoff.request",
        {"session_id": "sess_root", "target_agent": "coder", "summary": "Fix build"},
        store=store,
        authority=auth,
        caller="owner",
        state=state,
        workspace_root=tmp_path,
    )
    assert req is not None and req["ok"] is True
    hid = req["handoff_id"]
    assert post_rpc_push_event("handoff.request", req, {})[0] == "subagent.progress"

    st = dispatch_extended_phone_ws_rpc(
        "handoff.state",
        {"handoff_id": hid},
        store=store,
        authority=auth,
        caller="owner",
        state=state,
        workspace_root=tmp_path,
    )
    assert st is not None and st["state"] == "requested"

    fail = dispatch_extended_phone_ws_rpc(
        "handoff.fail",
        {"handoff_id": hid, "reason": "timeout"},
        store=store,
        authority=auth,
        caller="owner",
        state=state,
        workspace_root=tmp_path,
    )
    assert fail is not None and fail["handoff"]["status"] == "failed"

    conn = dispatch_extended_phone_ws_rpc(
        "connection.respond",
        {"connection_id": "conn_1", "decision": "approve"},
        store=store,
        authority=auth,
        caller="owner",
        state=state,
        workspace_root=tmp_path,
    )
    assert conn is not None and conn["decision"] == "approved"
    assert post_rpc_push_event("connection.respond", conn, {})[0] == "connection.update"

    kill = dispatch_extended_phone_ws_rpc(
        "process.kill",
        {"session_id": "sess_root"},
        store=store,
        authority=auth,
        caller="owner",
        state=state,
        workspace_root=tmp_path,
    )
    assert kill is not None and kill["stopped"] is True
    assert auth.dispatched[-1][0] == "prompt.stop"

    img = dispatch_extended_phone_ws_rpc(
        "image.generate",
        {"prompt": "sunset"},
        store=store,
        authority=auth,
        caller="owner",
        state=state,
        workspace_root=tmp_path,
    )
    assert img is not None and img["ok"] is False and img["supported"] is False
