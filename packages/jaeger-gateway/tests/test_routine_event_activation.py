"""Focused tests for H15: inbound webhook HMAC/Bearer auth, token rotation, and event activation."""

from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.routes_grokbot import register_grokbot_routes
from jaeger_gateway.runtime_modules.grokbot_team_service import (
    activate_event_routines,
    rotate_routine_webhook_token,
    trigger_routine_webhook,
)
from jaeger_orchestration.routines import RoutineError, RoutineStore


class _FakeBus:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def publish(self, event: str, payload: dict[str, Any]) -> None:
        self.events.append((event, dict(payload)))


class _FakeGovernor:
    def __init__(self, *, estop_active: bool = False) -> None:
        self._estop = estop_active

    def snapshot(self) -> dict[str, Any]:
        return {"estop_active": self._estop}


class _FakeSubagents:
    def __init__(self) -> None:
        self.spawned: list[str] = []

    def spawn(self, prompt: str, **kwargs: Any) -> str:
        self.spawned.append(prompt)
        aid = f"ag_test_{len(self.spawned)}"
        on_complete = kwargs.get("on_complete")
        if callable(on_complete):
            on_complete({"ok": True, "agent_id": aid, "content": "(pass)"})
        return aid


class _FakeStore:
    def __init__(self) -> None:
        self.sessions: dict[str, dict[str, Any]] = {}

    def get_session(self, sid: str) -> dict[str, Any] | None:
        return self.sessions.get(sid)

    def create_session(self, *, session_id: str, title: str = "", **kwargs: Any) -> dict[str, Any]:
        row = {"session_id": session_id, "title": title, **kwargs}
        self.sessions[session_id] = row
        return row

    def append_message(self, sid: str, role: str, content: str, metadata: dict[str, Any] | None = None) -> int:
        return 1


def _make_runtime(tmp_path: Path, *, estop_active: bool = False) -> Any:
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    return SimpleNamespace(
        workspace=ws,
        routines=RoutineStore(tmp_path / "state"),
        global_bus=_FakeBus(),
        governor=_FakeGovernor(estop_active=estop_active),
        subagents=_FakeSubagents(),
        store=_FakeStore(),
        bot_roster=SimpleNamespace(get=lambda bid: SimpleNamespace(bot_id=bid, name=bid)),
        _subagent_meta={},
    )


def _make_app(rt: Any) -> web.Application:
    app = web.Application()
    register_grokbot_routes(
        app,
        grokbot_team={
            "routines": rt.routines,
            "trigger_routine_webhook": lambda rid, tok, pl=None, **kw: trigger_routine_webhook(rt, rid, tok, pl, **kw),
            "rotate_routine_webhook_token": lambda rid: rotate_routine_webhook_token(rt, rid),
            "activate_event_routines": lambda src, **kw: activate_event_routines(rt, src, **kw),
        },
        global_bus=rt.global_bus,
        governor=rt.governor,
    )
    return app


def test_webhook_hmac_signature_and_rotation_service(tmp_path: Path) -> None:
    rt = _make_runtime(tmp_path)
    r = rt.routines.save_routine(
        bot_id="ops",
        name="GitHub PR Hook",
        instruction="Summarize PR.",
        trigger_type="webhook",
        deliver_to="silent",
        enabled=True,
    )
    old_token = r.webhook_token
    assert old_token

    raw = json.dumps({"action": "opened", "pr": 42}).encode("utf-8")
    good_sig = "sha256=" + hmac.new(old_token.encode("utf-8"), raw, hashlib.sha256).hexdigest()

    # Valid HMAC signature succeeds without X-Routine-Token
    res = trigger_routine_webhook(rt, r.routine_id, "", {"action": "opened", "pr": 42}, raw_body=raw, signature=good_sig)
    assert res["ok"] is True
    assert len(rt.subagents.spawned) == 1

    # Tampered signature fails with 401
    with pytest.raises(RoutineError) as exc_info:
        trigger_routine_webhook(rt, r.routine_id, "", {"action": "opened"}, raw_body=raw, signature="sha256=deadbeef")
    assert exc_info.value.status == 401

    # Rotate token invalidates old token and accepts new token
    rotated = rotate_routine_webhook_token(rt, r.routine_id)
    assert rotated["ok"] is True
    new_token = rotated["routine"]["webhook_token"]
    assert new_token and new_token != old_token

    with pytest.raises(RoutineError) as exc_old:
        trigger_routine_webhook(rt, r.routine_id, old_token, {"action": "opened"})
    assert exc_old.value.status == 401

    res_new = trigger_routine_webhook(rt, r.routine_id, new_token, {"action": "opened"})
    assert res_new["ok"] is True
    assert len(rt.subagents.spawned) == 2

    # Non-webhook routine cannot rotate
    ev = rt.routines.save_routine(
        bot_id="ops",
        name="Event only",
        instruction="React.",
        trigger_type="event",
        event_source="github",
        deliver_to="silent",
        enabled=True,
    )
    with pytest.raises(RoutineError) as exc_non_wh:
        rotate_routine_webhook_token(rt, ev.routine_id)
    assert exc_non_wh.value.status == 400


def test_activate_event_routines_matching_and_dry_run(tmp_path: Path) -> None:
    rt = _make_runtime(tmp_path)
    r_exact = rt.routines.save_routine(
        bot_id="ops",
        name="PR Opened JaegerAI",
        instruction="Check PR.",
        trigger_type="event",
        event_source="github",
        event_filter="event_type=pull_request,repository.name=JaegerAI,labels=urgent",
        deliver_to="silent",
        enabled=True,
    )
    r_sub = rt.routines.save_routine(
        bot_id="ops",
        name="Mention Watcher",
        instruction="Watch mentions.",
        trigger_type="event",
        event_source="github",
        event_filter="release-blocker",
        deliver_to="silent",
        enabled=True,
    )
    r_wild = rt.routines.save_routine(
        bot_id="ops",
        name="All Events Logger",
        instruction="Log event.",
        trigger_type="event",
        event_source="*",
        event_filter="",
        deliver_to="silent",
        enabled=True,
    )
    rt.routines.save_routine(
        bot_id="ops",
        name="Disabled Watcher",
        instruction="Ignored.",
        trigger_type="event",
        event_source="github",
        event_filter="",
        deliver_to="silent",
        enabled=False,
    )
    rt.routines.save_routine(
        bot_id="ops",
        name="Other Source",
        instruction="Slack only.",
        trigger_type="event",
        event_source="slack",
        event_filter="",
        deliver_to="silent",
        enabled=True,
    )

    payload = {
        "repository": {"name": "JaegerAI"},
        "labels": ["bug", "urgent"],
        "title": "Fix release-blocker crash",
    }

    # Dry run previews matches without spawning
    preview = activate_event_routines(rt, "github", event_type="pull_request", payload=payload, dry_run=True)
    assert preview["ok"] is True
    assert preview["dry_run"] is True
    assert preview["matched_count"] == 3
    assert preview["triggered_count"] == 0
    assert {m["routine_id"] for m in preview["matched"]} == {r_exact.routine_id, r_sub.routine_id, r_wild.routine_id}
    assert len(rt.subagents.spawned) == 0

    # Live activation dispatches all 3 and publishes global bus event
    live = activate_event_routines(rt, "github", event_type="pull_request", payload=payload, dry_run=False)
    assert live["ok"] is True
    assert live["matched_count"] == 3
    assert live["triggered_count"] == 3
    assert live["errors"] == []
    assert len(rt.subagents.spawned) == 3
    assert any(ev == "routine.event_activated" and p["triggered_count"] == 3 for ev, p in rt.global_bus.events)

    # Non-matching filter only triggers wildcard
    other = activate_event_routines(rt, "github", event_type="push", payload={"repository": {"name": "Other"}}, dry_run=True)
    assert {m["routine_id"] for m in other["matched"]} == {r_wild.routine_id}

    # Empty event_source rejected with 400
    with pytest.raises(RoutineError) as exc_src:
        activate_event_routines(rt, "   ")
    assert exc_src.value.status == 400


@pytest.mark.asyncio
async def test_http_webhook_bearer_hmac_rotate_and_events_activate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import jaeger_gateway.routes_grokbot as rg_mod

    owner_state = {"ok": True}
    monkeypatch.setattr(rg_mod, "has_owner_access", lambda request: owner_state["ok"])
    rt = _make_runtime(tmp_path)
    wh = rt.routines.save_routine(
        bot_id="ops",
        name="HTTP Hook",
        instruction="Run hook.",
        trigger_type="webhook",
        deliver_to="silent",
        enabled=True,
    )
    ev = rt.routines.save_routine(
        bot_id="ops",
        name="Slack Alert",
        instruction="Triage alert.",
        trigger_type="event",
        event_source="slack",
        event_filter="channel=alerts",
        deliver_to="silent",
        enabled=True,
    )

    app = _make_app(rt)
    async with TestClient(TestServer(app)) as client:
        # 1. Bearer token auth on webhook
        resp = await client.post(
            f"/v1/routines/{wh.routine_id}/webhook",
            headers={"Authorization": f"Bearer {wh.webhook_token}"},
            json={"hello": "bearer"},
        )
        assert resp.status == 200
        data = await resp.json()
        assert data["ok"] is True

        # 2. HMAC-SHA256 via X-Hub-Signature-256
        body_bytes = json.dumps({"hello": "hmac"}).encode("utf-8")
        sig = "sha256=" + hmac.new(wh.webhook_token.encode("utf-8"), body_bytes, hashlib.sha256).hexdigest()
        resp_hmac = await client.post(
            f"/v1/routines/{wh.routine_id}/webhook",
            headers={"X-Hub-Signature-256": sig, "Content-Type": "application/json"},
            data=body_bytes,
        )
        assert resp_hmac.status == 200

        # 3. Rotate webhook token
        resp_rot = await client.post(f"/v1/routines/{wh.routine_id}/webhook/rotate")
        assert resp_rot.status == 200
        rot_data = await resp_rot.json()
        new_tok = rot_data["routine"]["webhook_token"]
        assert new_tok and new_tok != wh.webhook_token

        # Old bearer now 401
        resp_old = await client.post(
            f"/v1/routines/{wh.routine_id}/webhook",
            headers={"Authorization": f"Bearer {wh.webhook_token}"},
            json={},
        )
        assert resp_old.status == 401

        # 4. Event activation endpoint
        resp_ev = await client.post(
            "/v1/events/activate",
            json={"event_source": "slack", "event_type": "message", "payload": {"channel": "alerts", "text": "CPU 99%"}},
        )
        assert resp_ev.status == 200
        ev_data = await resp_ev.json()
        assert ev_data["ok"] is True
        assert ev_data["triggered_count"] == 1
        assert ev_data["triggered"][0]["routine_id"] == ev.routine_id

        # 5. E-Stop blocks /v1/events/activate with 409
        rt.governor._estop = True
        resp_estop = await client.post(
            "/v1/events/activate",
            json={"event_source": "slack", "payload": {"channel": "alerts"}},
        )
        assert resp_estop.status == 409
        estop_data = await resp_estop.json()
        assert estop_data["error"] == "estop_active"

        # 6. Non-owner rejected on rotate and /v1/events/activate
        rt.governor._estop = False
        owner_state["ok"] = False
        resp_no_owner_rot = await client.post(f"/v1/routines/{wh.routine_id}/webhook/rotate")
        assert resp_no_owner_rot.status == 403
        resp_no_owner_ev = await client.post("/v1/events/activate", json={"event_source": "slack"})
        assert resp_no_owner_ev.status == 403
