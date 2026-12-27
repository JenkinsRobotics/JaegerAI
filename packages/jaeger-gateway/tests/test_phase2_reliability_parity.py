"""Deterministic Phase 2 Reliability & Parity regression tests (R2-01, R2-02, R2-03, R2-06)."""

from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from jaeger_gateway import SessionEventHub
from jaeger_gateway.compat.hermes.phone_protocol import phone_params, phone_result, strict_hermes_result
from jaeger_gateway.coordinator import RunCoordinator
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.runtime_modules.group_turn_runner import GroupMemberProfile, execute_group_turn
from jaeger_gateway.runtime_modules.reactive_wake_coordinator import ReactiveWakeCoordinator
from jaeger_gateway.store import GatewayStore


def test_archive_home_and_submit_are_fenced_no_message_in_archived_session(tmp_path: Path) -> None:
    """R2-01: Concurrent archive-home and submit either archives cleanly (rejecting late send) or refuses archive when busy."""
    store = GatewayStore(tmp_path / "gateway.db")
    hub = SessionEventHub()
    gate = threading.Event()

    def _exec(sid, prompt, gen, _hub):
        gate.wait(5.0)
        return {"ok": True, "content": f"reply:{prompt}"}

    coord = RunCoordinator(store=store, hub=hub, executor=_exec)
    try:
        old = store.main_chat_session()["session_id"]
        store.append_message(old, "user", "before archive")

        # 1. If a turn is admitted first, archive_home must refuse with busy.
        rid, fut = coord.submit(old, "in-flight prompt")
        with pytest.raises(ValueError, match="busy"):
            coord.archive_home(old)
        gate.set()
        assert fut.result(timeout=5.0)["ok"] is True

        # Wait briefly for worker loop to mark session idle.
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and coord.queue_state(old)["active"]:
            time.sleep(0.02)

        # 2. Once idle, archive_home succeeds and subsequent submit to archived session is rejected.
        created = coord.archive_home(old)
        new_sid = created["session_id"]
        assert new_sid != old
        with pytest.raises(ValueError, match="archived"):
            coord.submit(old, "late racing send")
        # Archived session history must NOT contain the rejected late send.
        assert all("late racing send" not in str(m.get("content") or "") for m in store.list_messages(old))
        # Replacement home accepts sends cleanly.
        _rid2, fut2 = coord.submit(new_sid, "fresh home prompt")
        assert fut2.result(timeout=5.0)["ok"] is True
    finally:
        gate.set()
        coord.close()


def test_phone_protocol_preserves_replay_epoch_and_signals_truncated_on_mismatch() -> None:
    """R2-02: Hermes reconnect replay_epoch is translated to authority_epoch and epoch mismatch sets truncated=True."""
    translated = phone_params(
        "session.events.since",
        {"session_id": "sess_1", "last_seen": 12, "replay_epoch": "7", "profile": "default"},
    )
    assert translated["after_seq"] == 12
    assert translated["authority_epoch"] == 7
    assert "replay_epoch" not in translated and "last_seen" not in translated

    stale_str = phone_params(
        "session.events.since",
        {"session_id": "sess_1", "replay_epoch": "old-boot-uuid"},
    )
    assert stale_str["authority_epoch"] == -1

    res = phone_result(
        "session.events.since",
        {
            "events": [],
            "latest_seq": 50,
            "truncated": False,
            "snapshot_required": True,
            "authority_epoch": 9,
            "open_requests": [],
        },
        hermes_wire=True,
    )
    strict = strict_hermes_result("session.events.since", res)
    assert strict["truncated"] is True
    assert strict["epoch"] == "9"
    assert strict["latest_seq"] == 50


def test_reactive_wake_durably_submits_during_active_turn_instead_of_steering_mailbox(tmp_path: Path) -> None:
    """R2-03: Reactive wake always submits durably with deterministic request_id even while a turn is active."""
    submitted: list[tuple[tuple, dict]] = []
    steer_mock = Mock(return_value={"steered": True})
    coord = SimpleNamespace(
        active_generation=lambda _sid: 3,
        steer=steer_mock,
        submit=lambda *a, **kw: (submitted.append((a, kw)), ("rwake_ok", None))[1],
    )
    rt = SimpleNamespace(
        coordinator=coord,
        governor=SimpleNamespace(snapshot=lambda: {"estop_active": False}),
        store=SimpleNamespace(dispatch_id="sess_home", get_session=lambda sid: {"session_id": sid, "status": "idle"}),
        subagents=SimpleNamespace(list_agents=lambda **_kw: []),
    )
    wake = ReactiveWakeCoordinator(rt, debounce_s=0.02)
    try:
        assert wake.on_assignment_wake(
            session_id="sess_home",
            summary_lines=["- @vale completed Gate 04 verification"],
            dedup_key="as_1234567890",
        )
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not submitted:
            time.sleep(0.02)
        assert len(submitted) == 1
        steer_mock.assert_not_called()
        args, kwargs = submitted[0]
        assert args[0] == "sess_home"
        assert kwargs["system_wake"] is True
        assert kwargs["multitask_strategy"] == "enqueue"
        assert str(kwargs["request_id"]).startswith("rwake_")
    finally:
        wake.close()


def test_group_turn_partial_reply_followed_by_local_model_required_does_not_duplicate_or_drop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R2-06: Partial persisted group reply survives a subsequent member hitting local_model_required."""
    from jaeger_gateway.runtime_modules import group_turn_runner as gtr

    rt = ModularGatewayRuntime(workspace=tmp_path / "ws", state_dir=tmp_path / "state")
    try:
        sid = rt.store.create_session(title="Group Test", metadata={"kind": "group", "group_id": "grp_1"})["session_id"]
        m1 = GroupMemberProfile(
            member_id="m1", display_name="Alpha", role="engineer",
            instructions="", model_override="", aliases=("alpha",), is_primary=True,
        )
        m2 = GroupMemberProfile(
            member_id="m2", display_name="Beta", role="auditor",
            instructions="", model_override="", aliases=("beta",), is_primary=False,
        )
        monkeypatch.setattr(gtr, "resolve_group_members", lambda *_a, **_kw: ([m1, m2], None))
        monkeypatch.setattr(gtr, "select_group_responders", lambda _p, members: list(members))

        def _fake_resolve(_rt, member, **_kw):
            if member.member_id == "m1":
                return SimpleNamespace(complete=lambda *_a, **_kw: {"content": "Alpha verified step 1.", "usage": {}}), "cloud:m1"
            return None, "local_model_required"

        monkeypatch.setattr(gtr, "_resolve_member_model", _fake_resolve)
        monkeypatch.setattr(gtr, "complete_model", lambda m, *_a, **_kw: m.complete())

        gen = rt.hub.open_generation(sid)
        out = execute_group_turn(rt, sid, "Check status", gen, rt.hub)
        assert out["ok"] is True
        assert out["group_messages_persisted"] is True
        assert len(out["group_replies"]) == 1
        assert out["group_replies"][0]["sender_id"] == "m1"
        saved = [m for m in rt.store.list_messages(sid) if m["role"] == "assistant"]
        assert len(saved) == 1
        assert saved[0]["content"] == "Alpha verified step 1."
    finally:
        rt.close()


@pytest.mark.parametrize("src,dst", [("alpha", "beta"), ("beta", "alpha")])
@pytest.mark.parametrize("path", ["alpha/exchanges", "alpha/exchanges/beta", "beta/exchanges/alpha"])
def test_j018_recreated_agent_history_filters_prior_generation(tmp_path, monkeypatch, src, dst, path):
    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer
    from jaeger_gateway import routes_grokbot as routes
    from jaeger_gateway.store import GatewayStore
    from jaeger_orchestration.roster import BotRoster
    from jaeger_orchestration.routines import BotExchangeStore

    roster = BotRoster(tmp_path, seed_specialists=False)
    for key in ("alpha", "beta"):
        roster.upsert(bot_id=key, name=key, specialty="review")
    rt = SimpleNamespace(
        bot_roster=roster,
        bot_exchanges=BotExchangeStore(tmp_path),
        store=GatewayStore(tmp_path / "sessions.db"),
        global_bus=SimpleNamespace(publish=lambda *_: None),
    )

    def send(text: str) -> str:
        return rt.bot_exchanges.enqueue(
            source_bot_id=src,
            target_bot_id=dst,
            text=text,
            agent_created_at=rt.bot_roster.get(dst).created_at,
        )["exchange_id"]

    early = send("old")
    rt.bot_exchanges.settle(early, status="completed", reply="old answer")
    late = send("pending")
    old_alpha = roster.get("alpha")
    assert roster.remove("alpha")
    new_alpha = roster.upsert(bot_id="alpha", name="Replacement", specialty="review")
    assert new_alpha.created_at > old_alpha.created_at
    fresh = send("fresh")
    rt.bot_exchanges.settle(fresh, status="completed", reply="current")
    rt.bot_exchanges.settle(late, status="completed", reply="late answer")
    rt.bot_exchanges = BotExchangeStore(tmp_path)
    monkeypatch.setattr(routes, "has_owner_access", lambda _: True)

    async def fetch():
        app = web.Application()
        app["runtime"] = rt
        routes.register_grokbot_routes(app, grokbot_team=vars(rt))
        async with TestClient(TestServer(app)) as client:
            resp = await client.get("/v1/bots/" + path)
            assert resp.status == 200
            return (await resp.json())["exchanges"]

    rows = asyncio.run(fetch())
    assert [(x["request_text"], x["reply_text"]) for x in rows] == [("fresh", "current")]


def test_j018_recreated_agent_dm_starts_fresh_session(tmp_path):
    from jaeger_gateway.runtime_modules.bot_dm_service import append_bot_dm_message, ensure_bot_dm_session
    from jaeger_gateway.store import GatewayStore
    from jaeger_orchestration.roster import BotRoster

    roster = BotRoster(tmp_path, seed_specialists=False)
    roster.upsert(bot_id="alpha", name="Alpha", specialty="review")
    rt = SimpleNamespace(
        bot_roster=roster,
        store=GatewayStore(tmp_path / "sessions.db"),
        global_bus=SimpleNamespace(publish=lambda *_: None),
    )
    old_sid = ensure_bot_dm_session(rt, "alpha")
    assert append_bot_dm_message(rt, "alpha", "user", "private old") is not None
    assert rt.store.list_messages(old_sid)
    assert roster.remove("alpha")
    roster.upsert(bot_id="alpha", name="Replacement", specialty="review")
    new_sid = ensure_bot_dm_session(rt, "alpha")
    assert new_sid != old_sid
    assert not rt.store.list_messages(new_sid)


def test_j018_project_room_membership_and_history_isolation(tmp_path):
    from jaeger_gateway.core_groups_store import CoreGroupStore, GroupRelayGuardError

    store = CoreGroupStore(tmp_path / "groups.sqlite3")
    grp = store.create_group(
        name="Project Room A",
        group_id="grp_proj_a",
        members=[{"member_id": "alpha", "display_name": "Alpha", "kind": "agent", "role": "member"}],
        metadata={"restrict_to_members": True},
    )
    store.append_message(grp["group_id"], sender_id="alpha", sender_kind="agent", content="Secret before beta joined")

    with pytest.raises(GroupRelayGuardError) as exc_read:
        store.list_messages(grp["group_id"], requester_member_id="beta")
    assert exc_read.value.code == "not_a_member"

    with pytest.raises(GroupRelayGuardError) as exc_post:
        store.append_message(grp["group_id"], sender_id="beta", sender_kind="agent", content="Unauthorized post")
    assert exc_post.value.code == "not_a_member"

    time.sleep(0.01)
    store.upsert_member(grp["group_id"], {"member_id": "beta", "display_name": "Beta", "kind": "agent", "role": "member"})
    store.append_message(grp["group_id"], sender_id="beta", sender_kind="agent", content="Visible after join")

    beta_msgs = store.list_messages(grp["group_id"], requester_member_id="beta", since_joined=True)
    assert [m["content"] for m in beta_msgs] == ["Visible after join"]
    alpha_msgs = store.list_messages(grp["group_id"], requester_member_id="alpha", since_joined=True)
    assert [m["content"] for m in alpha_msgs] == ["Secret before beta joined", "Visible after join"]
