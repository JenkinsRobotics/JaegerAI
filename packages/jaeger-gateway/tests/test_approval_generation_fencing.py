"""Concurrency and generation-fencing regression tests for F-3."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway import (
    GatewayStore,
    RunCoordinator,
    SessionEventHub,
    create_gateway_app,
)
from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.canonical_ws_authority import CallerContext, CanonicalRpcAuthority
from jaeger_gateway.contracts.base import ContractValidationError
from jaeger_gateway.global_events import GlobalEventBus
from jaeger_gateway.runtime_modules.approval_coordinator import (
    _LiveApproval,
    approval_problem,
    notify_approval_resolved,
)


def _make_runtime(tmp_path: Path):
    store = GatewayStore(tmp_path / "gw.sqlite3")
    hub = SessionEventHub()
    bus = GlobalEventBus()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *a, **k: {"content": "ok"})
    rt = SimpleNamespace(
        store=store,
        hub=hub,
        global_bus=bus,
        coordinator=coordinator,
        _approval_waiters_lock=threading.Lock(),
        _approval_waiters={},
        _approval_proposals={},
        governor=SimpleNamespace(snapshot=dict),
        permission_rules=SimpleNamespace(
            match_block=lambda *a, **kw: None,
            add_session_rule=lambda **kw: None,
            add_rule=lambda **kw: None,
        ),
        authorized_grants=SimpleNamespace(record_approval_pattern=lambda *a, **kw: None),
    )
    return rt, store, hub, bus, coordinator


def test_store_resolve_approval_enforces_expected_generation(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gw.sqlite3")
    sid = store.create_session(title="GenFence")["session_id"]
    apr = store.create_approval(sid, "shell", "Run build?", execution_generation=2)
    aid = apr["approval_id"]

    # Wrong expected_generation must refuse to commit inside BEGIN IMMEDIATE
    assert store.resolve_approval(aid, decision="approve", expected_generation=1) is None
    still_pending = store.get_approval(aid)
    assert still_pending is not None and still_pending["status"] == "pending"

    # Matching expected_generation succeeds
    resolved = store.resolve_approval(aid, decision="approve", expected_generation=2)
    assert resolved is not None and resolved["status"] == "approved"


def test_ws_approval_generation_fencing_prevents_expired_but_committed_race(tmp_path: Path) -> None:
    """Reproduces the F-3 TOCTOU race between approval_problem() and store.resolve_approval().

    Before F-3: hub.open_generation(sid) runs between approval_problem() and store.resolve_approval(),
    causing SQLite & WS to commit 'approved' while notify_approval_resolved flips the waiter and
    event bus to 'denied'.
    After F-3: hub.generation_lock(sid) serializes open_generation() against guard+resolve+notify,
    so the outcome is strictly consistent (either cleanly approved under gen 1 before gen 2 opens,
    or cleanly rejected without committing).
    """
    rt, store, hub, bus, coordinator = _make_runtime(tmp_path)
    try:
        sid = store.create_session(title="RaceWS")["session_id"]
        gen1 = hub.open_generation(sid, request_id="req_1")
        apr = store.create_approval(sid, "shell", "Run build?", execution_generation=gen1)
        aid = apr["approval_id"]

        ev = threading.Event()
        holder: list[str] = []
        pending = _LiveApproval(
            tool="shell",
            arguments={"command": "echo hi"},
            session=sid,
            generation=gen1,
            deadline=time.monotonic() + 30.0,
            once_only=False,
            mailbox=None,
            bot_id="",
        )
        with rt._approval_waiters_lock:
            rt._approval_waiters[aid] = (ev, holder)
            rt._approval_proposals[aid] = pending

        gen_thread_started = threading.Event()
        gen_thread_done = threading.Event()

        def advance_generation() -> None:
            gen_thread_started.set()
            hub.open_generation(sid, request_id="req_2")
            gen_thread_done.set()

        t_gen = threading.Thread(target=advance_generation, daemon=True)

        def racing_guard(row, decision):
            problem = approval_problem(rt, row, decision)
            # Trigger concurrent generation advance right after approval_problem() succeeds.
            if problem is None and not t_gen.is_alive() and not gen_thread_done.is_set():
                t_gen.start()
                gen_thread_started.wait(timeout=2.0)
                # Give unfixed open_generation() time to race ahead before store.resolve_approval().
                time.sleep(0.05)
            return problem

        auth = CanonicalRpcAuthority(
            store=store,
            coordinator=coordinator,
            hub=hub,
            approval_guard=racing_guard,
            on_approval_resolved=lambda a, d, s="": notify_approval_resolved(rt, a, d, s),
        )

        res = auth.dispatch(
            "request.respond",
            {
                "prompt_id": aid,
                "session_id": sid,
                "execution_generation": gen1,
                "payload": {"decision": "approve"},
            },
            subscribe=lambda _s, _seq: None,
            caller=CallerContext(actor="owner", scopes=frozenset({"*"}), is_owner_local=True),
        )
        t_gen.join(timeout=2.0)
        assert gen_thread_done.is_set()

        db_row = store.get_approval(aid)
        assert db_row is not None
        decisions_on_bus = [
            e["payload"]["decision"]
            for e in bus.recent(after_seq=0, limit=20)
            if e["event"] == "approval.resolved" and e["payload"].get("approval_id") == aid
        ]

        if res.get("ok"):
            # If WS reported approved, SQLite, waiter, and all approval.resolved events MUST agree.
            assert res["status"] == "approved"
            assert db_row["status"] == "approved"
            assert holder == ["approved"], f"Contradiction: WS approved but waiter got {holder}"
            assert decisions_on_bus and all(d == "approved" for d in decisions_on_bus), (
                f"Contradictory bus decisions: {decisions_on_bus}"
            )
        else:
            # If rejected, SQLite must NOT have committed 'approved'.
            assert db_row["status"] != "approved"
            assert holder != ["approved"]
    finally:
        coordinator.close()


@pytest.mark.asyncio
async def test_http_approval_requires_execution_generation_and_matches_notify(tmp_path: Path) -> None:
    rt, store, hub, bus, coordinator = _make_runtime(tmp_path)
    try:
        sid = store.create_session(title="RaceHTTP")["session_id"]
        gen1 = hub.open_generation(sid, request_id="req_1")
        apr = store.create_approval(sid, "shell", "Run build?", execution_generation=gen1)
        aid = apr["approval_id"]

        ev = threading.Event()
        holder: list[str] = []
        pending = _LiveApproval(
            tool="shell",
            arguments={"command": "echo hi"},
            session=sid,
            generation=gen1,
            deadline=time.monotonic() + 30.0,
            once_only=False,
            mailbox=None,
            bot_id="",
        )
        with rt._approval_waiters_lock:
            rt._approval_waiters[aid] = (ev, holder)
            rt._approval_proposals[aid] = pending

        gen_thread_started = threading.Event()
        gen_thread_done = threading.Event()

        def advance_generation() -> None:
            gen_thread_started.set()
            hub.open_generation(sid, request_id="req_2")
            gen_thread_done.set()

        t_gen = threading.Thread(target=advance_generation, daemon=True)

        def racing_guard(row, decision):
            problem = approval_problem(rt, row, decision)
            if problem is None and not t_gen.is_alive() and not gen_thread_done.is_set():
                t_gen.start()
                gen_thread_started.wait(timeout=2.0)
                time.sleep(0.05)
            return problem

        app = create_gateway_app(
            store=store,
            coordinator=coordinator,
            hub=hub,
            global_bus=bus,
            auth=GatewayAuthPolicy(allow_loopback_unauthenticated=True),
            approval_guard=racing_guard,
            on_approval_resolved=lambda a, d, s="": notify_approval_resolved(rt, a, d, s),
        )
        async with TestClient(TestServer(app)) as client:
            # Missing execution_generation on non-schedule approval must be rejected with 400
            r_missing = await client.post(f"/v1/approvals/{aid}/resolve", json={"decision": "approve"})
            assert r_missing.status == 400
            assert (await r_missing.json())["error"] == "execution_generation is required"

            for invalid_gen in (0, -1, True, False, "1", 1.0, None):
                r_invalid = await client.post(
                    f"/v1/approvals/{aid}/resolve",
                    json={"decision": "approve", "execution_generation": invalid_gen},
                )
                assert r_invalid.status == 400, invalid_gen
                assert (await r_invalid.json())["error"] == "execution_generation must be an integer ≥ 1", invalid_gen
                unchanged = store.get_approval(aid)
                assert unchanged is not None and unchanged["status"] == "pending"

            # Valid execution_generation racing against open_generation() must remain consistent
            r_ok = await client.post(
                f"/v1/approvals/{aid}/resolve",
                json={"decision": "approve", "execution_generation": gen1},
            )
            body = await r_ok.json()

        t_gen.join(timeout=2.0)
        assert gen_thread_done.is_set()
        db_row = store.get_approval(aid)
        assert db_row is not None
        if r_ok.status == 200:
            assert body["ok"] is True
            assert body["approval"]["status"] == "approved"
            assert db_row["status"] == "approved"
            assert holder == ["approved"], f"Contradiction: HTTP approved but waiter got {holder}"
        else:
            assert db_row["status"] != "approved"
    finally:
        coordinator.close()


def test_store_rejects_direct_approve_after_hub_generation_advances(tmp_path: Path) -> None:
    _, store, hub, _, coordinator = _make_runtime(tmp_path)
    try:
        sid = store.create_session(title="LiveGenFence")["session_id"]
        assert hub.open_generation(sid, request_id="req_1") == 1
        aid = store.create_approval(sid, "shell", "Run build?", execution_generation=1)["approval_id"]
        deny_id = store.create_approval(sid, "shell", "Run other?", execution_generation=1)["approval_id"]
        schedule_id = store.create_approval(
            sid,
            "schedule-proposal",
            json.dumps({"prompt": "Run scheduled task", "due_at": time.time() + 60}),
            execution_generation=1,
        )["approval_id"]

        assert hub.open_generation(sid, request_id="req_2") == 2
        assert store.resolve_approval(aid, decision="approve", expected_generation=1) is None
        stale = store.get_approval(aid)
        assert stale is not None and stale["status"] == "pending"

        denied = store.resolve_approval(deny_id, decision="deny")
        assert denied is not None and denied["status"] == "denied"
        scheduled = store.resolve_approval(schedule_id, decision="approve", allow_schedule_approval=True)
        assert scheduled is not None and scheduled["status"] == "approved"

        current_id = store.create_approval(sid, "shell", "Run current?", execution_generation=2)["approval_id"]
        current = store.resolve_approval(current_id, decision="approve", expected_generation=2)
        assert current is not None and current["status"] == "approved"
    finally:
        coordinator.close()


def test_ws_execution_generation_requires_strict_positive_int(tmp_path: Path) -> None:
    _, store, hub, _, coordinator = _make_runtime(tmp_path)
    try:
        sid = store.create_session(title="StrictWS")["session_id"]
        assert hub.open_generation(sid, request_id="req_1") == 1
        aid = store.create_approval(sid, "shell", "Run build?", execution_generation=1)["approval_id"]
        auth = CanonicalRpcAuthority(store=store, coordinator=coordinator, hub=hub)
        caller = CallerContext(actor="owner", scopes=frozenset({"*"}), is_owner_local=True)
        params = {"prompt_id": aid, "session_id": sid, "payload": {"decision": "approve"}}
        missing = object()

        for invalid in ("1", 1.0, True, False, None, missing, 0, -1):
            payload = dict(params)
            if invalid is not missing:
                payload["execution_generation"] = invalid
            with pytest.raises(ContractValidationError) as exc_info:
                auth.dispatch("request.respond", payload, subscribe=lambda _s, _seq: None, caller=caller)
            assert exc_info.value.code == 4001, invalid
            assert exc_info.value.field_path == "execution_generation", invalid
            row = store.get_approval(aid)
            assert row is not None and row["status"] == "pending"

        result = auth.dispatch(
            "request.respond",
            {**params, "execution_generation": 1},
            subscribe=lambda _s, _seq: None,
            caller=caller,
        )
        assert result["ok"] is True
        assert result["status"] == "approved"
        row = store.get_approval(aid)
        assert row is not None and row["status"] == "approved"
    finally:
        coordinator.close()
