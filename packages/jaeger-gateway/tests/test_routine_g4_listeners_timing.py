"""Tests for G4: Grok Bot event listeners (Gmail, Slack, GitHub, Linear), flexible timing, and pause/expiry."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.routes_grokbot import register_grokbot_routes
from jaeger_gateway.runtime_modules.grokbot_team_service import (
    activate_event_routines,
    dispatch_channel_event_to_routines,
    trigger_routine_webhook,
)
from jaeger_orchestration.routines import (
    EVENT_SOURCE_CATALOG,
    RoutineError,
    RoutineStore,
    is_in_active_window,
    routine_lifecycle_status,
    validate_active_days,
    validate_active_hours,
)


class _FakeBus:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def publish(self, topic: str, payload: dict[str, Any]) -> None:
        self.events.append((topic, dict(payload)))


class _FakeGovernor:
    def __init__(self, estop_active: bool = False) -> None:
        self._estop = estop_active

    def snapshot(self) -> dict[str, Any]:
        return {"estop_active": self._estop}


class _FakeSubagents:
    def __init__(self) -> None:
        self.spawned: list[str] = []

    def spawn(self, prompt: str, **kwargs: Any) -> str:
        self.spawned.append(prompt)
        aid = f"ag_g4_{len(self.spawned)}"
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


def _make_runtime(tmp_path: Path) -> Any:
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    return SimpleNamespace(
        workspace=ws,
        routines=RoutineStore(tmp_path / "state"),
        global_bus=_FakeBus(),
        governor=_FakeGovernor(),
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
            "trigger_routine_webhook": lambda rid, token, payload, **kw: trigger_routine_webhook(
                rt, rid, token, payload, **kw
            ),
            "activate_event_routines": lambda src, **kw: activate_event_routines(rt, src, **kw),
        },
        global_bus=rt.global_bus,
        governor=rt.governor,
    )
    return app


def test_timing_validators_and_overnight_windows(tmp_path: Path) -> None:
    assert validate_active_hours("8:00-19:00") == "08:00-19:00"
    assert validate_active_hours("22:00-06:00") == "22:00-06:00"
    assert validate_active_days("weekdays") == "mon,tue,wed,thu,fri"
    assert validate_active_days("weekends") == "sat,sun"
    assert validate_active_days("daily") == ""

    with pytest.raises(RoutineError):
        validate_active_hours("25:00-26:00")
    with pytest.raises(RoutineError):
        validate_active_hours("09:00-09:00")
    with pytest.raises(RoutineError):
        validate_active_days("funday")

    store = RoutineStore(tmp_path / "state")
    day_rtn = store.save_routine(
        bot_id="jaeger",
        name="Weekday daytime",
        instruction="Check queue.",
        trigger_type="interval",
        interval_s=60,
        timezone="UTC",
        active_hours="09:00-17:00",
        active_days="weekdays",
        enabled=True,
    )
    wed_noon = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc).timestamp()
    wed_eve = datetime(2026, 12, 16, 20, 0, tzinfo=timezone.utc).timestamp()
    sat_noon = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc).timestamp()

    assert is_in_active_window(day_rtn, now=wed_noon) is True
    assert is_in_active_window(day_rtn, now=wed_eve) is False
    assert is_in_active_window(day_rtn, now=sat_noon) is False

    night_rtn = store.save_routine(
        bot_id="jaeger",
        name="Overnight watch",
        instruction="Monitor alerts.",
        trigger_type="interval",
        interval_s=60,
        timezone="UTC",
        active_hours="22:00-06:00",
        enabled=True,
    )
    wed_23 = datetime(2026, 12, 16, 23, 30, tzinfo=timezone.utc).timestamp()
    thu_03 = datetime(2026, 12, 17, 3, 0, tzinfo=timezone.utc).timestamp()
    assert is_in_active_window(night_rtn, now=wed_23) is True
    assert is_in_active_window(night_rtn, now=thu_03) is True
    assert is_in_active_window(night_rtn, now=wed_noon) is False


def test_claim_due_enforces_pause_expiry_max_runs_and_window(tmp_path: Path) -> None:
    store = RoutineStore(tmp_path / "state")
    base = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc).timestamp()

    r_exp = store.save_routine(
        bot_id="jaeger",
        name="Expired watch",
        instruction="Stop watching.",
        trigger_type="interval",
        interval_s=30,
        expires_at=base - 10,
        enabled=True,
    )
    r_paused = store.save_routine(
        bot_id="jaeger",
        name="Paused watch",
        instruction="Wait.",
        trigger_type="interval",
        interval_s=30,
        paused_until=base + 300,
        enabled=True,
    )
    r_finite = store.save_routine(
        bot_id="jaeger",
        name="Finite watch",
        instruction="Run twice.",
        trigger_type="interval",
        interval_s=30,
        max_runs=2,
        enabled=True,
    )

    with store._connect() as conn:
        conn.execute("UPDATE bot_routines SET next_run_at = ?", (base - 5,))

    claimed1 = store.claim_due(now=base, limit=4)
    assert [r.routine_id for r in claimed1] == [r_finite.routine_id]
    assert claimed1[0].run_count == 1
    assert store.get(r_exp.routine_id).enabled is False
    assert store.get(r_exp.routine_id).last_status == "expired"
    assert store.get(r_paused.routine_id).enabled is True

    claimed2 = store.claim_due(now=base + 60, limit=4)
    assert [r.routine_id for r in claimed2] == [r_finite.routine_id]
    r_finite_after = store.get(r_finite.routine_id)
    assert r_finite_after is not None
    assert r_finite_after.run_count == 2
    assert r_finite_after.enabled is False
    assert routine_lifecycle_status(r_finite_after, now=base + 60) == "expired"

    claimed3 = store.claim_due(now=base + 305, limit=4)
    assert [r.routine_id for r in claimed3] == [r_paused.routine_id]


def test_grokbot_event_listeners_sources_cooldown_and_channel_bridge(tmp_path: Path) -> None:
    rt = _make_runtime(tmp_path)
    t0 = datetime(2026, 12, 16, 14, 0, tzinfo=timezone.utc).timestamp()

    r_gmail = rt.routines.save_routine(
        bot_id="jaeger",
        name="Gmail invoice watcher",
        instruction="Triage urgent invoice emails.",
        trigger_type="event",
        event_source="gmail",
        event_filter="from=billing@acme.com",
        cooldown_s=120,
        enabled=True,
    )
    r_multi = rt.routines.save_routine(
        bot_id="jaeger",
        name="GitHub + Linear PR/Issue watcher",
        instruction="Track merged PRs and Linear state changes.",
        trigger_type="event",
        event_source="github,linear",
        event_filter="repo=jaeger",
        max_runs=1,
        enabled=True,
    )
    r_slack = rt.routines.save_routine(
        bot_id="jaeger",
        name="Slack daytime mentions",
        instruction="Answer urgent Slack mentions.",
        trigger_type="event",
        event_source="slack",
        event_filter="event_type=mention",
        timezone="UTC",
        active_hours="09:00-17:00",
        enabled=True,
    )

    res_g1 = dispatch_channel_event_to_routines(
        rt,
        channel="email",
        sender="billing@acme.com",
        text="Invoice #42 due",
        metadata={"provider": "gmail", "from": "billing@acme.com"},
    )
    assert res_g1["triggered_count"] == 1
    assert res_g1["triggered"][0]["routine_id"] == r_gmail.routine_id

    res_g2 = activate_event_routines(
        rt,
        "gmail",
        event_type="message.received",
        payload={"from": "billing@acme.com"},
    )
    assert res_g2["triggered_count"] == 0
    assert res_g2["skipped_count"] == 1
    assert res_g2["skipped"][0]["reason"] == "cooldown"

    res_gh1 = activate_event_routines(
        rt,
        "github",
        event_type="pr.merged",
        payload={"repo": "jaeger"},
        now=t0,
    )
    assert res_gh1["triggered_count"] == 1
    assert res_gh1["triggered"][0]["routine_id"] == r_multi.routine_id
    assert rt.routines.get(r_multi.routine_id).enabled is False

    t_night = datetime(2026, 12, 16, 22, 0, tzinfo=timezone.utc).timestamp()
    res_sl = activate_event_routines(
        rt,
        "slack",
        event_type="mention",
        payload={"channel": "#eng"},
        now=t_night,
    )
    assert res_sl["triggered_count"] == 0
    assert res_sl["skipped_count"] == 1
    assert res_sl["skipped"][0]["routine_id"] == r_slack.routine_id
    assert res_sl["skipped"][0]["reason"] == "outside_window"


@pytest.mark.asyncio
async def test_http_event_sources_pause_resume_and_timing_controls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import jaeger_gateway.routes_grokbot as rg_mod

    owner_state = {"ok": False}
    monkeypatch.setattr(rg_mod, "has_owner_access", lambda _request: owner_state["ok"])
    rt = _make_runtime(tmp_path)
    app = _make_app(rt)
    async with TestClient(TestServer(app)) as client:
        denied = await client.get("/v1/routines/event-sources")
        assert denied.status == 403
        owner_state["ok"] = True
        resp = await client.get("/v1/routines/event-sources")
        assert resp.status == 200
        data = await resp.json()
        source_ids = {s["id"] for s in data["sources"]}
        assert {"gmail", "slack", "github", "linear"}.issubset(source_ids)
        assert data["count"] == len(EVENT_SOURCE_CATALOG)

        create = await client.post(
            "/v1/routines",
            json={
                "bot_id": "jaeger",
                "name": "Linear triage",
                "instruction": "Triage new Linear issues.",
                "trigger_type": "event",
                "event_source": "linear",
                "event_filter": "team=ENG",
                "active_hours": "08:00-18:00",
                "active_days": "weekdays",
                "cooldown_s": 60,
                "max_runs": 5,
                "enabled": True,
            },
        )
        assert create.status == 201
        rtn = (await create.json())["routine"]
        rid = rtn["routine_id"]
        assert rtn["active_hours"] == "08:00-18:00"
        assert rtn["active_days"] == "mon,tue,wed,thu,fri"
        assert rtn["cooldown_s"] == 60.0
        assert rtn["max_runs"] == 5

        pause = await client.post(f"/v1/routines/{rid}/pause", json={"duration_s": 600})
        assert pause.status == 200
        paused_rtn = (await pause.json())["routine"]
        assert paused_rtn["enabled"] is True
        assert paused_rtn["paused_until"] is not None
        assert paused_rtn["lifecycle_status"] == "paused"

        resume = await client.post(f"/v1/routines/{rid}/resume", json={})
        assert resume.status == 200
        resumed_rtn = (await resume.json())["routine"]
        assert resumed_rtn["paused_until"] is None
        assert resumed_rtn["enabled"] is True

        patch_exp = await client.patch(f"/v1/routines/{rid}", json={"expires_at": 1000.0})
        assert patch_exp.status == 200
        assert (await patch_exp.json())["routine"]["lifecycle_status"] == "expired"

        res_blocked = await client.post(f"/v1/routines/{rid}/resume", json={})
        assert res_blocked.status == 409

        res_cleared = await client.post(f"/v1/routines/{rid}/resume", json={"clear_expiry": True})
        assert res_cleared.status == 200
        assert (await res_cleared.json())["routine"]["expires_at"] is None
