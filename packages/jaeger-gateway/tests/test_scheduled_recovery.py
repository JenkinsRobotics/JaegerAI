"""Exercise the real SQLite job owner under duplicate wakes and interrupted settlement."""

import json
import sqlite3
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub
from jaeger_gateway.runtime_modules.scheduled_delivery import (
    ADMISSION_TIMEOUT_S,
    CHECK_INTERVAL_S,
    RUN_TIMEOUT_S,
    check_claims,
)
from jaeger_gateway.runtime_modules.scheduler_service import dispatch_due_scheduled_job
from jaeger_gateway.work_completion import verify_workspace_completion


def runtime(tmp_path, executor):
    store = GatewayStore(tmp_path / "db.sqlite")
    hub = SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=executor)
    return SimpleNamespace(
        store=store,
        hub=hub,
        coordinator=coordinator,
        workspace=tmp_path,
        governor=SimpleNamespace(snapshot=dict),
        _scheduler_stop=threading.Event(),
        _verify_workspace_completion=lambda spec: verify_workspace_completion(
            tmp_path, spec
        ),
    )


def wait_for_job(rt, job_id):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        row = rt.store.get_scheduled_job(job_id)
        if row["status"] not in ("claimed", "pending"):
            return row
        time.sleep(0.01)
    pytest.fail(f"Unsettled job {job_id}")


@pytest.mark.parametrize(
    "policy,expected",
    [
        ({"mode": "skip", "grace_seconds": 30}, []),
        ({"mode": "run_once"}, [60]),
        ({"mode": "catch_up", "max_runs": 3}, [60, 120, 180]),
    ],
)
def test_resume_after_sleep_coalesces_clock_jump_and_competing_wakes(
    tmp_path, monkeypatch, policy, expected
):
    from jaeger_gateway import schedule_repo

    store = GatewayStore(tmp_path / "schedule.sqlite")
    other = GatewayStore(store.db_path)
    sid = store.create_session()["session_id"]
    job = store.create_scheduled_job(
        session_id=sid,
        prompt="Check",
        due_at=60,
        metadata={"missed_runs": policy},
        recurrence={"cron_expr": "* * * * *"},
    )
    # Only the schedule repository's wall clock is simulated. SQLite and the worker clocks are real.
    monkeypatch.setattr(schedule_repo, "time", SimpleNamespace(time=lambda: 3600))
    actual = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for _ in range(5):
            results = list(
                pool.map(
                    lambda owner: owner.claim_due_job(now=3600), [store, other] * 4
                )
            )
            claims = [row for row in results if row]
            if not claims:
                break
            (claim,) = claims
            actual.append(claim["due_at"])

            def finish(owner, job_id=claim["job_id"]):
                return owner.settle_scheduled_job(
                    job_id,
                    status="done",
                    result={"verdict": "complete", "content": "OK"},
                )

            list(pool.map(finish, [store, other] * 4))
    assert actual == expected
    jobs = store.list_series_jobs(job["series_id"])
    assert jobs[-1]["status"] == "pending" and jobs[-1]["due_at"] == 3660
    assert len(store.list_messages(sid)) == max(1, len(expected))
    assert len({row["due_at"] for row in jobs}) == len(jobs)
    assert not store.claim_due_job(now=600)


@pytest.mark.parametrize("recurrence", [{"cron_expr": "* * * * *"}, {"interval_s": 60}])
def test_clock_rollback_while_running_never_repeats_the_occurrence(
    tmp_path, recurrence, monkeypatch
):
    from jaeger_gateway import schedule_repo

    store = GatewayStore(tmp_path / "schedule.sqlite")
    sid = store.create_session()["session_id"]
    job = store.create_scheduled_job(
        session_id=sid, prompt="Check", due_at=3600, recurrence=recurrence
    )
    assert store.claim_due_job(now=3600)
    monkeypatch.setattr(schedule_repo, "time", SimpleNamespace(time=lambda: 60))
    store.settle_scheduled_job(
        job["job_id"], status="done", result={"verdict": "complete"}
    )
    assert store.claim_due_job(now=3600) is None
    assert store.claim_due_job(now=3660)["fire_seq"] == 1


def test_storage_retry_recovers_accepted_result_only_once_in_origin_chat(
    tmp_path, monkeypatch
):
    invocations = []

    def worker(sid, *_):
        invocations.append(sid)
        return {"verdict": "complete", "content": "Fixture completed"}

    rt = runtime(tmp_path, worker)
    try:
        origin = rt.store.create_session()["session_id"]
        main = rt.store.main_chat_session()["session_id"]
        job = rt.store.create_scheduled_job(
            session_id=origin, prompt="Check", due_at=0, recurrence={"interval_s": 3600}
        )
        original = rt.store._job_delivery_locked
        attempts = []
        failed = threading.Event()

        def interrupted(*args):
            attempts.append(1)
            if len(attempts) <= 3:
                if len(attempts) == 3:
                    failed.set()
                raise sqlite3.OperationalError("simulated unavailable storage")
            return original(*args)

        monkeypatch.setattr(rt.store, "_job_delivery_locked", interrupted)
        dispatch_due_scheduled_job(rt)
        assert failed.wait(timeout=3)
        assert not rt.store.list_messages(origin)
        assert len(rt.store.list_series_jobs(job["series_id"])) == 1
        observed = {}
        check_claims(rt, observed, 100)
        check_claims(rt, observed, 100 + CHECK_INTERVAL_S)
        check_claims(rt, observed, 200)
        settled, successor = rt.store.list_series_jobs(job["series_id"])
        assert settled["status"] == "done" and successor["status"] == "pending"
        assert invocations == ["sess_job_" + job["series_id"]]
        assert len(attempts) == 4
        (message,) = GatewayStore(rt.store.db_path).list_messages(origin)
        assert "Fixture completed" in message["content"]
        assert (
            json.loads(settled["result_json"])["delivery"]["message_id"]
            == message["id"]
        )
        (event,) = rt.hub.replay_after(origin)
        assert (
            event["event"] == "scheduled.result"
            and event["payload"]["message_id"] == message["id"]
        )
        assert not rt.store.list_messages(main)
    finally:
        rt.coordinator.close()


def test_stuck_worker_has_bounded_timeout_and_late_receipt_cannot_overwrite_it(
    tmp_path,
):
    started = threading.Event()
    release = threading.Event()
    finished = threading.Event()

    def worker(*_):
        started.set()
        release.wait(timeout=5)
        finished.set()
        return {"verdict": "complete", "content": "late"}

    rt = runtime(tmp_path, worker)
    try:
        origin = rt.store.create_session()["session_id"]
        job = rt.store.create_scheduled_job(
            session_id=origin, prompt="Check", due_at=0, recurrence={"interval_s": 60}
        )
        dispatch_due_scheduled_job(rt)
        assert started.wait(timeout=3)
        observed = {}
        check_claims(rt, observed, 0)
        check_claims(rt, observed, RUN_TIMEOUT_S)
        result = json.loads(wait_for_job(rt, job["job_id"])["result_json"])
        assert result["uncertain"] and result["verdict"] == "timeout"
        mailbox = rt.coordinator.get_active_mailbox("sess_job_" + job["series_id"])
        assert mailbox is not None and mailbox.has_abort()
        release.set()
        assert finished.wait(timeout=2)
    finally:
        release.set()
        rt.coordinator.close()
    assert len(rt.store.list_series_jobs(job["series_id"])) == 1
    (msg,) = rt.store.list_messages(origin)
    assert "timed out" in msg["content"] and "late" not in msg["content"]
    assert rt.store.get_scheduled_job(job["job_id"])["status"] == "failed"


def test_admission_interruption_ends_in_review_without_retry(tmp_path):
    rt = runtime(tmp_path, lambda *_: pytest.fail("No replay"))
    try:
        sid = rt.store.create_session()["session_id"]
        job = rt.store.create_scheduled_job(session_id=sid, prompt="Unknown", due_at=1)
        rt.store.claim_due_job(now=2)
        observed = {}
        check_claims(rt, observed, 100)
        check_claims(rt, observed, 100 + ADMISSION_TIMEOUT_S)
        assert rt.store.get_scheduled_job(job["job_id"])["status"] == "failed"
        assert rt.store.claim_due_job(now=999) is None
        assert len(rt.store.list_messages(sid)) == 1
    finally:
        rt.coordinator.close()


@pytest.mark.parametrize("case", ["nonzero", "always", "unavailable", "expired"])
def test_script_outcomes_and_successors(tmp_path, case):
    rt = runtime(tmp_path, lambda *_: pytest.fail("Unexpected model execution"))
    try:
        sid = rt.store.create_session()["session_id"]
        program = [sys.executable, "-c", "print('healthy')"]
        if case == "unavailable":
            program = [str(tmp_path / "missing-tool")]
        if case == "expired":
            program = [sys.executable, "-c", "import time; time.sleep(10)"]
        proposal = rt.store.propose_scheduled_job(
            sid,
            prompt="Check",
            due_at=0,
            interval_s=3600,
            script={
                "argv": program,
                "wake_on": "nonzero" if case == "nonzero" else "always",
                "timeout_s": 1,
            },
        )
        receipt = rt.store.resolve_approval(
            proposal["approval_id"], decision="approve", allow_schedule_approval=True
        )
        dispatch_due_scheduled_job(rt)
        settled = wait_for_job(rt, receipt["job_id"])
        result = json.loads(settled["result_json"])
        jobs = rt.store.list_series_jobs(settled["series_id"])
        if case in ("unavailable", "expired"):
            assert settled["status"] == "failed" and result["error"]
            assert len(jobs) == 1
        else:
            assert settled["status"] == "done" and result["verdict"] == "complete"
            assert len(jobs) == 2 and jobs[1]["status"] == "pending"
        assert len(rt.store.list_messages(sid)) == (0 if case == "nonzero" else 1)
    finally:
        rt.coordinator.close()
