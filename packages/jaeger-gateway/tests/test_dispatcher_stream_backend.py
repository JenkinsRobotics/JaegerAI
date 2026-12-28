"""Unit and integration tests for the dispatcher stream backend lane (F-018, peer wake-on-reply, webhook chain_id)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import pytest

from jaeger_gateway.routes_grokbot import register_grokbot_routes
from jaeger_gateway.routes_helpers import ACTOR_KEY, SCOPES_KEY
from jaeger_gateway.routes_nexus_v1 import register_nexus_v1_routes
from jaeger_gateway.routes_sessions import register_session_routes
from jaeger_gateway.runtime_modules.bot_dm_service import append_bot_dm_message, ensure_bot_dm_session
from jaeger_gateway.runtime_modules.coordination_stream import invoke_subagent_message_bot
from jaeger_gateway.runtime_modules.grokbot_team_service import (
    _settle_bot_exchange,
    activate_event_routines,
    send_async_bot_message,
    trigger_routine_webhook,
)
from jaeger_gateway.runtime_modules.reactive_wake_coordinator import ReactiveWakeCoordinator
from jaeger_gateway.store import MAIN_CHAT_SESSION_ID, GatewayStore
from jaeger_orchestration import BotExchangeStore, RoutineStore, RoutineError


@dataclass
class _StubBot:
    bot_id: str
    name: str
    enabled: bool = True
    backend: str = "jaeger_loop"
    kind: str = "agent"
    created_at: float = 1_700_000_000.0
    model_override: str = ""


class _StubRoster:
    def __init__(self, bots: list[_StubBot]) -> None:
        self._bots = {b.bot_id: b for b in bots}

    def get(self, bot_id: str) -> _StubBot | None:
        return self._bots.get(str(bot_id or "").strip().lower())


class _RecordingBus:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def publish(self, event: str, payload: dict[str, Any]) -> None:
        self.events.append((event, dict(payload)))


class _RecordingHub:
    def __init__(self) -> None:
        self.events: list[tuple[str, str, dict[str, Any]]] = []

    def publish(self, session_id: str, event: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.events.append((session_id, event, dict(payload)))
        return {"session_id": session_id, "event": event, "payload": dict(payload)}

    def publish_scheduled_result(self, **kwargs: Any) -> None:
        self.events.append((str(kwargs.get("session_id") or ""), "scheduled.result", dict(kwargs)))

    def history_cursor(self, _sid: str) -> int:
        return 0


class _RecordingCoordinator:
    def __init__(self, *, busy_sessions: set[str] | None = None) -> None:
        self.submissions: list[dict[str, Any]] = []
        self.busy_sessions = set(busy_sessions or ())

    def submit(self, session_id: str, prompt: str, **kwargs: Any) -> dict[str, Any]:
        rec = {
            "session_id": session_id,
            "prompt": prompt,
            "was_busy": session_id in self.busy_sessions,
            **kwargs,
        }
        self.submissions.append(rec)
        return {"ok": True, "queued": rec["was_busy"], "request_id": kwargs.get("request_id", "")}


class _StubSubagents:
    def __init__(self) -> None:
        self.spawned: list[dict[str, Any]] = []
        self._agents: dict[str, dict[str, Any]] = {}

    def spawn(self, prompt: str, **kwargs: Any) -> str:
        aid = f"sub_{len(self.spawned) + 1}"
        rec = {"agent_id": aid, "prompt": prompt, **kwargs}
        self.spawned.append(rec)
        self._agents[aid] = rec
        return aid

    def get_agent(self, agent_id: str) -> dict[str, Any] | None:
        return self._agents.get(agent_id)

    def list_agents(self) -> list[dict[str, Any]]:
        return []

    def cancel(self, _agent_id: str, reason: str = "") -> None:
        pass


def _make_runtime(tmp_path: Path, *, busy_sessions: set[str] | None = None, bots: list[_StubBot] | None = None) -> Any:
    store = GatewayStore(tmp_path / "sessions.sqlite3")
    store.main_chat_session()
    exchanges = BotExchangeStore(tmp_path / "state")
    routines = RoutineStore(tmp_path / "state")
    roster = _StubRoster(
        bots
        or [
            _StubBot("systems_principal", "Systems Principal"),
            _StubBot("coder", "Coder"),
            _StubBot("researcher", "Researcher"),
            _StubBot("reviewer", "Reviewer"),
            _StubBot("ops", "Ops"),
            _StubBot("qa", "QA"),
            _StubBot("sec", "Sec"),
            _StubBot("docs", "Docs"),
        ]
    )
    hub = _RecordingHub()
    bus = _RecordingBus()
    coord = _RecordingCoordinator(busy_sessions=busy_sessions)
    subagents = _StubSubagents()
    governor = SimpleNamespace(snapshot=lambda: {"estop_active": False})
    rt = SimpleNamespace(
        store=store,
        bot_exchanges=exchanges,
        routines=routines,
        bot_roster=roster,
        hub=hub,
        global_bus=bus,
        coordinator=coord,
        subagents=subagents,
        governor=governor,
        workspace=tmp_path,
        _subagent_meta={},
    )
    rt.reactive_wake = ReactiveWakeCoordinator(rt, debounce_s=0.01)
    return rt


@pytest.mark.asyncio
async def test_f018_canonical_session_open_and_legacy_compat(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "sessions.sqlite3")
    store.main_chat_session()
    roster = _StubRoster([_StubBot("systems_principal", "Systems Principal", created_at=1_700_000_000.0)])
    rt = SimpleNamespace(store=store, bot_roster=roster)

    # Seed bot DM history on canonical sess_bot_systems_principal
    append_bot_dm_message(rt, "systems_principal", "assistant", "Earlier bot DM finding")

    # Seed legacy sess_phone_home_systems_principal and archive it to verify no unarchive/copy/delete
    legacy_id = "sess_phone_home_systems_principal"
    store.create_session(session_id=legacy_id, title="Legacy Home", metadata={"bot_id": "systems_principal"})
    store.append_message(legacy_id, "user", "Legacy phone chat message")
    with store._connect() as conn:
        conn.execute("UPDATE sessions SET status = ? WHERE session_id = ?", ("archived", legacy_id))
        conn.commit()

    app = web.Application()

    @web.middleware
    async def auth_mw(request: web.Request, handler: Any) -> web.StreamResponse:
        role = request.headers.get("X-Test-Role", "owner")
        if role == "owner":
            request[ACTOR_KEY] = "owner:local"
            request[SCOPES_KEY] = frozenset({"*"})
        else:
            request[ACTOR_KEY] = "phone_guest"
            request[SCOPES_KEY] = frozenset({"chat:read"})
        return await handler(request)

    app.middlewares.append(auth_mw)
    register_nexus_v1_routes(app, store=store, bot_roster=roster)
    register_session_routes(app, store=store, coordinator=None, hub=_RecordingHub())

    async with TestClient(TestServer(app)) as client:
        # 1. Canonical open returns sess_bot_<id> with legacy_session_id linked (link-only)
        resp = await client.post(
            "/v1/sessions/with-agent",
            json={"agent_id": "systems_principal", "persistent": True, "canonical": True},
        )
        assert resp.status == 200
        sess = (await resp.json())["session"]
        assert sess["session_id"] == "sess_bot_systems_principal"
        assert sess["canonical_session_id"] == "sess_bot_systems_principal"
        assert sess["legacy_session_id"] == legacy_id
        assert sess["is_home"] is True

        # Canonical session holds bot DM history and did NOT copy legacy messages
        msgs_resp = await client.get("/v1/sessions/sess_bot_systems_principal/messages")
        assert msgs_resp.status == 200
        canon_msgs = (await msgs_resp.json())["messages"]
        assert any("Earlier bot DM finding" in m["content"] for m in canon_msgs)
        assert not any("Legacy phone chat message" in m["content"] for m in canon_msgs)

        # Legacy session remains readable, intact, and still archived
        legacy_after = store.get_session(legacy_id)
        assert legacy_after is not None
        assert legacy_after["status"] == "archived"
        leg_msgs_resp = await client.get(f"/v1/sessions/{legacy_id}/messages")
        assert leg_msgs_resp.status == 200
        assert any("Legacy phone chat message" in m["content"] for m in (await leg_msgs_resp.json())["messages"])

        # Owner session list includes canonical_session_id on legacy phone home row
        list_resp = await client.get("/v1/sessions?archived=include")
        assert list_resp.status == 200
        listed = {s["session_id"]: s for s in (await list_resp.json())["sessions"]}
        assert listed[legacy_id]["canonical_session_id"] == "sess_bot_systems_principal"
        assert listed[legacy_id]["is_home"] is True

        # 2. Without canonical flag (phone client behavior), still returns sess_phone_home_<id>
        phone_resp = await client.post(
            "/v1/sessions/with-agent",
            json={"agent_id": "systems_principal", "persistent": True},
        )
        assert phone_resp.status == 200
        assert (await phone_resp.json())["session"]["session_id"] == legacy_id

        # 3. Chief stays on dispatch session
        chief_resp = await client.post(
            "/v1/sessions/with-agent",
            json={"agent_id": "chief", "persistent": True, "canonical": True},
        )
        assert chief_resp.status == 200
        assert (await chief_resp.json())["session"]["session_id"] == store.dispatch_id

        # 4. Non-owner read of sess_bot_<id> remains 404
        non_owner = await client.get(
            "/v1/sessions/sess_bot_systems_principal/messages",
            headers={"X-Test-Role": "guest"},
        )
        assert non_owner.status == 404

        # 5. Recreated bot uses epoch suffix
        recreated_epoch = 1_800_000_000.0
        roster._bots["systems_principal"] = _StubBot(
            "systems_principal", "Systems Principal", created_at=recreated_epoch
        )
        rec_resp = await client.post(
            "/v1/sessions/with-agent",
            json={"agent_id": "systems_principal", "persistent": True, "canonical": True},
        )
        assert rec_resp.status == 200
        rec_sess = (await rec_resp.json())["session"]
        assert rec_sess["session_id"] == f"sess_bot_systems_principal_{int(recreated_epoch * 1_000_000)}"
        assert rec_sess["canonical_session_id"] == rec_sess["session_id"]


def test_peer_message_and_wake_on_reply_priority_true_idle_and_busy(tmp_path: Path) -> None:
    rt = _make_runtime(tmp_path, busy_sessions={MAIN_CHAT_SESSION_ID})

    res = send_async_bot_message(
        rt,
        source_bot_id="chief",
        target_bot_id="systems_principal",
        text="Audit gateway latency",
        chain_id="wake_test_1",
        priority=True,
    )
    assert res["ok"] is True
    ex = res["exchange"]
    eid = ex["exchange_id"]
    assert ex["ask_id"] == eid
    assert ex["from_bot"] == "chief"
    assert ex["to_bot"] == "systems_principal"
    assert ex["origin_session"] == MAIN_CHAT_SESSION_ID
    assert ex["chain_id"] == "wake_test_1"
    assert ex["priority"] == "normal"
    assert ex["wake_on_reply"] is True

    # Outbound peer_message card appended + live coordination.stream published
    msgs = rt.store.list_messages(MAIN_CHAT_SESSION_ID)
    peer_msgs = [m for m in msgs if (m.get("metadata") or {}).get("kind") == "peer_message"]
    assert len(peer_msgs) == 1
    assert peer_msgs[0]["content"] == "Messaged @systems_principal"
    assert peer_msgs[0]["metadata"]["source"] == "coordination_stream"
    assert peer_msgs[0]["metadata"]["target_session_id"] == "sess_bot_systems_principal"
    assert any(ev == "coordination.stream" for _, ev, _ in rt.hub.events)
    assert any(ev == "coordination.stream" for ev, _ in rt.global_bus.events)

    # Settle exchange -> appends Reply from @systems_principal + enqueues wake FIFO on busy session
    settled = _settle_bot_exchange(
        rt,
        eid=eid,
        src="chief",
        dst="systems_principal",
        result={"ok": True, "content": "Latency is 14ms p95."},
    )
    assert settled is not None and settled["status"] == "completed"

    msgs_after = rt.store.list_messages(MAIN_CHAT_SESSION_ID)
    replies = [m for m in msgs_after if (m.get("metadata") or {}).get("kind") == "peer_reply"]
    assert len(replies) == 1
    rmeta = replies[0]["metadata"]
    assert replies[0]["content"] == "Reply from @systems_principal"
    assert rmeta["source"] == "coordination_stream"
    assert rmeta["from_bot"] == "systems_principal"
    assert rmeta["to_bot"] == "chief"
    assert rmeta["chain_id"] == "wake_test_1"
    assert rmeta["ask_id"] == eid

    assert len(rt.coordinator.submissions) == 1
    sub = rt.coordinator.submissions[0]
    assert sub["session_id"] == MAIN_CHAT_SESSION_ID
    assert sub["multitask_strategy"] == "enqueue"
    assert sub["system_wake"] is True
    assert sub["owner_authenticated"] is False
    assert sub["was_busy"] is True

    # Duplicate settlement does NOT duplicate card or wake
    _settle_bot_exchange(
        rt,
        eid=eid,
        src="chief",
        dst="systems_principal",
        result={"ok": True, "content": "Duplicate delivery"},
    )
    msgs_dup = [
        m for m in rt.store.list_messages(MAIN_CHAT_SESSION_ID)
        if (m.get("metadata") or {}).get("kind") == "peer_reply"
    ]
    assert len(msgs_dup) == 1
    assert len(rt.coordinator.submissions) == 1


def test_peer_reply_priority_false_records_card_without_wake(tmp_path: Path) -> None:
    rt = _make_runtime(tmp_path)
    res = send_async_bot_message(
        rt,
        source_bot_id="chief",
        target_bot_id="coder",
        text="FYI log this metric",
        priority=False,
    )
    eid = res["exchange"]["exchange_id"]
    assert res["exchange"]["wake_on_reply"] is False
    assert res["exchange"]["priority"] == "low"

    _settle_bot_exchange(
        rt,
        eid=eid,
        src="chief",
        dst="coder",
        result={"ok": True, "content": "Logged."},
    )
    replies = [
        m for m in rt.store.list_messages(MAIN_CHAT_SESSION_ID)
        if (m.get("metadata") or {}).get("kind") == "peer_reply"
    ]
    assert len(replies) == 1
    assert replies[0]["metadata"]["priority"] == "low"
    assert len(rt.coordinator.submissions) == 0


def test_guards_hops_cycle_fanout_depth_and_specialist_isolation(tmp_path: Path) -> None:
    rt = _make_runtime(tmp_path)

    # 1. Cycle detection (409)
    with pytest.raises(RoutineError) as cyc:
        send_async_bot_message(
            rt,
            source_bot_id="systems_principal",
            target_bot_id="coder",
            text="loop back",
            hop_chain=["chief", "coder", "systems_principal"],
        )
    assert cyc.value.status == 409 and cyc.value.code == "cycle_detected"

    # 2. Hop limit 6 (429)
    with pytest.raises(RoutineError) as hop:
        send_async_bot_message(
            rt,
            source_bot_id="sec",
            target_bot_id="docs",
            text="too deep",
            hop_chain=["chief", "coder", "researcher", "reviewer", "ops", "qa", "sec"],
        )
    assert hop.value.status == 429 and hop.value.code == "hop_limit"

    # 3. Specialist cannot message owner directly (403)
    for bad_target in ("owner", "matthew", "main_chat", "sess_jaeger_chat"):
        with pytest.raises(RoutineError) as forbidden:
            send_async_bot_message(
                rt,
                source_bot_id="coder",
                target_bot_id=bad_target,
                text="direct spam",
            )
        assert forbidden.value.status == 403 and forbidden.value.code == "owner_delivery_forbidden"

    # 4. Specialist-to-specialist hop does NOT post to Matthew's dispatch stream or wake coordinator
    spec_res = send_async_bot_message(
        rt,
        source_bot_id="coder",
        target_bot_id="reviewer",
        text="check my diff",
        hop_chain=["chief", "coder"],
    )
    _settle_bot_exchange(
        rt,
        eid=spec_res["exchange"]["exchange_id"],
        src="coder",
        dst="reviewer",
        result={"ok": True, "content": "LGTM"},
    )
    assert len(rt.store.list_messages(MAIN_CHAT_SESSION_ID)) == 0
    assert len(rt.coordinator.submissions) == 0

    # 5. Fan-out cap of 4 outstanding coordinator exchanges
    eids: list[str] = []
    for bot in ("systems_principal", "coder", "researcher", "reviewer"):
        out = send_async_bot_message(rt, source_bot_id="chief", target_bot_id=bot, text=f"task for {bot}")
        eids.append(out["exchange"]["exchange_id"])

    with pytest.raises(RoutineError) as fan:
        send_async_bot_message(rt, source_bot_id="chief", target_bot_id="ops", text="5th concurrent")
    assert fan.value.status == 429 and fan.value.code == "fan_out_limit"

    # 6. Reactive wake depth cap of 3: first 3 settle + wake; 4th settles with wake_skipped="depth" and no 4th wake
    for idx, eid in enumerate(eids):
        bot = ("systems_principal", "coder", "researcher", "reviewer")[idx]
        _settle_bot_exchange(rt, eid=eid, src="chief", dst=bot, result={"ok": True, "content": f"done {idx}"})

    assert len(rt.coordinator.submissions) == 3
    reply_cards = [
        m for m in rt.store.list_messages(MAIN_CHAT_SESSION_ID)
        if (m.get("metadata") or {}).get("kind") == "peer_reply"
    ]
    assert len(reply_cards) == 4
    assert reply_cards[3]["metadata"].get("wake_skipped") == "depth"

    # Now that earlier exchanges settled, fan-out has room again
    fifth = send_async_bot_message(rt, source_bot_id="chief", target_bot_id="ops", text="now allowed")
    assert fifth["ok"] is True


@pytest.mark.asyncio
async def test_webhook_routine_wake_chain_propagation_and_event_wake(tmp_path: Path) -> None:
    rt = _make_runtime(tmp_path)
    routine = rt.routines.save_routine(
        bot_id="chief",
        name="CI Failure Triage",
        instruction="Investigate CI failure and delegate to coder.",
        trigger_type="webhook",
        deliver_to="main_chat",
    )
    secret_token = routine.webhook_token
    assert secret_token

    app = web.Application()
    register_grokbot_routes(
        app,
        grokbot_team={
            "routines": rt.routines,
            "bot_exchanges": rt.bot_exchanges,
            "roster": rt.bot_roster,
            "agent_runtime": rt,
            "trigger_routine_webhook": lambda rid, tok, payload, raw_body=b"", signature="": trigger_routine_webhook(
                rt, rid, tok, payload, raw_body=raw_body, signature=signature
            ),
            "send_async_bot_message": lambda **kw: send_async_bot_message(rt, **kw),
        },
        global_bus=rt.global_bus,
        governor=rt.governor,
    )

    async with TestClient(TestServer(app)) as client:
        # Invalid token -> 401 and no wake card
        bad = await client.post(
            f"/v1/routines/{routine.routine_id}/webhook",
            headers={"X-Routine-Token": "wrong-token"},
            json={"build": 42},
        )
        assert bad.status == 401
        assert len(rt.store.list_messages(MAIN_CHAT_SESSION_ID)) == 0

        # Valid webhook -> 200, emits routine_wake card, wakes dispatcher, does not leak token
        good = await client.post(
            f"/v1/routines/{routine.routine_id}/webhook",
            headers={"X-Routine-Token": secret_token},
            json={"build": 42, "token": "should-not-leak"},
        )
        assert good.status == 200
        body_text = await good.text()
        assert secret_token not in body_text
        body = await good.json()
        chain_id = body["chain_id"]
        assert chain_id.startswith(f"wake_{routine.routine_id}_")

    # Verify routine_wake card and dispatcher submit
    wake_cards = [
        m for m in rt.store.list_messages(MAIN_CHAT_SESSION_ID)
        if (m.get("metadata") or {}).get("kind") == "routine_wake"
    ]
    assert len(wake_cards) == 1
    assert wake_cards[0]["content"] == "Webhook · CI Failure Triage"
    assert wake_cards[0]["metadata"]["source"] == "coordination_stream"
    assert wake_cards[0]["metadata"]["trigger_type"] == "webhook"
    assert wake_cards[0]["metadata"]["chain_id"] == chain_id
    assert "should-not-leak" not in wake_cards[0]["metadata"]["preview"]
    assert len(rt.coordinator.submissions) == 1
    assert rt.coordinator.submissions[0]["multitask_strategy"] == "enqueue"
    assert rt.coordinator.submissions[0]["system_wake"] is True

    # Subsequent peer message from coordinator inherits the webhook chain_id automatically
    hop1 = send_async_bot_message(rt, source_bot_id="chief", target_bot_id="coder", text="Fix build 42")
    assert hop1["exchange"]["chain_id"] == chain_id

    # Child subagent peer hop inherits chain_id via invoke_subagent_message_bot
    child_aid = hop1["agent_id"]
    hop2 = invoke_subagent_message_bot(
        rt,
        role="coder",
        child_id=child_aid,
        args={"target_bot_id": "reviewer", "text": "Review build 42 fix"},
    )
    assert hop2["exchange"]["chain_id"] == chain_id

    # Duplicate webhook delivery with same chain_id does not duplicate wake card
    trigger_routine_webhook(rt, routine.routine_id, secret_token, {"build": 42}, chain_id=chain_id)
    wake_cards_after = [
        m for m in rt.store.list_messages(MAIN_CHAT_SESSION_ID)
        if (m.get("metadata") or {}).get("kind") == "routine_wake"
    ]
    assert len(wake_cards_after) == 1

    # Event routine emits routine_wake card with trigger_type="event"
    ev_routine = rt.routines.save_routine(
        bot_id="systems_principal",
        name="GitHub PR Alert",
        instruction="Check incoming PR event.",
        trigger_type="event",
        event_source="github",
        deliver_to="bot_dm",
    )
    ev_res = activate_event_routines(rt, "github", event_type="pull_request.opened", payload={"pr": 99})
    assert len(ev_res["triggered"]) == 1
    ev_cards = [
        m for m in rt.store.list_messages(MAIN_CHAT_SESSION_ID)
        if (m.get("metadata") or {}).get("trigger_type") == "event"
    ]
    assert len(ev_cards) == 1
    assert ev_cards[0]["content"] == "Event · GitHub PR Alert"
    assert ev_cards[0]["metadata"]["chain_id"].startswith(f"wake_{ev_routine.routine_id}_")


def test_d1_reply_card_is_persisted_before_idle_coordinator_turn_starts(tmp_path: Path) -> None:
    import threading
    from jaeger_gateway.coordinator import RunCoordinator
    from jaeger_gateway.stream import SessionEventHub

    rt = _make_runtime(tmp_path)
    hub = SessionEventHub()
    saw_card: list[bool] = []
    started = threading.Event()

    def execute(session_id: str, prompt: str, _gen: int, _hub: Any, _images: Any = None) -> dict[str, Any]:
        rows = rt.store.list_messages(session_id)
        saw_card.append(any((m.get("metadata") or {}).get("kind") == "peer_reply" for m in rows))
        started.set()
        return {"ok": True, "content": "continued"}

    coord = RunCoordinator(store=rt.store, hub=hub, executor=execute)
    rt.coordinator = coord
    rt.reactive_wake = ReactiveWakeCoordinator(rt, debounce_s=0.01)
    try:
        res = send_async_bot_message(
            rt, source_bot_id="chief", target_bot_id="systems_principal", text="check order", priority=True
        )
        _settle_bot_exchange(
            rt,
            eid=res["exchange"]["exchange_id"],
            src="chief",
            dst="systems_principal",
            result={"ok": True, "content": "ordered"},
        )
        assert started.wait(5.0), "idle coordinator did not start the reply wake"
        assert saw_card == [True]
        rows = rt.store.list_messages(MAIN_CHAT_SESSION_ID)
        cards = [m for m in rows if (m.get("metadata") or {}).get("kind") == "peer_reply"]
        assert len(cards) == 1
    finally:
        coord.close()


def test_d2_chief_webhook_runs_once_via_coordinator_and_specialist_main_chat_does_not_wake_chief(
    tmp_path: Path,
) -> None:
    rt = _make_runtime(tmp_path)
    chief = rt.routines.save_routine(
        bot_id="chief",
        name="Chief webhook",
        instruction="Dispatch the next step.",
        trigger_type="webhook",
        deliver_to="main_chat",
    )
    out = trigger_routine_webhook(rt, chief.routine_id, chief.webhook_token, {"n": 1})
    assert out["ok"] is True
    assert out.get("dispatched_via") == "coordinator"
    assert len(rt.coordinator.submissions) == 1
    assert rt.coordinator.submissions[0]["multitask_strategy"] == "enqueue"
    assert rt.coordinator.submissions[0]["system_wake"] is True
    assert rt.subagents.spawned == []

    # Duplicate delivery of the same chain must not spawn a subagent either.
    dup = trigger_routine_webhook(
        rt, chief.routine_id, chief.webhook_token, {"n": 1}, chain_id=out["chain_id"]
    )
    assert dup.get("dispatched_via") == "coordinator"
    assert len(rt.coordinator.submissions) == 1
    assert rt.subagents.spawned == []

    specialist = rt.routines.save_routine(
        bot_id="systems_principal",
        name="Specialist main chat",
        instruction="Summarize the build.",
        trigger_type="webhook",
        deliver_to="main_chat",
    )
    spec = trigger_routine_webhook(rt, specialist.routine_id, specialist.webhook_token, {"n": 2})
    assert spec["ok"] is True
    assert spec.get("dispatched_via") != "coordinator"
    assert len(rt.coordinator.submissions) == 1
    assert len(rt.subagents.spawned) == 1
    assert rt.subagents.spawned[0]["role"] == "systems_principal"
    cards = [
        m for m in rt.store.list_messages(MAIN_CHAT_SESSION_ID)
        if (m.get("metadata") or {}).get("kind") == "routine_wake"
    ]
    assert len(cards) == 2


@pytest.mark.asyncio
async def test_d3_session_list_canonical_id_follows_recreated_bot(tmp_path: Path) -> None:
    from jaeger_gateway.routes_helpers import BOT_ROSTER_KEY

    store = GatewayStore(tmp_path / "sessions.sqlite3")
    store.main_chat_session()
    roster = _StubRoster([_StubBot("systems_principal", "Systems Principal", created_at=1_700_000_000.0)])
    rt = SimpleNamespace(store=store, bot_roster=roster)
    ensure_bot_dm_session(rt, "systems_principal")
    legacy_id = "sess_phone_home_systems_principal"
    store.create_session(session_id=legacy_id, title="Legacy Home", metadata={"bot_id": "systems_principal"})

    recreated = 1_700_500_000.0
    roster._bots["systems_principal"] = _StubBot("systems_principal", "Systems Principal", created_at=recreated)
    expected = f"sess_bot_systems_principal_{int(recreated * 1_000_000)}"

    app = web.Application()

    @web.middleware
    async def auth_mw(request: web.Request, handler: Any) -> web.StreamResponse:
        request[ACTOR_KEY] = "owner:local"
        request[SCOPES_KEY] = frozenset({"*"})
        return await handler(request)

    app.middlewares.append(auth_mw)
    app[BOT_ROSTER_KEY] = roster
    register_nexus_v1_routes(app, store=store, bot_roster=roster)
    register_session_routes(app, store=store, coordinator=None, hub=_RecordingHub())

    async with TestClient(TestServer(app)) as client:
        opened = await client.post(
            "/v1/sessions/with-agent",
            json={"agent_id": "systems_principal", "persistent": True, "canonical": True},
        )
        assert opened.status == 200
        opened_id = (await opened.json())["session"]["session_id"]
        assert opened_id == expected
        listed = await client.get("/v1/sessions?archived=include")
        assert listed.status == 200
        rows = {s["session_id"]: s for s in (await listed.json())["sessions"]}
        assert rows[legacy_id]["canonical_session_id"] == opened_id


def test_d4_duplicate_replying_to_wakes_coordinator_once(tmp_path: Path) -> None:
    rt = _make_runtime(tmp_path)
    first = send_async_bot_message(rt, source_bot_id="chief", target_bot_id="coder", text="original ask")
    ask = first["exchange"]["exchange_id"]
    _settle_bot_exchange(rt, eid=ask, src="chief", dst="coder", result={"ok": True, "content": "done"})
    assert len(rt.coordinator.submissions) == 1

    second = rt.bot_exchanges.enqueue(
        source_bot_id="chief",
        target_bot_id="reviewer",
        text="follow up one",
        reply_to_exchange_id=ask,
        origin_session=MAIN_CHAT_SESSION_ID,
    )
    third = rt.bot_exchanges.enqueue(
        source_bot_id="chief",
        target_bot_id="researcher",
        text="follow up two",
        reply_to_exchange_id=ask,
        origin_session=MAIN_CHAT_SESSION_ID,
    )
    _settle_bot_exchange(rt, eid=second["exchange_id"], src="chief", dst="reviewer", result={"ok": True, "content": "a"})
    _settle_bot_exchange(rt, eid=third["exchange_id"], src="chief", dst="researcher", result={"ok": True, "content": "b"})

    replies = [
        m for m in rt.store.list_messages(MAIN_CHAT_SESSION_ID)
        if (m.get("metadata") or {}).get("kind") == "peer_reply"
    ]
    assert len(replies) == 3
    # The original ask woke once; the two later exchanges share replying_to and add only one more wake.
    assert len(rt.coordinator.submissions) == 2
def test_d5_concurrent_replies_at_depth_two_mark_refused_card_and_rollback_on_submit_error(
    tmp_path: Path,
) -> None:
    import threading

    rt = _make_runtime(tmp_path)
    # Use 2 sequential wakes so depth reaches 2 (cap is 3).
    for idx in range(2):
        ask = send_async_bot_message(
            rt, source_bot_id="chief", target_bot_id="coder", text=f"seed {idx}",
        )
        _settle_bot_exchange(
            rt,
            eid=ask["exchange"]["exchange_id"],
            src="chief",
            dst="coder",
            result={"ok": True, "content": f"ok {idx}"},
        )
    assert len(rt.coordinator.submissions) == 2

    # Two concurrent settlements racing for the 3rd (final) wake slot.
    ex_a = send_async_bot_message(rt, source_bot_id="chief", target_bot_id="reviewer", text="race a")
    ex_b = send_async_bot_message(rt, source_bot_id="chief", target_bot_id="qa", text="race b")
    barrier = threading.Barrier(2)
    results: list[dict[str, Any]] = []
    lock = threading.Lock()

    def _run_settle(eid: str, dst: str) -> None:
        barrier.wait(timeout=5.0)
        out = _settle_bot_exchange(
            rt, eid=eid, src="chief", dst=dst, result={"ok": True, "content": f"reply {dst}"},
        )
        with lock:
            results.append(out)

    t1 = threading.Thread(target=_run_settle, args=(ex_a["exchange"]["exchange_id"], "reviewer"))
    t2 = threading.Thread(target=_run_settle, args=(ex_b["exchange"]["exchange_id"], "qa"))
    t1.start()
    t2.start()
    t1.join(timeout=5.0)
    t2.join(timeout=5.0)

    assert len(rt.coordinator.submissions) == 3
    cards = [
        m for m in rt.store.list_messages(MAIN_CHAT_SESSION_ID)
        if (m.get("metadata") or {}).get("kind") == "peer_reply"
    ]
    race_eids = {ex_a["exchange"]["exchange_id"], ex_b["exchange"]["exchange_id"]}
    race_cards = [c for c in cards if (c.get("metadata") or {}).get("ask_id") in race_eids]
    assert len(race_cards) == 2
    skipped_cards = [c for c in race_cards if (c.get("metadata") or {}).get("wake_skipped") == "depth"]
    assert len(skipped_cards) == 1

    # Verify rollback on coordinator.submit error releases reserved depth + dedup keys.
    rt2 = _make_runtime(tmp_path / "rollback")
    class _FlakyCoordinator:
        def __init__(self) -> None:
            self.calls = 0
            self.submissions: list[dict[str, Any]] = []

        def submit(self, session_id: str, prompt: str, **kwargs: Any) -> dict[str, Any]:
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("transient submit error")
            self.submissions.append({"session_id": session_id, "prompt": prompt, **kwargs})
            return {"ok": True}

    rt2.coordinator = _FlakyCoordinator()
    rt2.reactive_wake = ReactiveWakeCoordinator(rt2, debounce_s=0.01)
    ex_fail = send_async_bot_message(rt2, source_bot_id="chief", target_bot_id="coder", text="flaky")
    _settle_bot_exchange(
        rt2,
        eid=ex_fail["exchange"]["exchange_id"],
        src="chief",
        dst="coder",
        result={"ok": True, "content": "first"},
    )
    assert rt2.reactive_wake._depths.get(MAIN_CHAT_SESSION_ID, 0) == 0
    ex_ok = send_async_bot_message(rt2, source_bot_id="chief", target_bot_id="coder", text="retry")
    _settle_bot_exchange(
        rt2,
        eid=ex_ok["exchange"]["exchange_id"],
        src="chief",
        dst="coder",
        result={"ok": True, "content": "second"},
    )
    assert len(rt2.coordinator.submissions) == 1
    assert rt2.reactive_wake._depths.get(MAIN_CHAT_SESSION_ID, 0) == 1


def test_d6_chief_coordinator_routine_settles_last_status_on_success_and_failure(
    tmp_path: Path,
) -> None:
    import threading
    import time
    from jaeger_gateway.coordinator import RunCoordinator
    from jaeger_gateway.stream import SessionEventHub

    rt = _make_runtime(tmp_path)
    hub = SessionEventHub()
    done_ok = threading.Event()
    done_fail = threading.Event()
    mode = {"fail": False}

    def runner(session_id: str, prompt: str, _gen: int, _hub: Any, _images: Any = None) -> dict[str, Any]:
        if mode["fail"]:
            done_fail.set()
            raise RuntimeError("boom in chief turn")
        done_ok.set()
        return {"ok": True, "content": "handled by chief"}

    coord = RunCoordinator(store=rt.store, hub=hub, executor=runner)
    rt.coordinator = coord
    rt.reactive_wake = ReactiveWakeCoordinator(rt, debounce_s=0.01)
    try:
        chief = rt.routines.save_routine(
            bot_id="chief",
            name="Chief webhook status",
            instruction="Handle event.",
            trigger_type="webhook",
            deliver_to="main_chat",
        )
        out_ok = trigger_routine_webhook(rt, chief.routine_id, chief.webhook_token, {"run": 1})
        assert out_ok["ok"] is True
        assert out_ok.get("dispatched_via") == "coordinator"
        assert done_ok.wait(5.0), "chief coordinator turn did not run"
        # Wait for the future callback to settle RoutineStore.
        deadline = time.time() + 5.0
        while time.time() < deadline:
            cur = rt.routines.get(chief.routine_id)
            if cur is not None and cur.last_status != "running":
                break
            time.sleep(0.02)
        assert rt.routines.get(chief.routine_id).last_status == "completed"

        mode["fail"] = True
        out_fail = trigger_routine_webhook(rt, chief.routine_id, chief.webhook_token, {"run": 2})
        assert out_fail["ok"] is True
        assert out_fail.get("dispatched_via") == "coordinator"
        assert done_fail.wait(5.0), "failing chief coordinator turn did not run"
        deadline = time.time() + 5.0
        while time.time() < deadline:
            cur = rt.routines.get(chief.routine_id)
            if cur is not None and cur.last_status != "running":
                break
            time.sleep(0.02)
        assert rt.routines.get(chief.routine_id).last_status == "failed"
    finally:
        coord.close()


def test_routine_wake_live_payload_includes_routine_name_and_content(tmp_path) -> None:
    from jaeger_gateway.runtime_modules.coordination_stream import emit_routine_wake
    rt = _make_runtime(tmp_path)
    hub_events: list[tuple[str, str, dict]] = []
    bus_events: list[tuple[str, dict]] = []

    class _Hub:
        def publish(self, sid: str, event: str, payload: dict) -> None:
            hub_events.append((sid, event, payload))

    class _Bus:
        def publish(self, event: str, payload: dict) -> None:
            bus_events.append((event, payload))

    rt.hub = _Hub()
    rt.global_bus = _Bus()

    class _Routine:
        routine_id = "rt_live_name"
        name = "CI Failure Triage"
        bot_id = "chief"
        instruction = "Check CI status"

    out = emit_routine_wake(
        rt,
        _Routine(),
        trigger_type="webhook",
        chain_id="chain_live_name",
        trigger_payload={"repo": "JaegerAI"},
    )
    assert out["message_id"] is not None
    assert hub_events and hub_events[-1][1] == "coordination.stream"
    payload = hub_events[-1][2]
    assert payload["content"] == "Webhook · CI Failure Triage"
    assert payload["metadata"]["routine_name"] == "CI Failure Triage"
    assert bus_events and bus_events[-1][0] == "coordination.stream"
    assert bus_events[-1][1]["content"] == "Webhook · CI Failure Triage"
    assert bus_events[-1][1]["metadata"]["routine_name"] == "CI Failure Triage"
