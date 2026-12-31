"""Standalone tests for jaeger-gateway (auth, WAL store, single-fiber coordinator, fenced SSE, HTTP)."""

from __future__ import annotations
from typing import Any

import time
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import (
    GatewayAuthPolicy,
    GatewayStore,
    RequestConflictError,
    RunCoordinator,
    SessionEventHub,
    StaleWriterError,
    format_sse,
)
from jaeger_gateway.server import create_gateway_app


def test_boot_reconcile_claimed_jobs(tmp_path: Path) -> None:
    """Crash recovery: claimed jobs reconcile from persisted request outcomes;
    unresolved ones become interrupted for review without replaying tools."""
    import json

    db = tmp_path / "gw.sqlite"
    store = GatewayStore(db)
    sess = store.create_session(title="s")
    # Job A: its run request completed with a complete verdict -> done.
    job_a = store.create_scheduled_job(session_id=sess["session_id"], prompt="a", due_at=1.0)
    claim_a = store.claim_due_job(now=2.0)
    assert claim_a is not None and claim_a["job_id"] == job_a["job_id"]
    store.admit_request(sess["session_id"], "a", request_id=claim_a["run_id"])
    store.settle_request(claim_a["run_id"], "completed", {"ok": True, "verdict": "complete", "content": "A done"})
    # Job B: claimed but its request is still running (crash mid-run) -> interrupted.
    job_b = store.create_scheduled_job(session_id=sess["session_id"], prompt="b", due_at=1.0)
    claim_b = store.claim_due_job(now=2.0)
    assert claim_b is not None and claim_b["job_id"] == job_b["job_id"]
    store.admit_request(sess["session_id"], "b", request_id=claim_b["run_id"])
    # Job C: claimed, request row missing entirely -> interrupted.
    job_c = store.create_scheduled_job(session_id=sess["session_id"], prompt="c", due_at=1.0)
    claim_c = store.claim_due_job(now=2.0)
    assert claim_c is not None and claim_c["job_id"] == job_c["job_id"]
    # Job D: request completed but verdict was budget_exhausted -> failed, not done.
    job_d = store.create_scheduled_job(session_id=sess["session_id"], prompt="d", due_at=1.0)
    claim_d = store.claim_due_job(now=2.0)
    assert claim_d is not None and claim_d["job_id"] == job_d["job_id"]
    store.admit_request(sess["session_id"], "d", request_id=claim_d["run_id"])
    store.settle_request(claim_d["run_id"], "completed", {"ok": False, "verdict": "budget_exhausted"})

    reconciled = store.reconcile_claimed_jobs()
    assert sorted(reconciled) == sorted(
        [job_a["job_id"], job_b["job_id"], job_c["job_id"], job_d["job_id"]]
    )
    a = store.get_scheduled_job(job_a["job_id"])
    b = store.get_scheduled_job(job_b["job_id"])
    c = store.get_scheduled_job(job_c["job_id"])
    d = store.get_scheduled_job(job_d["job_id"])
    # Store contract: result is the raw result_json column; decode it.
    assert a["status"] == "done" and json.loads(a["result_json"])["verdict"] == "complete"
    assert b["status"] == "interrupted" and "restarted" in json.loads(b["result_json"])["error"]
    assert c["status"] == "interrupted"
    assert d["status"] == "failed" and json.loads(d["result_json"])["verdict"] == "budget_exhausted"
    # Stable IDs: job IDs unchanged, run IDs persist across reads.
    assert a["run_id"] == claim_a["run_id"] and b["run_id"] == claim_b["run_id"]
    assert c["run_id"] == claim_c["run_id"] and d["run_id"] == claim_d["run_id"]
    # Idempotent: nothing left claimed.
    assert store.reconcile_claimed_jobs() == []


def test_runtime_binds_tools_to_session_workspace(tmp_path: Path) -> None:
    import json

    from jaeger_gateway import ModularGatewayRuntime
    from jaeger_models import ReplayModel

    runtime_root = tmp_path / "runtime-root"
    task_workspace = tmp_path / "assigned-task"
    runtime_root.mkdir()
    task_workspace.mkdir()
    (runtime_root / "marker.txt").write_text("wrong workspace", encoding="utf-8")
    (task_workspace / "marker.txt").write_text("assigned workspace", encoding="utf-8")
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=runtime_root)
    try:
        rt._set_execution_mode("workspace_sandbox")
        session = rt.store.create_session(title="scoped", workspace=str(task_workspace))
        sid = session["session_id"]
        assert rt._workspace_for_session(sid) == task_workspace.resolve()
        scoped = rt._tools_for_workspace(task_workspace)
        assert scoped is not rt.tools
        assert scoped.execute("read_file", {"path": "marker.txt"}).output.endswith("assigned workspace")
        assert scoped.execute("write_file", {"path": "created.txt", "content": "inside"}).ok
        assert (task_workspace / "created.txt").read_text(encoding="utf-8") == "inside"
        assert not (runtime_root / "created.txt").exists()
        assert scoped.get_spec("pty_start") is not None
        started = scoped.execute("pty_start", {"command": "printf scoped-pty", "initial_wait_s": 0.1})
        assert started.ok, started.error
        pty_id = json.loads(started.output)["pty_id"]
        stopped = scoped.execute("pty_stop", {"pty_id": pty_id})
        assert stopped.ok, stopped.error
        assert "scoped-pty" in stopped.output

        rt.model = ReplayModel([
            {"content": "", "tool_calls": [{"id": "r1", "name": "read_file", "arguments": {"path": "marker.txt"}}]},
            {"content": "Read the assigned workspace."},
        ])
        generation = rt.hub.open_generation(sid, request_id="workspace-test")
        result = rt._execute_turn(sid, "Read marker.txt", generation, rt.hub)
        tool_messages = [m for m in result["messages"] if m.get("role") == "tool"]
        assert any("assigned workspace" in m.get("content", "") for m in tool_messages)
        assert str(task_workspace.resolve()) in rt._live_runtime_truth_block(task_workspace)
    finally:
        rt.close()


def test_reasoning_effort_scales_turn_budget(tmp_path: Path) -> None:
    from jaeger_gateway import ModularGatewayRuntime

    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path / "ws")
    try:
        expected = {
            "minimal": {"max_steps": 16, "extra_slices": 0, "max_tool_calls": 24, "max_read_stall": 6,
                        "max_mutating_calls_per_step": 2},
            "low": {"max_steps": 24, "extra_slices": 1, "max_tool_calls": 40, "max_read_stall": 8,
                    "max_mutating_calls_per_step": 4},
            "medium": {"max_steps": 64, "extra_slices": 3, "max_tool_calls": 120, "max_read_stall": 20,
                       "max_mutating_calls_per_step": 6},
            "high": {"max_steps": 80, "extra_slices": 4, "max_tool_calls": 180, "max_read_stall": 24,
                     "max_mutating_calls_per_step": 8},
        }
        for effort, profile in expected.items():
            rt.routing.update(reasoning_effort=effort)
            assert rt._turn_budget_profile() == profile
    finally:
        rt.close()


def test_scheduled_job_atomic_claim_and_reopen(tmp_path: Path) -> None:
    db = tmp_path / "gw.sqlite"
    store = GatewayStore(db)
    sess = store.main_chat_session()
    now = time.time()
    job = store.create_scheduled_job(
        session_id=sess["session_id"], prompt="one-shot task", due_at=now - 1, job_id="job_test1"
    )
    assert job["status"] == "pending" and job["job_id"] == "job_test1"

    # Two competing claims: exactly one wins, the other gets None.
    first = store.claim_due_job(now=now)
    second = store.claim_due_job(now=now)
    assert first is not None and first["job_id"] == "job_test1"
    assert first["status"] == "claimed" and first["run_id"]
    assert second is None

    # Not-yet-due job is not claimable.
    store.create_scheduled_job(
        session_id=sess["session_id"], prompt="future", due_at=now + 3600, job_id="job_future"
    )
    assert store.claim_due_job(now=now) is None

    # Settle, then reopen the store: result readable by stable job ID.
    settled = store.settle_scheduled_job("job_test1", status="done", result={"verdict": "complete"})
    assert settled["status"] == "done" and settled["run_id"] == first["run_id"]
    assert '"verdict": "complete"' in settled["result_json"]

    reopened = GatewayStore(db)
    again = reopened.get_scheduled_job("job_test1")
    assert again is not None and again["status"] == "done"
    assert again["run_id"] == first["run_id"]
    assert '"verdict": "complete"' in again["result_json"]
    # Claimed job can never be re-claimed after reopen.
    assert reopened.claim_due_job(now=now + 10) is None


def test_recurring_job_spawns_exactly_one_successor_on_complete(tmp_path: Path) -> None:
    """Fixed-delay recurrence: settling a claimed recurring fire as done with a
    complete verdict inserts exactly one pending successor at completion+interval
    in the same transaction, under the same stable series ID."""
    import json

    db = tmp_path / "gw_recur.sqlite"
    store = GatewayStore(db)
    sess = store.main_chat_session()
    job = store.create_scheduled_job(
        session_id=sess["session_id"], prompt="tick", due_at=100.0, job_id="job_r0",
        recurrence={"interval_s": 60.0, "series_id": "series_test"},
    )
    assert job["status"] == "pending"
    assert job["series_id"] == "series_test" and job["interval_s"] == 60.0
    assert job["fire_seq"] == 0 and job["predecessor_job_id"] is None
    meta = json.loads(job["metadata_json"])
    assert meta["series_id"] == "series_test" and meta["fire_seq"] == 0

    claim = store.claim_due_job(now=200.0)
    assert claim is not None and claim["job_id"] == "job_r0" and claim["run_id"]
    settled = store.settle_scheduled_job("job_r0", status="done", result={"ok": True, "verdict": "complete"})
    assert settled["status"] == "done" and settled["run_id"] == claim["run_id"]
    # Completed fire record is immutable: stable job/run IDs, original due_at.
    assert settled["job_id"] == "job_r0" and settled["due_at"] == 100.0
    assert settled["completed_at"] is not None

    fires = store.list_series_jobs("series_test")
    assert len(fires) == 2
    succ = fires[1]
    assert succ["status"] == "pending" and succ["job_id"] != "job_r0"
    assert succ["series_id"] == "series_test" and succ["interval_s"] == 60.0
    assert succ["predecessor_job_id"] == "job_r0" and succ["fire_seq"] == 1
    # Fixed delay measured from completion, not from the original due time.
    assert succ["due_at"] == pytest.approx(settled["completed_at"] + 60.0)
    assert succ["prompt"] == "tick" and succ["session_id"] == sess["session_id"]
    succ_meta = json.loads(succ["metadata_json"])
    assert succ_meta["fire_seq"] == 1 and succ_meta["predecessor_job_id"] == "job_r0"

    # The successor is claimable once due, and chains the next fire.
    claim2 = store.claim_due_job(now=succ["due_at"] + 1.0)
    assert claim2 is not None and claim2["job_id"] == succ["job_id"]
    settled2 = store.settle_scheduled_job(succ["job_id"], status="done", result={"verdict": "complete"})
    fires = store.list_series_jobs("series_test")
    assert len(fires) == 3
    assert fires[2]["predecessor_job_id"] == succ["job_id"] and fires[2]["fire_seq"] == 2
    assert fires[2]["due_at"] == pytest.approx(settled2["completed_at"] + 60.0)
    # Re-settling an already-settled fire is a no-op and spawns nothing new.
    again = store.settle_scheduled_job("job_r0", status="done", result={"verdict": "complete"})
    assert again["status"] == "done"
    assert len(store.list_series_jobs("series_test")) == 3


def test_recurring_job_non_complete_outcomes_spawn_no_successor(tmp_path: Path) -> None:
    """Failed, cancelled, interrupted, E-Stop and uncertain runs must never
    spawn a successor; one-shot jobs never spawn anything."""
    store = GatewayStore(tmp_path / "gw_norecur.sqlite")
    sess = store.main_chat_session()
    cases = [
        ("job_f", "failed", {"ok": False, "verdict": "failed"}),
        ("job_c", "cancelled", {"ok": False, "verdict": "cancelled"}),
        ("job_i", "failed", {"ok": False, "verdict": "interrupted"}),
        ("job_e", "failed", {"ok": False, "verdict": "estop", "estop": True}),
        ("job_u", "done", {"ok": True}),  # uncertain: no verdict
        ("job_b", "done", {"ok": False, "verdict": "budget_exhausted"}),
    ]
    for jid, status, result in cases:
        store.create_scheduled_job(
            session_id=sess["session_id"], prompt="p", due_at=1.0, job_id=jid,
            recurrence={"interval_s": 30.0, "series_id": f"series_{jid}"},
        )
        claim = store.claim_due_job(now=2.0)
        assert claim is not None and claim["job_id"] == jid
        settled = store.settle_scheduled_job(jid, status=status, result=result)
        assert settled["status"] == status
        assert store.list_series_jobs(f"series_{jid}") == [
            store.get_scheduled_job(jid)
        ], f"{jid} must not spawn a successor"

    # One-shot job settled done/complete spawns nothing (existing behavior kept).
    store.create_scheduled_job(session_id=sess["session_id"], prompt="one", due_at=1.0, job_id="job_oneshot")
    claim = store.claim_due_job(now=2.0)
    assert claim is not None and claim["job_id"] == "job_oneshot"
    store.settle_scheduled_job("job_oneshot", status="done", result={"verdict": "complete"})
    oneshot = store.get_scheduled_job("job_oneshot")
    assert oneshot["status"] == "done" and oneshot["series_id"] is None
    assert store.list_scheduled_jobs(sess["session_id"], status="pending") == []
    # Invalid recurrence parameters are rejected up front.
    for bad in ({"interval_s": 0}, {"interval_s": -5}, {"interval_s": "60"}, {"interval_s": float("inf")}):
        with pytest.raises(ValueError):
            store.create_scheduled_job(
                session_id=sess["session_id"], prompt="x", due_at=1.0,
                recurrence=bad,
            )


def test_reconcile_recovered_complete_recurring_fire_spawns_successor_once(tmp_path: Path) -> None:
    """Restart reconciliation: a claimed recurring fire whose persisted request
    completed with verdict complete is recovered as done and spawns exactly one
    successor; repeating recovery must not duplicate the fire. Interrupted and
    failed recoveries spawn nothing."""
    import json

    db = tmp_path / "gw_recon_recur.sqlite"
    store = GatewayStore(db)
    sess = store.create_session(title="s")
    # Recurring job whose run completed with a complete verdict before the crash.
    store.create_scheduled_job(
        session_id=sess["session_id"], prompt="ok", due_at=1.0, job_id="job_rec_ok",
        recurrence={"interval_s": 120.0, "series_id": "series_rec"},
    )
    claim_ok = store.claim_due_job(now=2.0)
    assert claim_ok is not None and claim_ok["job_id"] == "job_rec_ok"
    store.admit_request(sess["session_id"], "ok", request_id=claim_ok["run_id"])
    store.settle_request(claim_ok["run_id"], "completed", {"ok": True, "verdict": "complete"})
    # Recurring job whose run was still running at crash time -> interrupted.
    store.create_scheduled_job(
        session_id=sess["session_id"], prompt="int", due_at=1.0, job_id="job_rec_int",
        recurrence={"interval_s": 120.0, "series_id": "series_rec"},
    )
    claim_int = store.claim_due_job(now=2.0)
    assert claim_int is not None and claim_int["job_id"] == "job_rec_int"
    store.admit_request(sess["session_id"], "int", request_id=claim_int["run_id"])
    # Recurring job whose request completed but verdict was not complete -> failed.
    store.create_scheduled_job(
        session_id=sess["session_id"], prompt="fail", due_at=1.0, job_id="job_rec_fail",
        recurrence={"interval_s": 120.0, "series_id": "series_rec"},
    )
    claim_fail = store.claim_due_job(now=2.0)
    assert claim_fail is not None and claim_fail["job_id"] == "job_rec_fail"
    store.admit_request(sess["session_id"], "fail", request_id=claim_fail["run_id"])
    store.settle_request(claim_fail["run_id"], "completed", {"ok": False, "verdict": "budget_exhausted"})

    reconciled = store.reconcile_claimed_jobs()
    assert sorted(reconciled) == ["job_rec_fail", "job_rec_int", "job_rec_ok"]
    ok = store.get_scheduled_job("job_rec_ok")
    assert ok["status"] == "done" and ok["run_id"] == claim_ok["run_id"]
    assert json.loads(ok["result_json"])["verdict"] == "complete"
    assert store.get_scheduled_job("job_rec_int")["status"] == "interrupted"
    assert store.get_scheduled_job("job_rec_fail")["status"] == "failed"

    fires = store.list_series_jobs("series_rec")
    assert len(fires) == 4  # three originals + exactly one successor
    succ = [f for f in fires if f["predecessor_job_id"] == "job_rec_ok"]
    assert len(succ) == 1
    succ = succ[0]
    assert succ["status"] == "pending" and succ["series_id"] == "series_rec"
    assert succ["fire_seq"] == 1 and succ["interval_s"] == 120.0
    assert succ["due_at"] == pytest.approx(ok["completed_at"] + 120.0)

    # Repeating recovery is a no-op and never duplicates the successor fire.
    assert store.reconcile_claimed_jobs() == []
    assert len(store.list_series_jobs("series_rec")) == 4
    # Reopening the store and reconciling again still does not duplicate.
    reopened = GatewayStore(db)
    assert reopened.reconcile_claimed_jobs() == []
    assert len(reopened.list_series_jobs("series_rec")) == 4


def test_recurring_schema_migration_on_preexisting_database(tmp_path: Path) -> None:
    """Backward-compatible migration: a database created with the pre-recurrence
    schema gains the new columns in place and keeps existing one-shot rows."""
    import sqlite3

    db = tmp_path / "gw_legacy.sqlite"
    conn = sqlite3.connect(str(db))
    conn.executescript(
        """
        CREATE TABLE sessions (
            session_id TEXT PRIMARY KEY, title TEXT NOT NULL, workspace TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'idle', metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at REAL NOT NULL, updated_at REAL NOT NULL
        );
        CREATE TABLE scheduled_jobs (
            job_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, prompt TEXT NOT NULL,
            due_at REAL NOT NULL, status TEXT NOT NULL DEFAULT 'pending', run_id TEXT,
            result_json TEXT NOT NULL DEFAULT '{}', metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at REAL NOT NULL, claimed_at REAL, completed_at REAL,
            FOREIGN KEY(session_id) REFERENCES sessions(session_id) ON DELETE CASCADE
        );
        INSERT INTO sessions(session_id, title, created_at, updated_at) VALUES ('sess_legacy', 'L', 1.0, 1.0);
        INSERT INTO scheduled_jobs(job_id, session_id, prompt, due_at, status, created_at)
            VALUES ('job_legacy', 'sess_legacy', 'old one-shot', 1.0, 'pending', 1.0);
        """
    )
    conn.commit()
    conn.close()

    store = GatewayStore(db)  # migration runs here
    legacy = store.get_scheduled_job("job_legacy")
    assert legacy is not None and legacy["status"] == "pending"
    assert legacy["series_id"] is None and legacy["interval_s"] is None
    assert legacy["predecessor_job_id"] is None and legacy["fire_seq"] == 0
    # Legacy one-shot still claims and settles without spawning a successor.
    claim = store.claim_due_job(now=2.0)
    assert claim is not None and claim["job_id"] == "job_legacy"
    settled = store.settle_scheduled_job("job_legacy", status="done", result={"verdict": "complete"})
    assert settled["status"] == "done"
    assert store.list_scheduled_jobs("sess_legacy") == [settled]
    # New recurring jobs work on the migrated database.
    sess = store.get_session("sess_legacy")
    job = store.create_scheduled_job(
        session_id=sess["session_id"], prompt="new", due_at=3.0, job_id="job_new",
        recurrence={"interval_s": 10.0, "series_id": "series_migrated"},
    )
    assert job["series_id"] == "series_migrated" and job["fire_seq"] == 0
    claim = store.claim_due_job(now=4.0)
    assert claim is not None and claim["job_id"] == "job_new"
    settled = store.settle_scheduled_job("job_new", status="done", result={"verdict": "complete"})
    fires = store.list_series_jobs("series_migrated")
    assert len(fires) == 2 and fires[1]["due_at"] == pytest.approx(settled["completed_at"] + 10.0)


def test_fail_closed_http_and_websocket_auth() -> None:
    policy = GatewayAuthPolicy(tokens={"secret-tok": "owner:matt"})
    assert not policy.verify_http({}, remote_addr="127.0.0.1").allowed
    assert not policy.verify_http({"Authorization": "Bearer wrong"}, remote_addr="127.0.0.1").allowed
    ok = policy.verify_http({"Authorization": "Bearer secret-tok"}, remote_addr="10.0.0.5")
    assert ok.allowed and ok.actor == "owner:matt"

    # Cross-site WebSocket origin rejected even with valid token
    bad_origin = policy.verify_websocket(
        {"Authorization": "Bearer secret-tok", "Origin": "https://evil.example"},
        remote_addr="127.0.0.1",
    )
    assert not bad_origin.allowed and "origin" in bad_origin.reason
    good_ws = policy.verify_websocket(
        {"Authorization": "Bearer secret-tok", "Origin": "http://127.0.0.1:8790"},
        remote_addr="127.0.0.1",
    )
    assert good_ws.allowed


def test_coordinator_single_fiber_idempotency_and_fenced_sse(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gw.sqlite3")
    hub = SessionEventHub()
    sess = store.create_session(title="Build", workspace=str(tmp_path))
    sid = sess["session_id"]

    active = [0]
    max_concurrent = [0]

    def executor(session_id: str, prompt: str, gen: int, event_hub: SessionEventHub):
        active[0] += 1
        max_concurrent[0] = max(max_concurrent[0], active[0])
        event_hub.publish(session_id, "text.delta", {"delta": f"reply:{prompt}"}, generation=gen)
        time.sleep(0.03)
        active[0] -= 1
        return {"verdict": "complete", "content": f"done:{prompt}"}

    coord = RunCoordinator(store=store, hub=hub, executor=executor)
    try:
        rid1, f1 = coord.submit(sid, "first", request_id="req-1")
        rid2, f2 = coord.submit(sid, "second", request_id="req-2")
        assert f1.result(timeout=5.0)["content"] == "done:first"
        assert f2.result(timeout=5.0)["content"] == "done:second"
        # Single-fiber guarantee: same session never ran concurrently
        assert max_concurrent[0] == 1

        # Idempotent replay with same request_id + payload succeeds without re-running
        rid_replay, f_replay = coord.submit(sid, "first", request_id="req-1")
        assert rid_replay == rid1 and f_replay.result(timeout=2.0)["content"] == "done:first"

        # Conflict on same request_id + different payload raises RequestConflictError
        with pytest.raises(RequestConflictError):
            coord.submit(sid, "TAMPERED", request_id="req-1")

        # Zombie writer from generation 1 is fenced out after generation 2 opened
        with pytest.raises(StaleWriterError):
            hub.publish(sid, "zombie.delta", {"x": 1}, generation=1)

        events = hub.replay_after(sid, after_seq=0)
        assert len(events) >= 4
        sse = format_sse(event=events[0]["event"], data=events[0]["payload"], seq=events[0]["seq"])
        assert f"id: {events[0]['seq']}" in sse and f"event: {events[0]['event']}" in sse
    finally:
        coord.close()


@pytest.mark.asyncio
async def test_gateway_http_and_sse_endpoints(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "http_gw.sqlite3")
    hub = SessionEventHub()
    coord = RunCoordinator(
        store=store,
        hub=hub,
        executor=lambda sid, prompt, gen, h: {"verdict": "complete", "content": f"echo:{prompt}"},
    )
    app = create_gateway_app(
        store=store,
        coordinator=coord,
        hub=hub,
        auth=GatewayAuthPolicy(tokens={"tok-1": "owner:test"}),
    )
    try:
        async with TestClient(TestServer(app)) as client:
            assert (await client.get("/health")).status == 200
            assert (await client.get("/v1/sessions")).status == 401

            headers = {"Authorization": "Bearer tok-1"}
            created = await client.post("/v1/sessions", json={"title": "Demo"}, headers=headers)
            assert created.status == 201
            sid = (await created.json())["session"]["session_id"]

            run_resp = await client.post(
                f"/v1/sessions/{sid}/runs",
                json={"prompt": "hello", "wait": True},
                headers=headers,
            )
            assert run_resp.status == 200
            assert (await run_resp.json())["result"]["content"] == "echo:hello"

            sse_resp = await client.get(f"/v1/sessions/{sid}/events?once=1", headers=headers)
            assert sse_resp.status == 200
            body = await sse_resp.text()
            assert "event: run.started" in body and "event: run.completed" in body

            apr = store.create_approval(sid, "shell", "Run deploy?")
            res = await client.post(
                f"/v1/approvals/{apr['approval_id']}/resolve",
                json={"decision": "approve", "note": "lgtm", "execution_generation": apr["execution_generation"]},
                headers=headers,
            )
            assert res.status == 200
            assert (await res.json())["approval"]["status"] == "approved"
    finally:
        coord.close()


def test_abandoned_run_retains_tool_receipts_without_replay(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "recovery.sqlite3")
    session = store.create_session(title="Recovery", workspace=str(tmp_path))
    sid = session["session_id"]
    store.admit_request(sid, "Continue the work", request_id="recovery")
    store.settle_request("recovery", "running", {})
    hub = SessionEventHub(save_tool_receipt=store.save_tool_receipt)
    generation = hub.open_generation(sid, request_id="recovery")
    hub.publish(sid, "tool.completed", {"call_id": "verified", "tool": "read_file", "output": "ok"}, generation=generation)

    reopened = GatewayStore(tmp_path / "recovery.sqlite3")
    reopened.recover_interrupted_runs()
    reopened.recover_interrupted_runs()
    messages = reopened.list_messages(sid)
    assert len(messages) == 1
    assert messages[0]["content"].startswith("The Gateway restarted")
    assert messages[0]["metadata"]["presentation"][0]["output"] == "ok"
    record, replay = reopened.admit_request(sid, "Continue the work", request_id="recovery")
    assert replay and record["status"] == "failed"


def test_detect_voice_intent_sleep_positive_and_negative() -> None:
    from jaeger_gateway.droid_voice import detect_voice_intent

    positives = [
        "Jaeger, go to sleep",
        "Droid, go to sleep",
        "Hey Jaeger go to sleep",
        "please go to sleep",
        "go to sleep",
        "turn off droid",
        "droid go to sleep",
        "droid sleep",
        "park camera",
        "park the camera",
        "shut down droid",
        "power down droid",
        "Jaeger, go to sleep.",
        "Hey Droid, please park the camera!",
        "turn off the droid mode",
        "shut down the droid",
        "power down the droid",
        "turn off droid mode",
        "turn droid mode off",
        "exit droid mode",
        "leave droid mode",
        "disable droid mode",
        "stop droid mode",
        "shut off droid mode",
        "droid mode off",
        "jaeger turn off droid mode",
        "assistant turn off droid mode",
        "Jaeger, turn off droid mode",
        "Droid, turn droid mode off please",
        "Hey Jaeger, exit droid mode now",
    ]
    for phrase in positives:
        assert detect_voice_intent(phrase) == "sleep", f"expected sleep intent for {phrase!r}"

    # Custom user-owned wake aliases work dynamically without hardcoding persona names
    assert detect_voice_intent("Companion, go to sleep", extra_aliases=("companion",)) == "sleep"
    assert detect_voice_intent("Hey Companion, please park the camera!", extra_aliases=("companion",)) == "sleep"

    negatives = [
        "",
        "   ",
        "sleep",
        "why do humans go to sleep?",
        "what happens when you go to sleep?",
        "why do people go to sleep?",
        "why do humans go to sleep",
        "Jaeger, why do humans go to sleep?",
        "Truth, what happens when you go to sleep?",
        "I need to go to sleep later",
        "don't go to sleep",
        "do not go to sleep",
        "where do we park the camera?",
        "how do you turn off droid?",
        "how do I turn off droid mode?",
        "how do I turn off droid mode",
        "why would I exit droid mode?",
        "don't turn off droid mode",
        "do not disable droid mode",
        "tell me about droid sleep mode",
    ]
    for phrase in negatives:
        assert detect_voice_intent(phrase) is None, f"unexpected intent for {phrase!r}"


@pytest.mark.asyncio
async def test_droid_status_sleep_wake_estop_and_transcribe_routes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess

    from jaeger_droid import HostDroidEmbodiment
    from jaeger_orchestration import ResourceGovernor

    # Isolate from real ~/.jaeger/droid/bin/droid-ptz so tests never move physical hardware
    monkeypatch.setenv("JAEGER_STATE_DIR", str(tmp_path))
    ptz = tmp_path / "droid" / "bin" / "droid-ptz"
    ptz.parent.mkdir(parents=True, exist_ok=True)
    ptz.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    ptz.chmod(0o755)
    ptz_calls: list[list[str]] = []
    monkeypatch.setattr(
        "jaeger_droid.host_droid.subprocess.run",
        lambda cmd, **_kw: (ptz_calls.append(list(cmd)), subprocess.CompletedProcess(cmd, 0, stdout='{"ok": true}', stderr=""))[1],
    )

    store = GatewayStore(tmp_path / "droid_gw.sqlite3")
    hub = SessionEventHub()
    coord = RunCoordinator(
        store=store,
        hub=hub,
        executor=lambda sid, prompt, gen, h: {"verdict": "complete", "content": prompt},
    )
    governor = ResourceGovernor()
    droid = HostDroidEmbodiment(probe_on_init=False)
    app = create_gateway_app(
        store=store,
        coordinator=coord,
        hub=hub,
        governor=governor,
        droid_embodiment=droid,
    )
    try:
        async with TestClient(TestServer(app)) as client:
            st = await client.get("/v1/droid/status")
            assert st.status == 200
            st_json = await st.json()
            assert st_json["ok"] is True
            assert st_json["awake"] is True
            assert st_json["sleeping"] is False
            assert st_json["camera"] == "ready"
            assert st_json["estop_active"] is False

            # Sleep parks camera and refuses camera stream + look_at
            sl = await client.post("/v1/droid/sleep", json={"reason": "voice_command"})
            assert sl.status == 200
            sl_json = await sl.json()
            assert sl_json["ok"] is True
            assert sl_json["action"] == "sleep"
            assert sl_json["awake"] is False
            assert sl_json["sleeping"] is True
            assert sl_json["camera"] == "parked"
            assert sl_json["pose"]["tilt_deg"] == -85.0
            assert sl_json["hardware_dispatched"] is True
            assert ptz_calls[-1] == [str(ptz), "abs", "0", "-306000"]

            st2 = await (await client.get("/v1/droid/status")).json()
            assert st2["awake"] is False and st2["sleeping"] is True and st2["camera"] == "parked"

            cam_resp = await client.get("/v1/droid/camera-stream")
            assert cam_resp.status == 503

            act_refused = await client.post(
                "/v1/embodiment/droid/act",
                json={"action": "look_at", "params": {"pan_deg": 20}},
            )
            assert act_refused.status == 409
            assert (await act_refused.json())["error"] == "droid_sleeping"

            # Latch E-Stop: wake MUST fail with 409, sleep MUST STILL succeed with 200
            estop_on = await client.post("/v1/system/estop", json={"active": True, "reason": "safety_check"})
            assert estop_on.status == 200

            st_estop = await (await client.get("/v1/droid/status")).json()
            assert st_estop["estop_active"] is True

            wake_blocked = await client.post("/v1/droid/wake")
            assert wake_blocked.status == 409
            wb_json = await wake_blocked.json()
            assert wb_json["ok"] is False
            assert wb_json["error"] == "estop_active"
            assert wb_json["awake"] is False
            assert wb_json["sleeping"] is True

            act_wake_blocked = await client.post("/v1/embodiment/droid/act", json={"action": "wake"})
            assert act_wake_blocked.status == 409

            sleep_under_estop = await client.post("/v1/droid/sleep")
            assert sleep_under_estop.status == 200
            sue_json = await sleep_under_estop.json()
            assert sue_json["ok"] is True and sue_json["sleeping"] is True and sue_json["camera"] == "parked"

            act_park_under_estop = await client.post("/v1/embodiment/droid/act", json={"action": "park"})
            assert act_park_under_estop.status == 200

            # Release E-Stop: wake succeeds and centers gimbal
            estop_off = await client.post("/v1/system/estop", json={"active": False})
            assert estop_off.status == 200

            woke = await client.post("/v1/droid/wake", json={"reason": "deck_key"})
            assert woke.status == 200
            wk_json = await woke.json()
            assert wk_json["ok"] is True
            assert wk_json["action"] == "wake"
            assert wk_json["awake"] is True
            assert wk_json["sleeping"] is False
            assert wk_json["camera"] == "ready"
            assert wk_json["pose"]["pan_deg"] == 0.0 and wk_json["pose"]["tilt_deg"] == 0.0
            assert ptz_calls[-2:] == [[str(ptz), "abs", "0", "0"], [str(ptz), "zoom", "100"]]

            # /v1/droid/transcribe requires explicit microphone_enabled opt-in, then surfaces sleep intent
            assert (await client.put("/v1/perception/policy", json={"microphone_enabled": True})).status == 200
            monkeypatch.setattr(
                "jaeger_gateway.server.transcribe_clip",
                lambda _audio, enroll=False, require_speaker_gate=True: {"transcript": "Jaeger, go to sleep"},
            )
            tr_sleep = await client.post("/v1/droid/transcribe", data=b"fake-audio")
            assert tr_sleep.status == 200
            assert await tr_sleep.json() == {"transcript": "Jaeger, go to sleep", "intent": "sleep"}

            monkeypatch.setattr(
                "jaeger_gateway.server.transcribe_clip",
                lambda _audio, enroll=False, require_speaker_gate=True: {"transcript": "why do humans go to sleep?"},
            )
            tr_q = await client.post("/v1/droid/transcribe", data=b"fake-audio")
            assert tr_q.status == 200
            assert await tr_q.json() == {"transcript": "why do humans go to sleep?"}
    finally:
        coord.close()


@pytest.mark.asyncio
async def test_droid_routes_return_501_when_unavailable(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "no_droid.sqlite3")
    hub = SessionEventHub()
    coord = RunCoordinator(
        store=store,
        hub=hub,
        executor=lambda sid, prompt, gen, h: {"verdict": "complete", "content": prompt},
    )
    app = create_gateway_app(store=store, coordinator=coord, hub=hub, droid_embodiment=None)
    try:
        async with TestClient(TestServer(app)) as client:
            assert (await client.get("/v1/droid/status")).status == 501
            assert (await client.post("/v1/droid/sleep")).status == 501
            assert (await client.post("/v1/droid/wake")).status == 501
    finally:
        coord.close()


def test_auth_policy_private_lan_tailscale_and_ws_origins() -> None:
    # Default policy keeps private LAN unauthenticated access disabled (fail-closed)
    strict = GatewayAuthPolicy(allow_loopback_unauthenticated=True)
    assert strict.allow_private_network_unauthenticated is False
    assert strict.verify_http({}, remote_addr="127.0.0.1").actor == "owner:loopback"
    ts_loop = strict.verify_http(
        {"Tailscale-User-Login": "owner@example.com"},
        remote_addr="127.0.0.1",
    )
    assert ts_loop.allowed and ts_loop.actor == "owner:tailscale:owner@example.com"
    assert not strict.verify_http({}, remote_addr="10.0.0.9").allowed
    assert not strict.verify_http({}, remote_addr="100.64.0.42").allowed
    assert not strict.verify_http({}, remote_addr="::ffff:10.0.0.9").allowed
    assert not strict.verify_http({}, remote_addr="8.8.8.8").allowed

    # https://*.ts.net origins are always allowed; http://*.ts.net & public origins rejected
    assert strict.verify_websocket(
        {"Origin": "https://example-studio.tail1234.ts.net"},
        remote_addr="127.0.0.1",
    ).allowed
    assert strict.verify_websocket(
        {"Origin": "https://example-studio.tail1234.ts.net:8443"},
        remote_addr="127.0.0.1",
    ).allowed
    assert not strict.verify_websocket(
        {"Origin": "http://example-studio.tail1234.ts.net"},
        remote_addr="127.0.0.1",
    ).allowed
    assert not strict.verify_websocket(
        {"Origin": "https://evil.com"},
        remote_addr="127.0.0.1",
    ).allowed
    assert not strict.verify_websocket(
        {"Origin": "https://example-studio.tail1234.ts.net.evil.com"},
        remote_addr="127.0.0.1",
    ).allowed
    assert not strict.verify_websocket(
        {"Origin": "http://10.0.0.9:8790"},
        remote_addr="127.0.0.1",
    ).allowed

    # Private LAN + Tailscale CGNAT opt-in allows private ranges while rejecting public IPs
    lan_policy = GatewayAuthPolicy(
        allow_loopback_unauthenticated=True,
        allow_private_network_unauthenticated=True,
    )
    for addr in (
        "10.0.0.9",
        "172.16.0.5",
        "192.168.1.42",
        "169.254.10.2",
        "100.64.0.42",
        "100.64.0.20",
        "::ffff:10.0.0.9",
        "::ffff:100.64.0.42",
        "fd7a:115c:a1e0::42",
        "fe80::1",
        "fc00::1234",
    ):
        dec = lan_policy.verify_http({}, remote_addr=addr)
        assert dec.allowed and dec.actor == "owner:lan", f"expected private allow for {addr!r}"

    for public_or_bad in ("8.8.8.8", "1.1.1.1", "::ffff:8.8.8.8", "2606:4700:4700::1111", "0.0.0.0", "not-an-ip", ""):
        assert not lan_policy.verify_http({}, remote_addr=public_or_bad).allowed, f"must reject {public_or_bad!r}"

    assert lan_policy.verify_websocket(
        {"Origin": "https://example-studio.tail1234.ts.net"},
        remote_addr="100.64.0.42",
    ).allowed
    assert lan_policy.verify_websocket(
        {"Origin": "http://10.0.0.9:8790"},
        remote_addr="10.0.0.9",
    ).allowed
    assert lan_policy.verify_websocket(
        {"Origin": "http://example-studio.local:8790"},
        remote_addr="10.0.0.9",
    ).allowed
    assert lan_policy.verify_websocket(
        {"Origin": "http://[fd7a:115c:a1e0::1]:8790"},
        remote_addr="fd7a:115c:a1e0::42",
    ).allowed
    assert not lan_policy.verify_websocket(
        {"Origin": "https://evil.com"},
        remote_addr="10.0.0.9",
    ).allowed
    assert not lan_policy.verify_websocket(
        {"Origin": "http://8.8.8.8:8790"},
        remote_addr="10.0.0.9",
    ).allowed


@pytest.mark.asyncio
async def test_host_header_tailscale_lan_and_dns_rebinding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = GatewayStore(tmp_path / "host_gw.sqlite3")
    hub = SessionEventHub()
    coord = RunCoordinator(
        store=store,
        hub=hub,
        executor=lambda sid, prompt, gen, h: {"verdict": "complete", "content": prompt},
    )
    strict_app = create_gateway_app(
        store=store,
        coordinator=coord,
        hub=hub,
        auth=GatewayAuthPolicy(allow_loopback_unauthenticated=True),
    )
    monkeypatch.setenv("JAEGER_ALLOWED_HOSTS", "studio.internal, custom.box")
    lan_app = create_gateway_app(
        store=store,
        coordinator=coord,
        hub=hub,
        auth=GatewayAuthPolicy(
            allow_loopback_unauthenticated=True,
            allow_private_network_unauthenticated=True,
        ),
    )
    try:
        async with TestClient(TestServer(strict_app)) as client:
            ok_ts = await client.get("/health", headers={"Host": "example-studio.tail1234.ts.net"})
            assert ok_ts.status == 200
            ok_ts_port = await client.get("/health", headers={"Host": "example-studio.tail1234.ts.net:8443"})
            assert ok_ts_port.status == 200
            ok_v1 = await client.get(
                "/v1/sessions",
                headers={
                    "Host": "example-studio.tail1234.ts.net",
                    "Tailscale-User-Login": "owner@example.com",
                },
            )
            assert ok_v1.status == 200

            for bad_host in (
                "evil.com",
                "evil.com:8790",
                "evil.ts.net.evil.com",
                "ts.net",
                ".ts.net",
                "bad..host.ts.net",
                "10.0.0.9:8790",
                "example-studio.local:8790",
                "8.8.8.8:8790",
            ):
                resp = await client.get("/health", headers={"Host": bad_host})
                assert resp.status == 403, f"expected 403 for Host={bad_host!r}, got {resp.status}"
                assert "invalid Host header" in (await resp.json())["error"]

        async with TestClient(TestServer(lan_app)) as lan_client:
            for ok_host in (
                "example-studio.tail1234.ts.net",
                "10.0.0.9:8790",
                "100.64.0.20:8790",
                "example-studio.local:8790",
                "[fd7a:115c:a1e0::1]:8790",
                "studio.internal:8790",
                "custom.box",
            ):
                resp = await lan_client.get("/health", headers={"Host": ok_host})
                assert resp.status == 200, f"expected 200 for LAN Host={ok_host!r}, got {resp.status}"

            for bad_lan_host in ("evil.com", "8.8.8.8:8790", "evil.local.com", "local"):
                resp = await lan_client.get("/health", headers={"Host": bad_lan_host})
                assert resp.status == 403, f"expected 403 for LAN Host={bad_lan_host!r}, got {resp.status}"
    finally:
        coord.close()


def test_runtime_droid_act_wake_sleep_camera_off_estop_and_env_auth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess

    from jaeger_gateway import ModularGatewayRuntime

    state_dir = tmp_path / "state"
    ptz = state_dir / "droid" / "bin" / "droid-ptz"
    ptz.parent.mkdir(parents=True, exist_ok=True)
    ptz.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    ptz.chmod(0o755)

    ptz_calls: list[list[str]] = []
    orig_run = subprocess.run

    def _fake_run(cmd, **kw):
        if cmd and str(cmd[0]) == str(ptz):
            ptz_calls.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, stdout='{"ok": true}', stderr="")
        return orig_run(cmd, **kw)

    monkeypatch.setenv("JAEGER_STATE_DIR", str(state_dir))
    monkeypatch.setenv("JAEGER_GATEWAY_TOKEN", "env-secret-token")
    monkeypatch.setenv("JAEGER_ALLOW_LAN_ACCESS", "true")
    monkeypatch.setattr("jaeger_droid.host_droid.subprocess.run", _fake_run)

    rt = ModularGatewayRuntime(state_dir=state_dir, workspace=tmp_path)
    try:
        # Env-configured token + LAN access
        assert rt.auth.allow_private_network_unauthenticated is True
        assert rt.auth.verify_http({"Authorization": "Bearer env-secret-token"}, remote_addr="8.8.8.8").actor == "owner:token"
        assert rt.auth.verify_http({}, remote_addr="10.0.0.9").actor == "owner:lan"
        assert not rt.auth.verify_http({}, remote_addr="8.8.8.8").allowed

        # Tool schema exposes wake, sleep, park
        tool_map = {t["name"]: t for t in rt.tools.list_tools(limit=200)}
        action_enum = tool_map["droid_act"]["schema"]["properties"]["action"]["enum"]
        assert {"wake", "sleep", "park", "camera_off", "camera_on"}.issubset(set(action_enum))

        # camera_off parks camera downward via sleep()
        off_res = rt._droid_act("camera_off", {})
        assert off_res["ok"] is True
        assert off_res["action"] == "sleep"
        assert off_res["sleeping"] is True
        assert off_res["awake"] is False
        assert off_res["camera"] == "parked"
        assert off_res["reason"] == "privacy_shutter"
        assert off_res["pose"]["tilt_deg"] == -85.0
        assert ptz_calls[-1] == [str(ptz), "abs", "0", "-306000"]

        # _look_at_droid refuses while sleeping
        with pytest.raises(RuntimeError, match="Droid is asleep \\(camera parked\\)\\. Wake Droid first\\."):
            rt._look_at_droid("what is on the desk?")

        # wake centers camera and resumes ready state
        wake_res = rt._droid_act("wake", {})
        assert wake_res["ok"] is True
        assert wake_res["awake"] is True
        assert wake_res["sleeping"] is False
        assert wake_res["camera"] == "ready"
        assert wake_res["pose"]["tilt_deg"] == 0.0

        # sleep parks camera with agent_tool reason
        sleep_res = rt._droid_act("sleep", {})
        assert sleep_res["ok"] is True and sleep_res["sleeping"] is True and sleep_res["reason"] == "agent_tool"

        # Governor E-Stop blocks wake and camera_on fail-closed while park/sleep still work
        rt.governor.trigger_estop("safety_test")
        calls_before = len(ptz_calls)
        assert rt._droid_act("wake", {}) == {"ok": False, "error": "estop_active"}
        assert rt._droid_act("camera_on", {}) == {"ok": False, "error": "estop_active"}
        assert len(ptz_calls) == calls_before
        park_res = rt._droid_act("park", {})
        assert park_res["ok"] is True and park_res["sleeping"] is True

        # Releasing governor E-Stop allows camera_on to clear a local privacy_shutter estop and wake
        rt.governor.release_estop()
        rt.droid.estop("privacy_shutter")
        on_res = rt._droid_act("camera_on", {})
        assert on_res["ok"] is True and on_res["awake"] is True and on_res["sleeping"] is False
    finally:
        rt.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("external_ui", [False, True])
async def test_serve_modular_gateway_splits_webui_host_and_private_policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, external_ui: bool
) -> None:
    import asyncio

    import jaeger_gateway.runtime as gw_runtime

    started_sites: list[tuple[str, int, bool]] = []

    class _FakeSite:
        def __init__(self, runner, host: str, port: int) -> None:
            self._runner = runner
            self._host = host
            self._port = port

        async def start(self) -> None:
            # Inspect the app's auth policy indirectly via a fake middleware check
            started_sites.append((self._host, self._port, self._runner.app is not None))

    captured_auths: list[tuple[bool, bool]] = []
    orig_build_app = gw_runtime.ModularGatewayRuntime.build_app

    def _spy_build_app(self, *, serve_ui: bool = False, auth: GatewayAuthPolicy | None = None):
        effective = auth or self.auth
        captured_auths.append((serve_ui, effective.allow_private_network_unauthenticated))
        return orig_build_app(self, serve_ui=serve_ui, auth=auth)

    class _ImmediateEvent(asyncio.Event):
        def __init__(self) -> None:
            super().__init__()
            self.set()

    monkeypatch.setenv("JAEGER_GATEWAY_HOST", "127.0.0.1")
    monkeypatch.setenv("JAEGER_WEBUI_HOST", "0.0.0.0")
    monkeypatch.delenv("JAEGER_ALLOW_LAN_ACCESS", raising=False)
    monkeypatch.setattr(gw_runtime.web, "TCPSite", _FakeSite)
    monkeypatch.setattr(gw_runtime.ModularGatewayRuntime, "build_app", _spy_build_app)
    monkeypatch.setattr(gw_runtime.asyncio, "Event", _ImmediateEvent)

    ui_dir = tmp_path / "external-ui" if external_ui else None
    if ui_dir is not None:
        ui_dir.mkdir()
        (ui_dir / "index.html").write_text("<title>External client</title>", encoding="utf-8")

    await gw_runtime.serve_modular_gateway(
        port=43418,
        webui_port=48790,
        state_dir=tmp_path / "state",
        workspace=tmp_path,
        static_ui_dir=ui_dir,
    )

    expected_sites = [("127.0.0.1", 43418, True)]
    expected_auths = [(False, False)]
    if external_ui:
        expected_sites.append(("0.0.0.0", 48790, True))
        expected_auths.append((True, True))
    assert started_sites == expected_sites
    assert captured_auths == expected_auths


@pytest.mark.asyncio
async def test_cookbook_roundtable_research_and_apple_tools_gateway(tmp_path: Path) -> None:
    from aiohttp.test_utils import TestClient, TestServer
    from jaeger_gateway.runtime import ModularGatewayRuntime
    from jaeger_models import ReplayModel

    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    rt.model = ReplayModel(
        [
            {"content": "Aluminum 6061 is ideal."},
            {"content": "Consensus: Aluminum 6061."},
        ],
        model_id="local/test-model",
    )
    try:
        names = {t["name"] for t in rt.tools.list_tools(limit=200)}
        for expected in (
            "apple_calendar",
            "apple_reminders",
            "apple_notes",
            "model_cookbook",
            "model_roundtable",
            "deep_research",
        ):
            assert expected in names, f"missing tool {expected}"

        app = rt.build_app(serve_ui=False)
        async with TestClient(TestServer(app)) as client:
            r_cb = await client.get("/v1/models/cookbook?ram_gb=32&modality=llm")
            assert r_cb.status == 200
            cb_data = await r_cb.json()
            assert cb_data["ok"] is True and cb_data["count"] >= 4
            assert cb_data["hardware"]["total_ram_gb"] == 32.0

            r_rt = await client.post(
                "/v1/models/roundtable",
                json={"prompt": "Best chassis alloy?", "blind": True, "consensus": True},
            )
            assert r_rt.status == 200
            rt_data = await r_rt.json()
            assert rt_data["ok"] is True and rt_data["blind"] is True
            assert len(rt_data["responses"]) == 1

            r_rep = await client.get("/v1/research/reports")
            assert r_rep.status == 200
            rep_data = await r_rep.json()
            assert rep_data["ok"] is True and rep_data["reports"] == []

            # Chat/Agent/Plan mode toggle
            r_m0 = await client.get("/v1/system/mode")
            assert (await r_m0.json())["mode"] == "agent"
            r_m1 = await client.post("/v1/system/mode", json={"mode": "plan"})
            assert r_m1.status == 200 and (await r_m1.json())["mode"] == "plan"

            # Retained evidence paging route
            ev_sum = rt.evidence.retain("alpha\nbeta\ngamma\n" * 40, source_tool="test_dump")
            r_ev = await client.get(f"/v1/evidence/{ev_sum.evidence_id}?offset=0&limit=200")
            assert r_ev.status == 200
            ev_data = await r_ev.json()
            assert ev_data["ok"] is True and "alpha" in ev_data["text"]

            # External agent importer discovery
            r_imp = await client.get("/v1/skills/importers")
            assert r_imp.status == 200 and (await r_imp.json())["ok"] is True
    finally:
        rt.close()


@pytest.mark.asyncio
async def test_execution_mode_3way_picker_remote_exec_aliases_and_safe_restart(tmp_path: Path) -> None:
    from jaeger_gateway import ModularGatewayRuntime

    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path / "ws")
    try:
        # 1. remote_exec accepts host, alias, or target (no raw KeyError: 'host')
        called: list[tuple[str, str]] = []
        rt.ssh_backend.run = lambda cmd, *, host_alias, timeout_s=30.0: (  # type: ignore[method-assign]
            called.append((host_alias, cmd)) or {"ok": True, "stdout": "ok\n"}
        )
        r1 = rt._remote_exec(host="rack-pc-lan", command="hostname")
        assert r1["ok"] is True
        tool_spec = rt.tools._tools["remote_exec"]
        r2 = tool_spec.handler({"alias": "rack-pc-lan", "command": "uptime"})
        r3 = tool_spec.handler({"target": "rack-pc-overlay", "cmd": "whoami"})
        assert r2.ok is True and r3.ok is True
        assert called == [
            ("rack-pc-lan", "hostname"),
            ("rack-pc-lan", "uptime"),
            ("rack-pc-overlay", "whoami"),
        ]

        # 2. gateway_restart runs import pre-flight check safely in dry_run and blocks during E-Stop
        dry = rt._gateway_restart(reason="unit_test", dry_run=True)
        assert dry["ok"] is True and dry["preflight_ok"] is True and dry["restarting"] is False
        rt.governor.trigger_estop("test")
        with pytest.raises(RuntimeError, match="E-Stop"):
            rt._gateway_restart(reason="unit_test", dry_run=True)
        rt.governor.release_estop()

        # 3. GET/PUT /v1/execution-mode defaults safely to workspace_sandbox & switches cleanly across all 4 modes
        app = rt.build_app(serve_ui=False)
        async with TestClient(TestServer(app)) as client:
            r_get = await client.get("/v1/execution-mode")
            assert r_get.status == 200
            assert (await r_get.json())["autonomy_mode"] == "workspace_sandbox"

            for mode_id, expected_elev in (
                ("ask_on_write", False),
                ("auto_accept_edits", False),
                ("full_access", True),
                ("workspace_sandbox", False),
            ):
                r_put = await client.put("/v1/execution-mode", json={"autonomy_mode": mode_id})
                assert r_put.status == 200
                body = await r_put.json()
                assert body["ok"] is True
                assert body["autonomy_mode"] == mode_id
                assert body["elevated"] is expected_elev

        # Persisted to execution_mode.json
        rt._set_execution_mode("ask_on_write")
        assert rt._load_autonomy_mode().value == "ask_on_write"
    finally:
        rt.close()

    # 4. Portable Core allows ask_on_write / workspace_sandbox but blocks full_access
    core_rt = ModularGatewayRuntime(state_dir=tmp_path / "core_state", workspace=tmp_path / "ws", portable_core=True)
    try:
        ok_ask = core_rt._set_execution_mode("ask_on_write")
        assert ok_ask["ok"] is True and ok_ask["autonomy_mode"] == "ask_on_write"
        blocked = core_rt._set_execution_mode("full_access")
        assert blocked["ok"] is False and blocked["elevated"] is False
        assert "gateway_restart" not in core_rt.tools._tools
    finally:
        core_rt.close()


@pytest.mark.asyncio
async def test_all_tools_visible_self_health_and_non_destructive_reset(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys

    from jaeger_gateway import ModularGatewayRuntime
    from jaeger_gateway.store import MAIN_CHAT_SESSION_ID

    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path / "ws")
    try:
        # 1. Zero silent 64-tool truncation: default list_tools() matches full registered catalog
        all_names = [t["name"] for t in rt.tools.list_tools(limit=sys.maxsize)]
        visible_names = [t["name"] for t in rt.tools.list_tools()]
        assert len(all_names) > 64
        assert visible_names == all_names
        for must_be_visible in ("shell", "remote_exec", "gateway_restart", "self_health", "session_reset", "nexus_control"):
            assert must_be_visible in visible_names

        # 2. _restart_argv reconstructs `-m jaeger_ai` instead of crashing on __main__.py relative import
        monkeypatch.setattr(sys, "argv", ["/Users/example/JaegerAI/jaeger_ai/__main__.py", "start"])
        assert rt._restart_argv() == [sys.executable, "-B", "-m", "jaeger_ai", "start"]

        # 3. Non-destructive session reset preserves searchable transcript + durable memory
        rt.memory.remember("owner_favorite", "robotics", subject="user")
        sess = rt.store.main_chat_session()
        sid = sess["session_id"]
        assert sid == MAIN_CHAT_SESSION_ID
        rt.store.append_message(sid, "user", "old message with no-shell constraint")
        rt.store.append_message(sid, "assistant", "understood old constraint")
        assert rt.store.count_messages_since_reset(sid)["active_context_messages"] == 2

        app = rt.build_app(serve_ui=False)
        async with TestClient(TestServer(app)) as client:
            r_reset = await client.post(f"/v1/sessions/{sid}/reset", json={"reason": "test_reset"})
            assert r_reset.status == 200
            reset_body = await r_reset.json()
            assert reset_body["ok"] is True
            assert reset_body["archived_messages_preserved"] == 2
            assert reset_body["context_reset_after_id"] > 0

            # Active context is now 0, yet old message is still searchable and durable memory survives
            assert rt.store.count_messages_since_reset(sid)["active_context_messages"] == 0
            assert len(rt.store.search_messages("constraint", session_id=sid)) == 2
            assert rt.memory.recall("owner_favorite", subject="user") == "robotics"

            # The canonical chat is a master log: internal workspace sessions remain
            # scoped for execution, but their conversation is never orphaned from history.
            # Isolated test/diagnostics (`sess_jaeger_test`) and raw job runner (`sess_job_*`)
            # sessions MUST NEVER leak into the owner's master chat log!
            child = rt.store.create_session(title="workspace task", workspace=str(tmp_path / "child"))
            child_sid = child["session_id"]
            rt.store.append_message(child_sid, "user", "message from a scoped workspace")
            rt.store.create_session(session_id="sess_jaeger_test", title="Jaeger Test & Diagnostics Log")
            rt.store.append_message("sess_jaeger_test", "user", "dev benchmark probe should stay isolated")
            rt.store.create_session(session_id="sess_job_test123", title="Scheduled Job test123")
            rt.store.append_message("sess_job_test123", "user", "[SCHEDULED JOB FIRED NOW] raw internal prompt")
            r_history = await client.get(f"/v1/sessions/{sid}/messages?page=latest")
            assert r_history.status == 200
            master_messages = (await r_history.json())["messages"]
            assert any(row["content"] == "old message with no-shell constraint" for row in master_messages)
            assert any(row["content"] == "message from a scoped workspace" for row in master_messages)
            assert not any(row["session_id"] == "sess_jaeger_test" for row in master_messages)
            assert not any(row["session_id"].startswith("sess_job_") for row in master_messages)

            r_child_history = await client.get(f"/v1/sessions/{child_sid}/messages?page=latest")
            assert r_child_history.status == 200
            assert [row["content"] for row in (await r_child_history.json())["messages"]] == [
                "message from a scoped workspace"
            ]

            # Direct /health and /reset slash commands execute cleanly via /runs without calling an LLM
            r_health_run = await client.post(
                f"/v1/sessions/{sid}/runs",
                json={"prompt": "/health", "wait": True},
            )
            assert r_health_run.status == 200
            res_slash = (await r_health_run.json())["result"]
            assert res_slash["verdict"] == "complete"
            assert "Jaeger Self-Health" in res_slash["content"]

            r_reset_run = await client.post(
                f"/v1/sessions/{sid}/runs",
                json={"prompt": "/reset", "wait": True},
            )
            assert r_reset_run.status == 200
            assert "Chat context reset cleanly" in (await r_reset_run.json())["result"]["content"]

            before = rt.store.list_messages(sid, latest=True, limit=100)
            fresh = await client.post(f"/v1/sessions/{sid}/runs", json={"prompt": "/fresh", "wait": True})
            assert fresh.status == 200
            result = (await fresh.json())["result"]
            assert "Fresh session started" in result["content"]
            assert rt.store.get_context_reset_after_id(sid) >= max(m["id"] for m in before)
            after = rt.store.list_messages(sid, latest=True, limit=200)
            assert {m["id"] for m in before} <= {m["id"] for m in after}

            # 4. Self-health audit & repair reconciles stuck claimed jobs and validates tools/DBs
            rt.store.create_scheduled_job(session_id=sid, prompt="stuck", due_at=1.0, job_id="job_stuck_1")
            rt.store.claim_due_job(now=2.0)

            r_audit = await client.get("/v1/system/health-audit")
            assert r_audit.status == 200
            audit = await r_audit.json()
            assert audit["tools"]["hidden_count"] == 0
            assert any(i["code"] == "stuck_claimed_jobs" for i in audit["issues"])

            r_heal = await client.post("/v1/system/self-heal", json={"action": "repair"})
            assert r_heal.status == 200
            healed = await r_heal.json()
            assert healed["ok"] is True
            assert any(a.startswith("reconciled_claimed_jobs:1") for a in healed["actions_taken"])
            assert not any(i["code"] == "stuck_claimed_jobs" for i in healed["after_issues"])

            # 5. HTTP dry-run restart endpoint works for owner
            r_restart = await client.post("/v1/system/restart", json={"dry_run": True, "reason": "api_test"})
            assert r_restart.status == 200
            rst = await r_restart.json()
            assert rst["ok"] is True and rst["preflight_ok"] is True and rst["restarting"] is False
    finally:
        rt.close()


def test_single_thread_auto_rollover_live_truth_and_sliding_window(tmp_path: Path) -> None:
    """Muse/Grok-Bot-style continuous single thread:
    - Auto-rolls stale raw history into a user-topic rolling digest on mode switch,
      Gateway commit upgrade, or long idle gap (never needs manual /reset).
    - Keeps a compact sliding verbatim window and injects authoritative Live Runtime Truth.
    """
    from jaeger_gateway import ModularGatewayRuntime
    from jaeger_gateway.store import MAIN_CHAT_SESSION_ID

    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path / "ws")
    try:
        sid = rt.store.main_chat_session()["session_id"]
        assert sid == MAIN_CHAT_SESSION_ID

        # Capture the exact messages passed to the model on each turn
        captured_calls: list[list[dict[str, object]]] = []

        class _CaptureModel:
            name = "capture"
            model_id = "capture:test"

            def complete(self, messages, *, tools=None, **_kwargs):
                captured_calls.append(list(messages))
                return {"content": "ok", "tool_calls": []}

        rt.model = _CaptureModel()  # type: ignore[assignment]

        # Seed an old turn under workspace_sandbox with an old Seatbelt refusal in assistant prose
        rt._set_execution_mode("workspace_sandbox")
        rt.store.append_message(sid, "user", "Set up Minecraft server on RackPC001")
        rt.store.append_message(sid, "assistant", "Shell is blocked by Seatbelt sandbox in this session.")
        sig_before = rt._live_runtime_signature()
        sync0 = rt.store.sync_single_thread_context(sid, runtime_signature=sig_before, idle_gap_s=14400.0)
        assert sync0["auto_rolled"] is False

        # Owner switches approval mode -> full_access (unconfined): next turn MUST auto-roll!
        rt._set_execution_mode("full_access")
        sig_after = rt._live_runtime_signature()
        assert sig_after["autonomy_mode"] == "full_access"
        assert sig_after["sandbox"] == "unconfined"

        _, fut = rt.coordinator.submit(sid, "Close all open apps besides Jaeger")
        res = fut.result(timeout=15.0)
        assert res["verdict"] == "complete"
        assert len(captured_calls) == 1

        sent = captured_calls[0]
        sys_prompt = str(sent[0]["content"])
        # 1. Authoritative compact runtime truth injected with full_access + unconfined (no fake 226/226 tool claim)
        assert "<runtime_truth>" in sys_prompt
        assert "Mode: full_access" in sys_prompt
        assert "sandbox=unconfined" in sys_prompt
        assert "Live callable tools:" not in sys_prompt
        # 2. Old user intent preserved in compact rolling digest (static or volatile reminder), while stale Seatbelt refusal is NOT replayed verbatim
        all_prompt_text = "\n".join(str(m.get("content") or "") for m in sent)
        assert "Set up Minecraft server on RackPC001" in all_prompt_text
        non_system_text = "\n".join(str(m.get("content") or "") for m in sent[1:])
        assert "Seatbelt sandbox" not in non_system_text
        # 3. Searchable history still preserves the original message in SQLite
        assert len(rt.store.search_messages("Seatbelt", session_id=sid)) == 1

        # 4. Auto-rollover on idle gap (> 4 hours)
        rt.store.append_message(sid, "user", "Earlier topic before long break")
        rt.store.append_message(sid, "assistant", "Earlier reply before long break")
        # Backdate the latest message by 5 hours
        with rt.store._connect() as conn:
            conn.execute("UPDATE messages SET created_at = created_at - 18000 WHERE session_id = ?", (sid,))
        idle_sync = rt.store.sync_single_thread_context(
            sid,
            runtime_signature=rt._live_runtime_signature(),
            idle_gap_s=14400.0,
        )
        assert idle_sync["auto_rolled"] is True
        assert idle_sync["reason"] == "auto_idle_gap"
        assert any("Earlier topic before long break" in item for item in idle_sync["rolling_digest"])
    finally:
        rt.close()


@pytest.mark.asyncio
async def test_mid_run_queue_live_steer_promote_and_cancel(tmp_path: Path) -> None:
    """Verify Antigravity-style mid-run controls over HTTP + TurnMailbox:
    - Queue a message while Jaeger is busy -> GET /queue lists it -> DELETE cancels it
    - Live POST /steer injects [STEER] into active AgentLoop's TurnMailbox on next step
    - Promote queued item -> /queue/{rid}/steer pops from queue and steers active run
    - POST /cancel delivers MailPriority.ABORT cleanly
    """
    import threading

    from jaeger_gateway import ModularGatewayRuntime

    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path / "ws")
    try:
        sid = rt.store.main_chat_session()["session_id"]
        step1_entered = threading.Event()
        release_step1 = threading.Event()
        seen_messages_step2: list[str] = []

        class _TwoStepModel:
            name = "two-step"
            model_id = "two-step:test"
            calls = 0

            def complete(self, messages, *, tools=None, **_kwargs):
                self.calls += 1
                if self.calls == 1:
                    step1_entered.set()
                    release_step1.wait(timeout=10.0)
                    # Emit a harmless read-only tool call so AgentLoop proceeds to step 2 and drains TurnMailbox
                    return {
                        "content": "",
                        "tool_calls": [{"id": "c1", "name": "memory_recall", "arguments": {"key": "k"}}],
                    }
                seen_messages_step2.extend(str(m.get("content") or "") for m in messages)
                return {"content": "Steered reply complete.", "tool_calls": []}

        rt.model = _TwoStepModel()  # type: ignore[assignment]
        app = rt.build_app(serve_ui=False)
        async with TestClient(TestServer(app)) as client:
            # Start run 1 (non-blocking)
            r1 = await client.post(f"/v1/sessions/{sid}/runs", json={"prompt": "Start long task"})
            assert r1.status == 202
            assert step1_entered.wait(timeout=5.0)

            # While busy: queue two follow-up prompts
            r_q1 = await client.post(
                f"/v1/sessions/{sid}/runs",
                json={"prompt": "Follow-up A", "multitask_strategy": "enqueue"},
            )
            r_q2 = await client.post(
                f"/v1/sessions/{sid}/runs",
                json={"prompt": "Follow-up B", "multitask_strategy": "enqueue"},
            )
            assert r_q1.status == 202 and r_q2.status == 202
            rid_q1 = (await r_q1.json())["request_id"]
            rid_q2 = (await r_q2.json())["request_id"]

            r_list = await client.get(f"/v1/sessions/{sid}/queue")
            q_body = await r_list.json()
            assert q_body["active"] is True
            assert [q["prompt"] for q in q_body["queue"]] == ["Follow-up A", "Follow-up B"]

            # Cancel Follow-up B from queue
            r_del = await client.delete(f"/v1/sessions/{sid}/queue/{rid_q2}")
            assert r_del.status == 200
            assert [q["prompt"] for q in (await r_del.json())["queue"]] == ["Follow-up A"]

            # Promote Follow-up A directly into live steer AND send a direct live steer
            r_prom = await client.post(f"/v1/sessions/{sid}/queue/{rid_q1}/steer")
            assert r_prom.status == 202 and (await r_prom.json())["steered"] is True

            r_steer = await client.post(f"/v1/sessions/{sid}/steer", json={"prompt": "Pivot to Plan Z"})
            assert r_steer.status == 202 and (await r_steer.json())["steered"] is True

            # Queue should now be empty while active run finishes step 1 and sees both [STEER] messages in step 2
            q_after = await (await client.get(f"/v1/sessions/{sid}/queue")).json()
            assert q_after["count"] == 0

            release_step1.set()
            # Wait briefly for run 1 to complete step 2
            for _ in range(50):
                st = await (await client.get(f"/v1/sessions/{sid}/queue")).json()
                if not st["active"]:
                    break
                time.sleep(0.05)

            assert any("[STEER] Follow-up A" in m for m in seen_messages_step2)
            assert any("[STEER] Pivot to Plan Z" in m for m in seen_messages_step2)
    finally:
        rt.close()


@pytest.mark.asyncio
async def test_chat_file_attachments_persist_and_inject_preview(tmp_path: Path) -> None:
    import base64

    from aiohttp.test_utils import TestClient, TestServer
    from jaeger_gateway import GatewayAuthPolicy, GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app

    store = GatewayStore(tmp_path / "gw.sqlite3")
    hub = SessionEventHub()
    seen_prompts: list[str] = []

    def executor(sid: str, prompt: str, gen: int, _hub: SessionEventHub, images: list[str] | None = None):
        seen_prompts.append(prompt)
        return {"text": "Got file", "ok": True}

    coord = RunCoordinator(store=store, hub=hub, executor=executor)
    app = create_gateway_app(
        store=store,
        coordinator=coord,
        hub=hub,
        auth=GatewayAuthPolicy(allow_loopback_unauthenticated=True),
    )
    try:
        sid = store.create_session(title="Attach Test")["session_id"]
        sample_src = b"def torque_nm(v):\n    return v * 1.4\n"
        data_url = "data:text/x-python;base64," + base64.b64encode(sample_src).decode("ascii")

        async with TestClient(TestServer(app)) as client:
            # Attachment-only submit (empty prompt) succeeds and saves file on disk
            resp = await client.post(
                f"/v1/sessions/{sid}/runs",
                json={
                    "prompt": "",
                    "files": [{"name": "motor_calc.py", "size": len(sample_src), "data": data_url}],
                    "wait": False,
                },
            )
            assert resp.status == 202
            payload = await resp.json()
            assert payload["ok"] is True
            assert len(payload["attachments"]) == 1
            saved_path = Path(payload["attachments"][0]["path"])
            assert saved_path.is_file()
            assert saved_path.read_bytes() == sample_src

            # Wait briefly for executor to run and verify inline preview + saved path reached model
            for _ in range(40):
                if seen_prompts:
                    break
                time.sleep(0.05)
            assert seen_prompts
            assert "motor_calc.py" in seen_prompts[0]
            assert "torque_nm" in seen_prompts[0]
            assert str(saved_path) in seen_prompts[0]
    finally:
        coord.close()


@pytest.mark.asyncio
async def test_blocking_interactive_approval_wait_executes_tool_on_approve(tmp_path: Path) -> None:
    import asyncio
    from aiohttp.test_utils import TestClient, TestServer
    from jaeger_contracts import AutonomyMode
    from jaeger_gateway.runtime import ModularGatewayRuntime

    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        rt._set_execution_mode(AutonomyMode.ASK_ON_WRITE.value)
        sid = rt.store.main_chat_session()["session_id"]

        class _WriteOnceModel:
            name = "test:write-once"
            model_id = "test:write-once"
            calls = 0

            def profile(self, _mid: str):
                from jaeger_contracts import ModelProfile
                return ModelProfile(model_id=self.model_id, provider="test", context_window=32000)

            def complete(self, messages, *, tools=None, **_kw):
                self.calls += 1
                if self.calls == 1:
                    return {
                        "content": "",
                        "tool_calls": [{
                            "id": "call_w1",
                            "name": "write_file",
                            "arguments": {"path": "approved_note.txt", "content": "approved-by-owner"},
                        }],
                    }
                return {"content": "Created approved_note.txt after approval.", "tool_calls": []}

        rt.model = _WriteOnceModel()  # type: ignore[assignment]
        app = rt.build_app(serve_ui=False)
        async with TestClient(TestServer(app)) as client:
            r_sub = await client.post(f"/v1/sessions/{sid}/runs", json={"prompt": "Write approved_note.txt"})
            assert r_sub.status == 202

            # Wait for the live blocking approval row to appear
            pending: list[dict] = []
            for _ in range(60):
                r_ap = await client.get(f"/v1/approvals?session_id={sid}")
                pending = (await r_ap.json()).get("approvals", [])
                if pending:
                    break
                await asyncio.sleep(0.05)
            assert pending, "Expected blocking approval.requested row in ASK_ON_WRITE mode"
            aid = pending[0]["approval_id"]
            assert pending[0]["tool_name"] == "write_file"

            # Owner clicks Approve -> blocked tool wakes up and writes the file on the same turn
            r_res = await client.post(
                f"/v1/approvals/{aid}/resolve",
                json={"decision": "approve", "execution_generation": pending[0]["execution_generation"]},
            )
            assert r_res.status == 200

            for _ in range(60):
                if (tmp_path / "approved_note.txt").is_file():
                    break
                await asyncio.sleep(0.05)
            assert (tmp_path / "approved_note.txt").read_text(encoding="utf-8") == "approved-by-owner"
    finally:
        rt.close()


def test_ollama_model_preserves_tool_name_parses_json_args_and_sends_local_num_ctx(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jaeger_contracts import ModelProfile
    from jaeger_models import providers as mod_providers

    captured: dict[str, object] = {}

    def fake_post_json(url: str, payload, **_kw):
        captured["url"] = url
        captured["payload"] = payload
        return {"message": {"content": "done", "tool_calls": []}, "prompt_eval_count": 10, "eval_count": 5}

    monkeypatch.setattr(mod_providers, "_post_json", fake_post_json)
    m = mod_providers.OllamaModel(model="qwen3:8b")
    monkeypatch.setattr(m, "profile", lambda _mid: ModelProfile(model_id="qwen3:8b", provider="ollama", context_window=65536))

    out = m.complete([
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "name": "read_file", "arguments": '{"path": "a.py"}'}]},
        {"role": "tool", "name": "read_file", "tool_call_id": "c1", "content": "1: print(1)"},
    ])
    assert out["content"] == "done"
    payload = captured["payload"]
    assert payload["options"]["num_ctx"] == 32768
    assert payload["messages"][1]["tool_calls"][0]["function"]["arguments"] == {"path": "a.py"}
    assert payload["messages"][1]["tool_calls"][0]["id"] == "c1"
    assert payload["messages"][2]["tool_name"] == "read_file"
    assert payload["messages"][2]["tool_call_id"] == "c1"

@pytest.mark.asyncio
async def test_stop_during_provider_stream_preserves_next_queued_turn(tmp_path: Path) -> None:
    import asyncio
    import threading

    from jaeger_gateway import ModularGatewayRuntime
    from jaeger_models.providers import _emit_delta

    runtime = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path / "ws")
    started, release = threading.Event(), threading.Event()

    class Model:
        name = model_id = "controlled"

        def complete(self, messages, **kwargs):
            if str(messages[-1]["content"]).endswith("First"):
                started.set()
                assert release.wait(5)
                _emit_delta("text", "Discard this token")
                pytest.fail("Stop should unwind the provider stream")
            return {"content": "Queued reply"}

    runtime.model = Model()
    try:
        async with TestClient(TestServer(runtime.build_app(serve_ui=False))) as client:
            sid = runtime.store.main_chat_session()["session_id"]
            base = f"/v1/sessions/{sid}"
            assert (await client.post(base + "/runs", json={"prompt": "First"})).status == 202
            assert await asyncio.to_thread(started.wait, 5)
            assert (await client.post(base + "/runs", json={"prompt": "Next", "multitask_strategy": "enqueue"})).status == 202
            result = await (await client.post(base + "/cancel", json={})).json()
            assert result["cancelled"]
            release.set()
            for _ in range(100):
                state = await (await client.get(base + "/queue")).json()
                if not state["active"] and not state["count"]:
                    break
                await asyncio.sleep(.05)
            rows = (await (await client.get(base + "/messages?page=latest")).json())["messages"]
            assert [r["content"] for r in rows if r["role"] == "assistant"] == [
                "Aborted: Stopped by owner", "Queued reply",
            ]
    finally:
        release.set()
        runtime.close()


def test_recover_interrupted_runs_sweeps_orphaned_queued_and_telemetry_uses_real_usage(tmp_path: Path) -> None:
    from jaeger_gateway import GatewayStore, ModularGatewayRuntime

    store = GatewayStore(tmp_path / "state" / "gateway_state.sqlite3")
    sid = store.main_chat_session()["session_id"]
    req, _ = store.admit_request(sid, "Orphaned queued prompt", request_id="req_orphaned_q1")
    assert req["status"] == "queued"
    store.set_session_status(sid, "queued")

    # Boot recovery sweeps orphaned queued requests cleanly without spamming assistant messages
    store.recover_interrupted_runs()
    recovered = store.get_request("req_orphaned_q1")
    assert recovered is not None
    assert recovered["status"] == "interrupted"
    assert store.get_session(sid)["status"] == "idle"
    assert store.list_messages(sid) == []

    # Stale queued rows are also caught by reconcile_stale_requests
    store.admit_request(sid, "Stale queued prompt", request_id="req_stale_q2")
    with store._lock, store._connect() as conn:
        conn.execute("UPDATE requests SET updated_at = 1.0 WHERE request_id = 'req_stale_q2'")
    reconciled = store.reconcile_stale_requests(max_age_s=60.0)
    assert "req_stale_q2" in reconciled
    assert store.get_request("req_stale_q2")["status"] == "interrupted"

    # Real usage from AgentLoop bubbles into model_usage_events (not len(prompt)//4 fallback)
    rt = ModularGatewayRuntime(workspace=tmp_path, state_dir=tmp_path / "rt_state")
    try:
        rt._record_turn_telemetry(
            model_id="deepseek-v4-pro:0813-cloud",
            prompt="hi",
            result={
                "verdict": "complete",
                "content": "Concise answer.",
                "usage": {"prompt_tokens": 4200, "completion_tokens": 110, "cache_read_tokens": 3000},
            },
            elapsed_ms=2000,
        )
        summary = rt.model_ledger.summarize(window_days=1)
        by_model = {row["model_id"]: row for row in summary["models"]}
        assert by_model["deepseek-v4-pro:0813-cloud"]["prompt_tokens"] == 4200
        assert by_model["deepseek-v4-pro:0813-cloud"]["cached_tokens"] == 3000
        assert by_model["deepseek-v4-pro:0813-cloud"]["completion_tokens"] == 110
    finally:
        rt.close()


@pytest.mark.asyncio
async def test_send_chat_media_delivers_video_and_image_with_range_streaming(tmp_path: Path) -> None:
    from aiohttp.test_utils import TestClient, TestServer
    from jaeger_gateway import ModularGatewayRuntime
    from jaeger_gateway.coordinator import ACTIVE_RUN_CONTEXT

    rt = ModularGatewayRuntime(workspace=tmp_path, state_dir=tmp_path / "state")
    try:
        clip = tmp_path / "demo_render.mp4"
        clip.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"A" * 1024)
        pic = tmp_path / "thumb.png"
        pic.write_bytes(b"\x89PNG\r\n\x1a\n" + b"B" * 256)

        sid = rt.store.main_chat_session()["session_id"]
        ctx: dict[str, Any] = {"session_id": sid, "request_id": "req_media_1", "outbound_media": [], "hub": rt.hub}
        tok = ACTIVE_RUN_CONTEXT.set(ctx)
        try:
            r_vid = rt._send_chat_media_tool({"path": str(clip), "caption": "Wan 2.1 test render"})
            r_img = rt._send_chat_media_tool({"path": str(pic), "caption": "Thumbnail"})
            # Secret store paths fail closed
            r_denied = rt._send_chat_media_tool({"path": str(Path.home() / ".ssh" / "id_ed25519")})
        finally:
            ACTIVE_RUN_CONTEXT.reset(tok)

        assert r_vid["ok"] is True and r_vid["kind"] == "video" and r_vid["mime"] == "video/mp4"
        assert r_img["ok"] is True and r_img["kind"] == "image" and r_img["mime"] == "image/png"
        assert r_denied["ok"] is False
        assert len(ctx["outbound_media"]) == 2

        async with TestClient(TestServer(rt.build_app(serve_ui=False))) as client:
            # Full video fetch
            resp_full = await client.get(r_vid["gateway_url"])
            assert resp_full.status == 200
            assert resp_full.headers["Accept-Ranges"] == "bytes"
            assert resp_full.headers["Content-Type"] == "video/mp4"
            assert len(await resp_full.read()) == clip.stat().st_size

            # Byte-range request (required for iPhone Safari inline video playback)
            resp_range = await client.get(r_vid["gateway_url"], headers={"Range": "bytes=0-15"})
            assert resp_range.status == 206
            assert resp_range.headers["Content-Range"] == f"bytes 0-15/{clip.stat().st_size}"
            assert len(await resp_range.read()) == 16

            # Download query sets attachment disposition
            resp_dl = await client.get(r_img["gateway_url"] + "?download=1")
            assert resp_dl.status == 200
            assert "attachment" in resp_dl.headers.get("Content-Disposition", "")
    finally:
        rt.close()


@pytest.mark.asyncio
async def test_soak_monitor_endpoints_and_unified_state_skills(tmp_path: Path) -> None:
    from aiohttp.test_utils import TestClient, TestServer
    from jaeger_gateway import ModularGatewayRuntime

    rt = ModularGatewayRuntime(workspace=tmp_path / "ws", state_dir=tmp_path / "state")
    (tmp_path / "ws").mkdir(parents=True, exist_ok=True)
    try:
        # Auto-captured skill saves to state_dir (outside git repo) and is searchable + loadable
        skill_md = (
            "---\n"
            "name: auto-rack-render\n"
            "description: Verified ComfyUI render workflow on remote GPU\n"
            "tags:\n"
            "  - auto-captured\n"
            "---\n\n"
            "# auto-rack-render\n\n"
            "Use detached remote_exec then send_chat_media.\n"
        )
        rt._save_auto_skill("auto-rack-render", skill_md)
        assert (tmp_path / "state" / "skills" / "auto-rack-render" / "SKILL.md").is_file()
        assert not (tmp_path / "ws" / "skills" / "auto-rack-render" / "SKILL.md").exists()
        search_res = rt._search_unified_skills(query="ComfyUI render", limit=5)
        assert any(hit["name"] == "auto-rack-render" and hit["source"] == "state" for hit in search_res["results"])
        assert "send_chat_media" in rt._load_unified_skill(name="auto-rack-render")

        async with TestClient(TestServer(rt.build_app(serve_ui=False))) as client:
            r_soak = await client.get("/v1/system/soak")
            assert r_soak.status == 200
            data = await r_soak.json()
            assert data["ok"] is True
            assert data["verdict"] in ("SOAKING", "PASS")
            assert data["target_hours"] == 168.0
            assert data["gates"]["ram_within_32gb"]["budget_gb"] == 32.0
            assert data["gates"]["zero_stuck_tasks"]["ok"] is True

            r_reset = await client.post("/v1/system/soak/reset", json={"target_hours": 168})
            assert r_reset.status == 200
            reset_data = await r_reset.json()
            assert reset_data["ok"] is True
            assert reset_data["report"]["samples"] >= 1

            # Create a character card and promote it to a canonical avatar/v1 pack
            from jaeger_avatar import inspect_avatar_pack
            r_char = await client.post("/v1/characters", json={
                "character_id": "tars_custom",
                "name": "TARS",
                "role": "Witty tactical robotics companion",
                "personality": "Dry humor setting 75%, concise and reliable.",
                "voice_id": "am_adam",
            })
            assert r_char.status == 200
            r_prom = await client.post("/v1/characters/tars_custom/promote-pack")
            assert r_prom.status == 200
            pdata = await r_prom.json()
            assert pdata["ok"] is True
            assert pdata["avatar_id"] == "tars_custom"
            info = inspect_avatar_pack(Path(pdata["pack_dir"]))
            assert info.schema == "avatar/v1"
            assert info.avatar_id == "tars_custom"
            assert rt.characters.get("tars_custom").avatar_pack == "tars_custom"
    finally:
        rt.close()



