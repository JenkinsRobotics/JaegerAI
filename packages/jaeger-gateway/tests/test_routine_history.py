"""H10: routine run history, failure incidents and bounded missed-run catch-up."""

import json
import time
from contextlib import asynccontextmanager

import pytest
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway import (
    GatewayStore,
    RunCoordinator,
    SessionEventHub,
    create_gateway_app,
)
from jaeger_gateway.routine_history import (
    count_missed_slots,
    error_signature,
    failure_type,
)
from jaeger_gateway.store import MAIN_CHAT_SESSION_ID
from jaeger_gateway.tool_workspace import ToolWorkspace

SID = MAIN_CHAT_SESSION_ID
BASE = f"/v1/sessions/{SID}"


def make_store(tmp_path):
    store = GatewayStore(tmp_path / "state.sqlite")
    store.main_chat_session()
    return store


def recurring(store, job_id, *, due_at, interval_s=60.0, missed_runs=None, cron_expr=None):
    recurrence = {"series_id": f"series_{job_id}"}
    if cron_expr:
        recurrence["cron_expr"] = cron_expr
    else:
        recurrence["interval_s"] = interval_s
    metadata = {"missed_runs": missed_runs} if missed_runs else None
    return store.create_scheduled_job(
        session_id=SID, prompt="routine", due_at=due_at, job_id=job_id, recurrence=recurrence, metadata=metadata,
    )


def run_once(store, job_id, status, result, *, now):
    claim = store.claim_due_job(now=now)
    assert claim is not None and claim["job_id"] == job_id, claim
    return store.settle_scheduled_job(job_id, status=status, result=result)


def latest_fire(store, series_id):
    return store.list_series_jobs(series_id)[-1]


def test_error_signature_ignores_durations_and_run_ids():
    a = error_signature("series_x", "Provider timeout after 12s on run_abc123def456")
    b = error_signature("series_x", "provider   TIMEOUT after 30 seconds on run_fff999eee888")
    assert a == b
    assert error_signature("series_y", "Provider timeout after 12s") != a
    assert error_signature("series_x", "HTTP 401 unauthorized") != a
    assert failure_type("HTTP 429 rate limit") == "rate_limit"
    assert failure_type("Gateway restarted while this scheduled job was claimed") == "restart"
    assert failure_type("something odd") == "unknown"


def test_failures_dedupe_into_one_incident_resolve_on_success_and_reopen(tmp_path):
    store = make_store(tmp_path)
    now = time.time()
    recurring(store, "job_a", due_at=now - 1)
    run_once(store, "job_a", "done", {"verdict": "complete", "content": "ok"}, now=now)
    fire = latest_fire(store, "series_job_a")
    run_once(store, fire["job_id"], "failed", {"ok": False, "error": "Provider timeout after 12s"},
             now=fire["due_at"] + 1)
    incidents = store.list_routine_incidents(SID)
    assert len(incidents) == 1
    first = incidents[0]
    assert first["state"] == "open" and first["occurrences"] == 1 and first["failure_type"] == "timeout"
    assert first["routine_key"] == "series_job_a" and first["last_job_id"] == fire["job_id"]
    # A failed recurring fire never spawns a successor, so the routine is stopped until revived.
    assert store.routine_health(SID, ["series_job_a"])["series_job_a"]["state"] == "stopped"

    revived = store.revive_series("series_job_a", SID)
    run_once(store, revived["job_id"], "failed", {"ok": False, "error": "provider timeout after 45 seconds"},
             now=revived["due_at"] + 1)
    incidents = store.list_routine_incidents(SID)
    assert [i["incident_id"] for i in incidents] == [first["incident_id"]]
    assert incidents[0]["occurrences"] == 2
    health = store.routine_health(SID, ["series_job_a"])["series_job_a"]
    assert health["consecutive_failures"] == 2 and health["open_incidents"] == 1

    revived = store.revive_series("series_job_a", SID)
    run_once(store, revived["job_id"], "done", {"verdict": "complete", "content": "back"}, now=revived["due_at"] + 1)
    assert store.list_routine_incidents(SID) == []
    resolved = store.list_routine_incidents(SID, state="resolved")
    assert len(resolved) == 1 and resolved[0]["resolved_at"] and revived["job_id"] in resolved[0]["resolution"]
    health = store.routine_health(SID, ["series_job_a"])["series_job_a"]
    assert health == {**health, "state": "ok", "consecutive_failures": 0, "open_incidents": 0}

    nxt = latest_fire(store, "series_job_a")
    run_once(store, nxt["job_id"], "failed", {"ok": False, "error": "Provider timeout after 3s"}, now=nxt["due_at"] + 1)
    reopened = store.list_routine_incidents(SID)
    assert len(reopened) == 1 and reopened[0]["incident_id"] == first["incident_id"]
    assert reopened[0]["occurrences"] == 3 and reopened[0]["resolved_at"] is None


def test_closed_incident_stays_closed_and_secrets_are_redacted(tmp_path):
    store = make_store(tmp_path)
    now = time.time()
    store.create_scheduled_job(session_id=SID, prompt="p", due_at=now - 1, job_id="job_once")
    secret = "sk-" + "A" * 40
    run_once(store, "job_once", "failed", {"ok": False, "error": f"auth failed with key {secret}"}, now=now)
    [incident] = store.list_routine_incidents(SID)
    assert secret not in incident["error"]
    closed = store.close_routine_incident(SID, incident["incident_id"], note="known outage")
    assert closed["state"] == "closed" and closed["resolution"] == "known outage"
    assert store.close_routine_incident(SID, "inc_missing") is None
    assert store.list_routine_incidents(SID) == []
    assert [i["incident_id"] for i in store.list_routine_incidents(SID, state="closed")] == [incident["incident_id"]]
    with pytest.raises(ValueError):
        store.list_routine_incidents(SID, state="bogus")


def test_run_history_reports_timing_trigger_and_summary(tmp_path):
    store = make_store(tmp_path)
    now = time.time()
    recurring(store, "job_h", due_at=now - 5)
    run_once(store, "job_h", "done", {"verdict": "complete", "content": "first summary"}, now=now)
    history = store.routine_runs(SID, "job_h")
    assert history["routine_key"] == "series_job_h" and history["counts"] == {"done": 1, "pending": 1}
    pending, done = history["runs"]
    assert pending["status"] == "pending" and pending["started_at"] is None and pending["fire_seq"] == 1
    assert done["status"] == "done" and done["summary"] == "first summary" and done["trigger"] == "schedule"
    assert done["lateness_s"] == pytest.approx(5, abs=0.5) and done["duration_s"] is not None
    assert done["verification"] == "not_requested" and done["run_kind"] == "agent"
    assert store.routine_runs(SID, "job_missing") is None
    assert store.routine_runs("sess_other", "job_h") is None


def test_catch_up_books_missed_slots_and_staggers_overdue_routines(tmp_path):
    store = make_store(tmp_path)
    now = time.time()
    for name in ("job_1", "job_2", "job_3", "job_4"):
        recurring(store, name, due_at=now - 3600, interval_s=60.0)
    recurring(store, "job_skip", due_at=now - 600, interval_s=60.0, missed_runs={"mode": "skip", "grace_seconds": 30})
    recurring(store, "job_recent", due_at=now - 10, interval_s=60.0)  # inside the grace window

    preview = store.routine_catch_up_status(SID, now=now)
    assert [p["job_id"] for p in preview["overdue"]] == ["job_1", "job_2", "job_3", "job_4", "job_skip"]
    assert preview["planned"] == []
    assert store.routine_runs(SID, "job_1")["missed"] == []  # preview wrote nothing

    plans = {p["job_id"]: p for p in store.plan_routine_catch_up(now=now)}
    assert set(plans) == {"job_1", "job_2", "job_3", "job_4", "job_skip"}
    assert plans["job_1"]["missed_slots"] == 61 and plans["job_1"]["booked_missed"] == 60
    assert plans["job_1"]["not_before"] is None and plans["job_2"]["not_before"] is None
    assert plans["job_3"]["not_before"] == pytest.approx(now + 60)
    assert plans["job_4"]["not_before"] == pytest.approx(now + 120)
    assert plans["job_skip"]["will_run"] == 0 and plans["job_skip"]["not_before"] is None
    assert plans["job_skip"]["booked_missed"] == plans["job_skip"]["missed_slots"] - 1
    assert store.plan_routine_catch_up(now=now) == []  # idempotent per fire

    missed = store.routine_runs(SID, "job_1")["missed"]
    assert len(missed) == 1 and missed[0]["missed_count"] == 60 and "collapsed" in missed[0]["detail"]

    claimed = []
    for _ in range(8):
        job = store.claim_due_job(now=now)
        if job is not None:
            claimed.append(job["job_id"])
            store.settle_scheduled_job(job["job_id"], status="done", result={"verdict": "complete"})
    # Skip settles at claim time and is never returned; staggered fires wait for not_before.
    assert claimed == ["job_1", "job_2", "job_recent"]
    assert store.get_scheduled_job("job_skip")["status"] == "skipped"
    assert store.claim_due_job(now=now + 30) is None
    third = store.claim_due_job(now=now + 61)
    assert third["job_id"] == "job_3"
    store.settle_scheduled_job("job_3", status="done", result={"verdict": "complete"})

    runs = store.routine_runs(SID, "job_1")["runs"]
    assert runs[1]["trigger"] == "catch_up" and runs[1]["caught_up"] and runs[1]["missed_slots"] == 61
    successor = store.get_scheduled_job(runs[0]["job_id"])
    assert "catch_up" not in json.loads(successor["metadata_json"])
    assert runs[0]["trigger"] == "schedule" and successor["due_at"] > now


def test_cron_catch_up_policy_books_slots_beyond_max_runs(tmp_path):
    store = make_store(tmp_path)
    now = time.time()
    recurring(store, "job_c", due_at=now - 3600, cron_expr="*/10 * * * *",
              missed_runs={"mode": "catch_up", "max_runs": 3})
    job = store.get_scheduled_job("job_c")
    slots, capped = count_missed_slots(job, now)
    assert 6 <= slots <= 7 and not capped
    [plan] = store.plan_routine_catch_up(now=now)
    assert plan["policy"] == "catch_up" and plan["will_run"] == 3 and plan["booked_missed"] == slots - 3


@asynccontextmanager
async def gateway(tmp_path):
    store, hub = GatewayStore(tmp_path / "state"), SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *_: pytest.fail("unexpected execution"))
    try:
        app = create_gateway_app(store=store, hub=hub, coordinator=coordinator, tool_workspace=ToolWorkspace(tmp_path))
        async with TestClient(TestServer(app)) as client:
            yield client, store
    finally:
        coordinator.close()


@pytest.mark.asyncio
async def test_history_incident_and_catch_up_routes_are_owner_local(tmp_path):
    async with gateway(tmp_path) as (client, store):
        store.main_chat_session()
        now = time.time()
        recurring(store, "job_r", due_at=now - 1)
        run_once(store, "job_r", "failed", {"ok": False, "error": "model provider unavailable"}, now=now)
        recurring(store, "job_late", due_at=now - 7200, interval_s=3600.0)

        response = await client.get(f"{BASE}/jobs/job_r/runs?limit=10")
        assert response.status == 200, await response.text()
        body = await response.json()
        assert body["health"]["state"] == "stopped" and body["runs"][0]["status"] == "failed"
        assert body["incidents"][0]["failure_type"] == "agent"
        assert (await client.get(f"{BASE}/jobs/job_missing/runs")).status == 404
        assert (await client.get(f"{BASE}/jobs/job_r/runs?limit=0")).status == 400
        assert (await client.get("/v1/sessions/sess_other/jobs/job_r/runs")).status == 404

        routines = await (await client.get(f"{BASE}/jobs?view=routines")).json()
        by_id = {job["series_id"]: job for job in routines["jobs"]}
        assert by_id["series_job_r"]["health"]["state"] == "stopped"
        assert by_id["series_job_late"]["health"]["state"] == "ok"

        incidents = await (await client.get(f"{BASE}/routine-incidents")).json()
        assert incidents["count"] == 1
        incident_id = incidents["incidents"][0]["incident_id"]
        assert (await client.get(f"{BASE}/routine-incidents?state=nope")).status == 400

        status = await (await client.get(f"{BASE}/routine-catch-up")).json()
        assert [p["job_id"] for p in status["overdue"]] == ["job_late"]
        planned = await (await client.post(f"{BASE}/routine-catch-up", json={})).json()
        assert planned["count"] == 1 and planned["planned"][0]["missed_slots"] == 3
        status = await (await client.get(f"{BASE}/routine-catch-up")).json()
        assert status["overdue"] == [] and [p["job_id"] for p in status["planned"]] == ["job_late"]

        observer = {"Tailscale-User-Login": "observer"}
        for method, path in (
            ("get", f"{BASE}/jobs/job_r/runs"),
            ("get", f"{BASE}/routine-incidents"),
            ("get", f"{BASE}/routine-catch-up"),
            ("post", f"{BASE}/routine-catch-up"),
            ("post", f"{BASE}/routine-incidents/{incident_id}/close"),
        ):
            assert (await getattr(client, method)(path, headers=observer)).status == 403, path
        cross_site = {"Origin": "https://elsewhere.invalid"}
        assert (await client.post(f"{BASE}/routine-incidents/{incident_id}/close", headers=cross_site)).status == 403

        closed = await client.post(f"{BASE}/routine-incidents/{incident_id}/close", json={"note": "seen"})
        assert closed.status == 200 and (await closed.json())["incident"]["state"] == "closed"
        assert (await client.post(f"{BASE}/routine-incidents/inc_nope/close", json={})).status == 404
        assert (await (await client.get(f"{BASE}/routine-incidents")).json())["count"] == 0
