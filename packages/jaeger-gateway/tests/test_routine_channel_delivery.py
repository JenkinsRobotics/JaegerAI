"""Focused tests for H11: delivering routine results to messaging platforms via ChannelHub."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_channels.relay import ChannelHub
from jaeger_gateway.navigation_routines import read_routines
from jaeger_gateway.routes_grokbot import register_grokbot_routes
from jaeger_gateway.runtime_modules.grokbot_team_service import dispatch_routine_run
from jaeger_orchestration.routines import BotRoutine, RoutineError, RoutineStore


class _FakeBus:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def publish(self, event: str, payload: dict[str, Any]) -> None:
        self.events.append((event, dict(payload)))


class _FakeGovernor:
    def snapshot(self) -> dict[str, Any]:
        return {"estop_active": False}


class _FakeSubagents:
    def __init__(self, reply: str = "Daily summary ready.") -> None:
        self.reply = reply
        self.last_on_complete = None

    def spawn(self, prompt: str, **kwargs: Any) -> str:
        self.last_on_complete = kwargs.get("on_complete")
        if callable(self.last_on_complete):
            self.last_on_complete({"ok": True, "agent_id": "ag_test_1", "content": self.reply})
        return "ag_test_1"


class _FakeStore:
    def __init__(self) -> None:
        self.sessions: dict[str, dict[str, Any]] = {}
        self.messages: list[tuple[str, str, str]] = []

    def get_session(self, sid: str) -> dict[str, Any] | None:
        return self.sessions.get(sid)

    def create_session(self, *, session_id: str, title: str = "", **kwargs: Any) -> dict[str, Any]:
        row = {"session_id": session_id, "title": title, **kwargs}
        self.sessions[session_id] = row
        return row

    def append_message(self, sid: str, role: str, content: str, metadata: dict[str, Any] | None = None) -> int:
        self.messages.append((sid, role, content))
        return len(self.messages)


def _make_runtime(tmp_path: Path, *, reply: str = "Daily summary ready.", with_channels: bool = True) -> Any:
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    return SimpleNamespace(
        workspace=ws,
        routines=RoutineStore(tmp_path / "state"),
        channels=ChannelHub(tmp_path / "state") if with_channels else None,
        global_bus=_FakeBus(),
        governor=_FakeGovernor(),
        subagents=_FakeSubagents(reply=reply),
        store=_FakeStore(),
        bot_roster=SimpleNamespace(get=lambda bid: SimpleNamespace(bot_id=bid, name=bid)),
        _subagent_meta={},
    )


def test_routine_store_channel_validation_and_migration(tmp_path: Path) -> None:
    db_dir = tmp_path / "legacy_state"
    db_dir.mkdir()
    db_path = db_dir / "bot_routines.sqlite3"
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            """
            CREATE TABLE bot_routines (
                routine_id TEXT PRIMARY KEY,
                bot_id TEXT NOT NULL,
                name TEXT NOT NULL,
                instruction TEXT NOT NULL,
                trigger_type TEXT NOT NULL DEFAULT 'cron',
                cron_expr TEXT NOT NULL DEFAULT '',
                interval_s REAL,
                timezone TEXT NOT NULL DEFAULT 'local',
                deliver_to TEXT NOT NULL DEFAULT 'bot_dm',
                folder TEXT NOT NULL DEFAULT '',
                event_source TEXT NOT NULL DEFAULT '',
                event_filter TEXT NOT NULL DEFAULT '',
                webhook_token TEXT NOT NULL DEFAULT '',
                timeout_s REAL NOT NULL DEFAULT 900.0,
                enabled INTEGER NOT NULL DEFAULT 1,
                progress_note TEXT NOT NULL DEFAULT '',
                next_run_at REAL,
                last_run_at REAL,
                last_status TEXT NOT NULL DEFAULT '',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )

    store = RoutineStore(db_dir)

    with pytest.raises(RoutineError) as bad_ch:
        store.save_routine(
            bot_id="jaeger",
            name="Bad channel",
            instruction="Check status",
            trigger_type="interval",
            interval_s=60,
            deliver_to="channel",
            delivery_channel="carrier_pigeon",
            delivery_recipient="#ops",
        )
    assert bad_ch.value.code == "bad_delivery"

    with pytest.raises(RoutineError) as no_rcpt:
        store.save_routine(
            bot_id="jaeger",
            name="Missing recipient",
            instruction="Check status",
            trigger_type="interval",
            interval_s=60,
            deliver_to="channel",
            delivery_channel="slack",
            delivery_recipient="",
        )
    assert no_rcpt.value.code == "bad_delivery"

    saved = store.save_routine(
        bot_id="jaeger",
        name="Ops digest",
        instruction="Summarize alerts",
        trigger_type="interval",
        interval_s=60,
        deliver_to="channel",
        delivery_channel="slack",
        delivery_recipient="#ops",
    )
    loaded = store.get(saved.routine_id)
    assert loaded is not None
    assert loaded.deliver_to == "channel"
    assert loaded.delivery_channel == "slack"
    assert loaded.delivery_recipient == "#ops"

    updated = store.save_routine(
        bot_id="jaeger",
        name="Ops digest",
        instruction="Summarize alerts",
        trigger_type="interval",
        interval_s=60,
        deliver_to="bot_dm",
        routine_id=saved.routine_id,
    )
    assert updated.deliver_to == "bot_dm"
    assert updated.delivery_channel == ""
    assert updated.delivery_recipient == ""


def test_dispatch_routine_run_external_channel_queues_for_approval_and_redacts(tmp_path: Path) -> None:
    rt = _make_runtime(tmp_path, reply="Build green. Token sk-1234567890abcdefghijklmnop leaked?")
    routine = rt.routines.save_routine(
        bot_id="jaeger",
        name="Nightly check",
        instruction="Report status",
        trigger_type="interval",
        interval_s=60,
        deliver_to="channel",
        delivery_channel="slack",
        delivery_recipient="#eng-alerts",
    )

    out = dispatch_routine_run(rt, routine)
    assert out["ok"] is True

    outbox = rt.channels.list_outbox(limit=10)
    assert len(outbox) == 1
    msg = outbox[0]
    assert msg.channel == "slack"
    assert msg.recipient == "#eng-alerts"
    assert msg.status == "queued_for_approval"
    assert msg.approved is False
    assert "sk-1234567890abcdefghijklmnop" not in msg.body
    assert "Nightly check" in msg.body

    payload = [p for e, p in rt.global_bus.events if e == "scheduled.result"][0]
    assert payload["deliver_to"] == "channel"
    assert payload["channel"] == "slack"
    assert payload["message_id"] == msg.message_id
    assert payload["delivery_status"] == "queued_for_approval"


def test_dispatch_routine_run_local_log_delivers_immediately(tmp_path: Path) -> None:
    rt = _make_runtime(tmp_path, reply="All clear.")
    routine = rt.routines.save_routine(
        bot_id="jaeger",
        name="Local heartbeat",
        instruction="Ping",
        trigger_type="interval",
        interval_s=60,
        deliver_to="channel",
        delivery_channel="local_log",
        delivery_recipient="ops-log",
    )

    out = dispatch_routine_run(rt, routine)
    assert out["ok"] is True

    outbox = rt.channels.list_outbox(limit=10)
    assert len(outbox) == 1
    assert outbox[0].status == "sent"
    assert outbox[0].approved is True


def test_dispatch_routine_run_silent_pass_suppresses_channel_delivery(tmp_path: Path) -> None:
    rt = _make_runtime(tmp_path, reply="(pass)")
    routine = rt.routines.save_routine(
        bot_id="jaeger",
        name="Quiet watcher",
        instruction="Watch",
        trigger_type="interval",
        interval_s=60,
        deliver_to="channel",
        delivery_channel="telegram",
        delivery_recipient="chat_123",
    )

    out = dispatch_routine_run(rt, routine)
    assert out["ok"] is True
    assert rt.channels.list_outbox(limit=10) == []


def test_dispatch_routine_run_blocks_invalid_channel_scope(tmp_path: Path) -> None:
    rt = _make_runtime(tmp_path, reply="Should not run")
    bad = BotRoutine(
        routine_id="rtn_bad",
        bot_id="jaeger",
        name="Bad",
        instruction="Do stuff",
        deliver_to="channel",
        delivery_channel="unknown",
        delivery_recipient="",
    )
    out = dispatch_routine_run(rt, bad)
    assert out == {"ok": False, "error": "invalid_routine_scope"}


def test_navigation_routines_exposes_channel_delivery(tmp_path: Path) -> None:
    rt = _make_runtime(tmp_path)
    rt.routines.save_routine(
        bot_id="jaeger",
        name="Telegram digest",
        instruction="Digest",
        trigger_type="interval",
        interval_s=120,
        deliver_to="channel",
        delivery_channel="telegram",
        delivery_recipient="@owner",
    )
    nav = read_routines(None, {}, runtime=rt)
    assert len(nav["routines"]) == 1
    item = nav["routines"][0]
    assert item["delivery"] == "Channel (telegram: @owner)"
    assert item["delivery_channel"] == "telegram"
    assert item["delivery_recipient"] == "@owner"


@pytest.mark.asyncio
async def test_post_routines_route_persists_channel_delivery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import jaeger_gateway.routes_grokbot as rg_mod

    monkeypatch.setattr(rg_mod, "has_owner_access", lambda request: True)
    rt = _make_runtime(tmp_path)
    app = web.Application()
    register_grokbot_routes(
        app,
        grokbot_team={"routines": rt.routines},
        global_bus=rt.global_bus,
        governor=rt.governor,
    )
    async with TestClient(TestServer(app)) as client:
        bad = await client.post(
            "/v1/routines",
            json={
                "bot_id": "jaeger",
                "name": "Missing target",
                "instruction": "Run",
                "trigger_type": "interval",
                "interval_s": 60,
                "deliver_to": "channel",
                "delivery_channel": "discord",
            },
        )
        assert bad.status == 400

        ok = await client.post(
            "/v1/routines",
            json={
                "bot_id": "jaeger",
                "name": "Discord digest",
                "instruction": "Run",
                "trigger_type": "interval",
                "interval_s": 60,
                "deliver_to": "channel",
                "delivery_channel": "discord",
                "delivery_recipient": "#updates",
            },
        )
        assert ok.status == 201
        data = await ok.json()
        assert data["ok"] is True
        assert data["routine"]["deliver_to"] == "channel"
        assert data["routine"]["delivery_channel"] == "discord"
        assert data["routine"]["delivery_recipient"] == "#updates"


@pytest.mark.asyncio
async def test_matrix_routine_delivery_and_connections_projection(tmp_path, monkeypatch):
    import jaeger_gateway.routes_grokbot as rg_mod
    from jaeger_gateway.navigation_connections import read_connections

    monkeypatch.setattr(rg_mod, "has_owner_access", lambda request: True)
    rt = _make_runtime(tmp_path)
    rt.channels.register_adapter("matrix", lambda msg: {"ok": True, "event_id": "$ev1"})
    conn_view = read_connections(None, {}, runtime=rt)
    ids = {item["id"]: item["name"] for item in conn_view["connections"]}
    assert ids.get("channel:matrix") == "Matrix"

    app = web.Application()
    register_grokbot_routes(
        app,
        grokbot_team={"routines": rt.routines},
        global_bus=rt.global_bus,
        governor=rt.governor,
    )
    async with TestClient(TestServer(app)) as client:
        ok = await client.post(
            "/v1/routines",
            json={
                "bot_id": "chief",
                "name": "Matrix ops digest",
                "instruction": "Run",
                "trigger_type": "interval",
                "interval_s": 60,
                "deliver_to": "channel",
                "delivery_channel": "matrix",
                "delivery_recipient": "!ops:matrix.example.org",
            },
        )
        assert ok.status == 201
        data = await ok.json()
        assert data["ok"] is True
        assert data["routine"]["deliver_to"] == "channel"
        assert data["routine"]["delivery_channel"] == "matrix"
        assert data["routine"]["delivery_recipient"] == "!ops:matrix.example.org"
