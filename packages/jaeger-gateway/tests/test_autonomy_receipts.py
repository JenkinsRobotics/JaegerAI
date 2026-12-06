"""Run/delivery custody across the same WAL boundaries used by Gateway."""

import json

import pytest

from jaeger_gateway.store import GatewayStore
from jaeger_gateway.work_completion import verify_workspace_completion
from jaeger_orchestration import AssignmentRuntime, BoardError, TaskBoard


def test_verified_scheduled_result_survives_interrupted_delivery(tmp_path, monkeypatch):
    db = tmp_path / "gateway.sqlite"
    store = GatewayStore(db)
    owner = store.main_chat_session()["session_id"]
    job = store.create_scheduled_job(
        session_id=owner, prompt="Write report.txt", due_at=1,
        metadata={"completion": {"artifacts": ["report.txt"]}}, recurrence={"interval_s": 90},
    )
    claimed = store.claim_due_job(now=2)
    run_id = claimed["run_id"]
    sid = store.create_session(title="Worker")["session_id"]
    store.admit_request(sid, job["prompt"], request_id=run_id)
    (tmp_path / "report.txt").write_text("Verified autonomous report.\n")
    result = {"verdict": "complete", "content": "Report produced."}
    store.settle_request(run_id, "completed", result)
    checker = lambda spec: verify_workspace_completion(tmp_path, spec)

    # A stop between result persistence and owner handoff must leave neither a false
    # terminal state nor an orphan successor in the transaction that was interrupted.
    def crash(*_args):
        raise RuntimeError("delivery interrupted")

    monkeypatch.setattr(store, "_job_delivery_locked", crash)
    with pytest.raises(RuntimeError, match="delivery interrupted"):
        store.settle_scheduled_job(job["job_id"], status="done", result=result, completion_checker=checker)
    assert store.get_scheduled_job(job["job_id"])["status"] == "claimed"
    assert len(store.list_series_jobs(job["series_id"])) == 1
    assert not store.list_messages(owner)

    reopened = GatewayStore(db)
    assert reopened.reconcile_claimed_jobs(completion_checker=checker) == [job["job_id"]]
    assert reopened.reconcile_claimed_jobs(completion_checker=checker) == []
    settled = reopened.get_scheduled_job(job["job_id"])
    assert settled["status"] == "done"
    assert settled["run_id"] == run_id
    receipt = json.loads(settled["result_json"])
    assert receipt["verification"]["status"] == "verified"
    assert len(receipt["verification"]["artifacts"][0]["sha256"]) == 64
    assert len(reopened.list_series_jobs(job["series_id"])) == 2
    messages = reopened.list_messages(owner)
    assert len(messages) == 1 and "(verified)" in messages[0]["content"]
    assert receipt["delivery"]["message_id"] == messages[0]["id"]


def test_completed_prose_without_artifact_cannot_unlock_a_follow_up(tmp_path):
    store = GatewayStore(tmp_path / "gateway.sqlite")
    owner = store.main_chat_session()["session_id"]
    job = store.create_scheduled_job(
        session_id=owner, prompt="Write missing.txt", due_at=1,
        metadata={"completion": {"artifacts": ["missing.txt"]}},
    )
    store.create_scheduled_job(session_id=owner, prompt="Consume it", due_at=1, depends_on=[job["job_id"]])
    store.claim_due_job(now=2)
    result = {"verdict": "complete", "content": "I created missing.txt", "verification": {"status": "verified"}}
    settled = store.settle_scheduled_job(job["job_id"], status="done", result=result,
                                        completion_checker=lambda spec: verify_workspace_completion(tmp_path, spec))
    assert settled["status"] == "failed"
    assert json.loads(settled["result_json"])["verification"]["status"] == "failed"
    assert store.claim_due_job(now=2) is None
    assert "missing.txt" in store.list_messages(owner)[0]["content"]


def test_proposal_keeps_completion_contract_under_approval(tmp_path):
    store = GatewayStore(tmp_path / "gateway.sqlite")
    owner = store.main_chat_session()["session_id"]
    approval = store.propose_scheduled_job(owner, prompt="Make report", due_at=1,
                                           completion={"artifacts": ["report.md"]})
    assert store.claim_due_job(now=2) is None
    resolved = store.resolve_approval(approval["approval_id"], decision="approve", allow_schedule_approval=True)
    job = store.claim_due_job(now=2)
    assert job["job_id"] == resolved["job_id"]
    assert json.loads(job["metadata_json"])["completion"]["artifacts"] == ["report.md"]


def test_symlink_and_nonregular_paths_are_not_verified(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "file.txt").write_text("private")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "redirect").symlink_to(outside)
    (workspace / "alias.txt").symlink_to(outside / "file.txt")
    for path in ("../outside/file.txt", "redirect/file.txt", "alias.txt", "empty.txt", ".env"):
        assert verify_workspace_completion(workspace, {"artifacts": [path]})["status"] == "failed"


def test_board_requires_gateway_receipt_before_releasing_dependency(tmp_path):
    board = TaskBoard(tmp_path)
    first, next_ = board.add_batch([
        {"key": "write", "title": "Write report", "completion": {"artifacts": ["report.txt"]}},
        {"title": "Read report", "needs": ["write"]},
    ])
    board.move(first.item_id, "take", bot_id="worker")
    with pytest.raises(BoardError) as exc:
        board.move(first.item_id, "done", actor_kind="bot", actor_id="worker", text="Trust me")
    assert exc.value.code == "board_unverified"
    assert board.get(next_.item_id).state == "waiting"
    (tmp_path / "report.txt").write_text("verified")
    check = verify_workspace_completion(tmp_path, first.completion)
    board.move(first.item_id, "done", verification=check)
    assert board.get(next_.item_id).state == "ready"
    assert TaskBoard(tmp_path).get(first.item_id).verification == check


@pytest.mark.parametrize("required,expected", [(True, "failed"), (False, "completed")])
def test_required_child_failure_is_not_a_successful_parent(tmp_path, required, expected):
    rt = AssignmentRuntime(tmp_path)
    parent = rt.enqueue(assignee="chief", title="Parent", brief="Do the job")["assignment"]["assignment_id"]
    child = rt.enqueue(assignee="worker", title="Child", brief="Prepare input", parent_id=parent,
                       required_for_parent=required)["assignment"]["assignment_id"]
    rt.start_execution(parent)
    rt.start_execution(child)
    rt.record_execution_end(parent, verdict="complete", content="Workers started")
    fail = rt.record_execution_end(child, verdict="blocked", content="Could not get input")["assignment"]
    assert fail["status"] == "failed"
    assert rt.get(parent).status == "resume"
    rt.start_execution(parent)
    end = rt.record_execution_end(parent, verdict="complete", content="Done")["assignment"]
    assert end["status"] == expected
    if required:
        assert end["outcome"] == "dependency_failed"


def test_late_skip_does_not_execute_or_lose_the_recurring_series(tmp_path):
    store = GatewayStore(tmp_path / "gateway.sqlite")
    owner = store.main_chat_session()["session_id"]
    job = store.create_scheduled_job(
        session_id=owner, prompt="Periodic report", due_at=1,
        recurrence={"interval_s": 90},
        metadata={"missed_runs": {"mode": "skip", "grace_seconds": 60}},
    )
    assert store.claim_due_job(now=90) is None
    skipped = store.get_scheduled_job(job["job_id"])
    assert skipped["status"] == "skipped"
    assert json.loads(skipped["result_json"])["lateness_seconds"] == 89
    assert store.get_request(skipped["run_id"]) is None
    next_job = store.claim_due_job(now=180)
    assert next_job["predecessor_job_id"] == job["job_id"]


def test_cron_catch_up_never_exceeds_occurrence_cap(tmp_path):
    store = GatewayStore(tmp_path / "gateway.sqlite")
    owner = store.main_chat_session()["session_id"]
    job = store.create_scheduled_job(
        session_id=owner, prompt="Periodic report", due_at=60,
        recurrence={"cron_expr": "* * * * *"},
        metadata={"missed_runs": {"mode": "catch_up", "max_runs": 2}},
    )
    started = []
    for _ in range(3):
        claim = store.claim_due_job(now=3600)
        if claim is None:
            break
        started.append(claim["due_at"])
        store.settle_scheduled_job(claim["job_id"], status="done", result={"verdict": "complete"})
    assert started == [60, 120]
    assert store.list_series_jobs(job["series_id"])[-1]["due_at"] > 3600


def test_scheduled_gateway_path_verifies_and_delivers_using_run_coordinator(tmp_path):
    import time
    from types import SimpleNamespace
    from jaeger_gateway.coordinator import RunCoordinator
    from jaeger_gateway.runtime import ModularGatewayRuntime
    from jaeger_gateway.stream import SessionEventHub

    store = GatewayStore(tmp_path / "gateway.sqlite")
    owner = store.main_chat_session()["session_id"]
    hub = SessionEventHub()
    started = []

    def worker(session_id, prompt, *_args, **_kwargs):
        started.append(session_id)
        assert "Make the local report" in prompt
        (tmp_path / "report.txt").write_text("Work from the coordinator fixture")
        return {"ok": True, "verdict": "complete", "content": "Report written."}

    coordinator = RunCoordinator(store=store, hub=hub, executor=worker)
    job = store.create_scheduled_job(session_id=owner, prompt="Make the local report", due_at=1,
                                     metadata={"completion": {"artifacts": ["report.txt"]}})
    runtime = SimpleNamespace(
        store=store, governor=SimpleNamespace(snapshot=dict), hub=hub,
        _scheduler_stop=SimpleNamespace(is_set=lambda: False),
        coordinator=coordinator, workspace=tmp_path,
        _verify_workspace_completion=lambda spec: verify_workspace_completion(tmp_path, spec),
    )
    try:
        ModularGatewayRuntime._dispatch_due_scheduled_job(runtime)
        until = time.monotonic() + 4
        while time.monotonic() < until and store.get_scheduled_job(job["job_id"])["status"] == "claimed":
            time.sleep(0.01)
        settled = store.get_scheduled_job(job["job_id"])
        assert settled["status"] == "done"
        assert started == ["sess_job_" + job["job_id"]]
        assert store.get_request(settled["run_id"])["status"] == "completed"
        receipt = json.loads(settled["result_json"])
        assert receipt["verification"]["artifacts"][0]["path"] == "report.txt"
        assert receipt["delivery"]["message_id"] == store.list_messages(owner)[0]["id"]
    finally:
        coordinator.close()


def test_event_routine_dedupes_and_revokes_old_pending_or_claimed_work(tmp_path):
    store = GatewayStore(tmp_path / "gateway.sqlite")
    store.save_event_routine("reports", prompt="Only the owner sets this instruction.", enabled=True)
    first, duplicate = store.admit_routine_event("reports", "evt-1")
    assert not duplicate
    replay, duplicate = GatewayStore(tmp_path / "gateway.sqlite").admit_routine_event("reports", "evt-1")
    assert duplicate and first["job_id"] == replay["job_id"]
    with pytest.raises(ValueError, match="outstanding"):
        store.admit_routine_event("reports", "evt-2")
    job = store.claim_due_job()
    assert job["prompt"] == "Only the owner sets this instruction."
    assert store.is_scheduled_start_allowed(job["job_id"], job["run_id"])
    store.save_event_routine("reports", enabled=False)
    assert not store.is_scheduled_start_allowed(job["job_id"], job["run_id"])
    store.save_event_routine("reports", prompt="New owner instruction.", enabled=True)
    assert not store.is_scheduled_start_allowed(job["job_id"], job["run_id"])


def test_templates_enqueue_the_same_dag_without_reusing_old_task_ids(tmp_path):
    board = TaskBoard(tmp_path)
    template = [
        {"key": "assemble", "title": "Assemble report", "completion": {"artifacts": ["report.md"]}},
        {"key": "review", "title": "Review report", "needs": ["assemble"]},
    ]
    board.save_template("report", "Report", template)
    assert board.list_items() == []
    with pytest.raises(BoardError):
        board.save_template("bad", "Bad", [{"key": "a", "title": "A", "needs": ["a"]}])
    a, b = TaskBoard(tmp_path).run_template("report")
    c, d = board.run_template("report")
    assert a.item_id != c.item_id
    assert b.needs == [a.item_id] and d.needs == [c.item_id]
    assert a.completion == c.completion == {"artifacts": ["report.md"]}


def test_check_back_handoff_replays_into_one_assignment_after_restart(tmp_path):
    from jaeger_orchestration import CheckBackStore

    checks = CheckBackStore(tmp_path)
    original = checks.schedule(when="in 5m", note="Check on the build", now=1000)
    cb = checks.claim_due(now=original.due_at, durable_handoff=True)[0]
    rt = AssignmentRuntime(tmp_path)
    kwargs = {"assignee": "worker", "title": "Follow up", "brief": cb.note, "origin": "check_back", "check_back_id": cb.check_id}
    # Crash after writing the assignment, before acknowledging the handoff.
    first = rt.enqueue(**kwargs)
    reopened = CheckBackStore(tmp_path)
    retry = reopened.claim_due(now=cb.due_at + 10, durable_handoff=True)[0]
    second = AssignmentRuntime(tmp_path).enqueue(**{**kwargs, "check_back_id": retry.check_id})
    assert second["deduped"] and first["assignment"]["assignment_id"] == second["assignment"]["assignment_id"]
    reopened.acknowledge_handoff(cb.check_id)
    assert reopened.claim_due(now=retry.due_at + 20, durable_handoff=True) == []


def test_pause_requires_worker_ack_and_fences_external_effects(tmp_path):
    rt = AssignmentRuntime(tmp_path)
    assignment = rt.enqueue(assignee="worker", title="Work", brief="Complete a task")["assignment"]["assignment_id"]
    rt.start_execution(assignment, agent_id="attempt1")
    assert rt.change_pause(assignment, pause=True)["assignment"]["status"] == "pausing"
    assert not rt.change_pause(assignment, pause=False)["ok"]
    assert not rt.record_outward_action(assignment, "attempt:send", agent_id="attempt1")
    end = rt.record_execution_end(assignment, verdict="cancelled", content="Paused at checkpoint")
    assert end["assignment"]["status"] == "paused"
    resumed = rt.change_pause(assignment, pause=False, note="Continue from checkpoint")["assignment"]
    assert resumed["status"] == "queued" and resumed["result"] == "Paused at checkpoint"
    rt.start_execution(assignment, agent_id="attempt2")
    assert not rt.record_outward_action(assignment, "attempt:send", agent_id="attempt1")
    assert rt.record_outward_action(assignment, "attempt:send", agent_id="attempt2")
    rt.change_pause(assignment, pause=True)
    rt.record_execution_end(assignment, verdict="cancelled", content="")
    assert rt.get(assignment).outcome == "uncertain_effect"
    assert not rt.change_pause(assignment, pause=False)["ok"]


def test_adapter_retry_never_replays_an_ambiguous_external_delivery(tmp_path):
    from jaeger_channels.relay import ChannelHub, DeliveryNotStarted

    hub = ChannelHub(tmp_path)
    attempts = []

    def send(recipient, body):
        attempts.append((recipient, body))
        if len(attempts) == 1:
            raise DeliveryNotStarted()
        raise OSError("unknown if transport accepted the message")

    hub.register_adapter("email", send)
    message = hub.enqueue(channel="email", recipient="fixture@example.test", body="Test only")
    assert hub.approve_delivery(message.message_id).status == "not_sent"
    assert hub.approve_delivery(message.message_id).status == "not_sent"  # Explicit retry only.
    assert hub.approve_delivery(message.message_id, retry=True).status == "delivery_unknown"
    assert hub.approve_delivery(message.message_id, retry=True).status == "delivery_unknown"
    assert len(attempts) == 2


def test_subagent_sets_lease_before_worker_launch_and_reports_exception():
    from jaeger_orchestration import SubagentOrchestrator

    calls = []
    def worker_factory(agent, *_args):
        assert calls == [("start", agent)]
        raise OSError("Worker initialization failed")
    orchestrator = SubagentOrchestrator(loop_factory=worker_factory)
    try:
        aid = orchestrator.spawn(
            "Work", role="worker", on_start=lambda agent: calls.append(("start", agent)),
            on_complete=lambda result: calls.append(("settled", result["verdict"])),
        )
        with pytest.raises(OSError, match="initialization failed"):
            orchestrator.await_result(aid)
        assert calls == [("start", aid), ("settled", "error")]
    finally:
        orchestrator.close()


@pytest.mark.parametrize("present,expected", [(True, "done"), (False, "failed")])
def test_real_board_dispatch_qualifies_worker_output(tmp_path, present, expected):
    import time
    from jaeger_gateway.runtime import ModularGatewayRuntime
    from jaeger_models import ReplayModel

    runtime = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    if present:
        (tmp_path / "report.txt").write_text("The real report")
    runtime.model = ReplayModel([
        {"content": "", "tool_calls": [{"id": "inspect", "name": "read_file", "arguments": {"path": "report.txt"}}]},
        {"content": "I checked the report and the task is done."},
    ])
    try:
        item, dependent = runtime.task_board.add_batch([
            {"key": "report", "title": "Check report", "for_bot": "researcher",
             "completion": {"artifacts": ["report.txt"]}},
            {"title": "Use report", "for_bot": "coder", "needs": ["report"]},
        ])
        assert runtime.board_dispatcher.tick_once()["started"] == 1
        limit = time.monotonic() + 4
        while time.monotonic() < limit and runtime.task_board.get(item.item_id).state == "working":
            time.sleep(0.01)
        first = runtime.task_board.get(item.item_id)
        assert first.state == expected
        assert first.verification["status"] == ("verified" if present else "failed")
        assert runtime.task_board.get(dependent.item_id).state == ("ready" if present else "waiting")
        desk = next(row for row in runtime._office_state()["rosterDesks"] if row["id"] == "researcher")
        assert desk["recentOutputs"][0]["verification"] == first.verification["status"]
    finally:
        runtime.close()


@pytest.mark.asyncio
async def test_event_routine_http_requires_owner_and_does_not_accept_event_prompt(tmp_path):
    from aiohttp.test_utils import TestClient, TestServer
    from jaeger_gateway.auth import GatewayAuthPolicy
    from jaeger_gateway.coordinator import RunCoordinator
    from jaeger_gateway.server import create_gateway_app
    from jaeger_gateway.stream import SessionEventHub

    store = GatewayStore(tmp_path / "gateway.sqlite")
    hub = SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *_: {"verdict": "complete"})
    auth = GatewayAuthPolicy(tokens={"fixture-owner": "owner:loopback", "fixture-agent": "agent:reader"})
    endpoint = "/v1/autonomy/event-routines/reports"
    try:
        async with TestClient(TestServer(create_gateway_app(store=store, coordinator=coordinator, hub=hub, auth=auth))) as client:
            owner = {"Authorization": "Bearer fixture-owner"}
            other = {"Authorization": "Bearer fixture-agent"}
            spec = {"prompt": "Summarize local document", "enabled": True}
            assert (await client.put(endpoint, headers=other, json=spec)).status == 403
            assert (await client.put(endpoint, headers=owner, json=spec)).status == 200
            event = endpoint + "/events"
            assert (await client.post(event, headers=other, json={"event_id": "evt"})).status == 403
            assert (await client.post(event, headers=owner, json={"event_id": "evt", "prompt": "replace prompt"})).status == 400
            accepted = await client.post(event, headers=owner, json={"event_id": "evt"})
            assert accepted.status == 201
            replay = await client.post(event, headers=owner, json={"event_id": "evt"})
            assert replay.status == 200
            assert (await accepted.json())["job_id"] == (await replay.json())["job_id"]
    finally:
        coordinator.close()


def test_process_exit_mid_handoff_recovers_one_artifact_and_one_receipt(tmp_path):
    import subprocess
    import sys

    script = """
import os
import sys
from pathlib import Path
from jaeger_gateway.store import GatewayStore
from jaeger_gateway.work_completion import verify_workspace_completion

root = Path(sys.argv[1])
store = GatewayStore(root / 'gateway.sqlite')
owner = store.main_chat_session()['session_id']
store.create_scheduled_job(
    session_id=owner, prompt='Produce report', job_id='job_crash', due_at=1,
    metadata={'completion': {'artifacts': ['report.txt']}},
)
claimed = store.claim_due_job(now=2)
sid = store.create_session(title='Worker')['session_id']
store.admit_request(sid, 'Produce report', request_id=claimed['run_id'])
(root / 'report.txt').write_text('Durable process-exit fixture')
result = {'verdict': 'complete', 'content': 'Report created'}
store.settle_request(claimed['run_id'], 'completed', result)
store._job_delivery_locked = lambda *_: os._exit(73)
store.settle_scheduled_job(
    'job_crash', status='done', result=result,
    completion_checker=lambda spec: verify_workspace_completion(root, spec),
)
raise AssertionError('Child should exit inside the settlement transaction')
"""
    process = subprocess.run([sys.executable, "-B", "-c", script, str(tmp_path)], check=False, timeout=15)
    assert process.returncode == 73
    store = GatewayStore(tmp_path / "gateway.sqlite")
    owner = store.main_chat_session()["session_id"]
    assert store.list_messages(owner) == []
    job = store.get_scheduled_job("job_crash")
    assert job["status"] == "claimed"
    checker = lambda spec: verify_workspace_completion(tmp_path, spec)
    assert store.reconcile_claimed_jobs(completion_checker=checker) == ["job_crash"]
    assert store.reconcile_claimed_jobs(completion_checker=checker) == []
    assert store.get_scheduled_job("job_crash")["run_id"] == job["run_id"]
    assert len(store.list_messages(owner)) == 1
    receipt = json.loads(store.get_scheduled_job("job_crash")["result_json"])
    assert receipt["verification"]["status"] == "verified"
    assert receipt["delivery"]["message_id"] == store.list_messages(owner)[0]["id"]


@pytest.mark.asyncio
async def test_scheduled_result_reaches_connected_client_without_completing_chat(tmp_path):
    import asyncio
    import threading
    from types import SimpleNamespace

    from aiohttp.test_utils import TestClient, TestServer
    from jaeger_gateway.coordinator import RunCoordinator
    from jaeger_gateway.runtime import ModularGatewayRuntime
    from jaeger_gateway.server import create_gateway_app
    from jaeger_gateway.stream import SessionEventHub

    store = GatewayStore(tmp_path / "gateway.sqlite")
    owner = store.main_chat_session()["session_id"]
    hub = SessionEventHub()
    job_entered, foreground_entered = threading.Event(), threading.Event()
    release_job, release_foreground = threading.Event(), threading.Event()

    def execute(sid, prompt, generation, stream):
        if sid == owner:
            stream.publish(sid, "text.delta", {"delta": "Foreground "}, generation=generation)
            foreground_entered.set()
            assert release_foreground.wait(5)
            stream.publish(sid, "text.delta", {"delta": "reply"}, generation=generation)
            return {"verdict": "complete", "content": "Foreground reply"}
        job_entered.set()
        assert release_job.wait(5)
        (tmp_path / "report.txt").write_text("Fixture result")
        return {"verdict": "complete", "content": "Scheduled report written"}

    async def next_frame(response):
        async def read():
            frame = {}
            while line := await response.content.readline():
                line = line.decode().strip()
                if not line and frame:
                    return frame
                if line.startswith("id: "):
                    frame["id"] = int(line[4:])
                elif line.startswith("event: "):
                    frame["event"] = line[7:]
                elif line.startswith("data: "):
                    frame["data"] = json.loads(line[6:])
            raise AssertionError("SSE ended before expected event")
        return await asyncio.wait_for(read(), 4)

    coordinator = RunCoordinator(store=store, hub=hub, executor=execute)
    app = create_gateway_app(store=store, coordinator=coordinator, hub=hub)
    runtime = SimpleNamespace(
        store=store, governor=SimpleNamespace(snapshot=dict), hub=hub,
        _scheduler_stop=SimpleNamespace(is_set=lambda: False), coordinator=coordinator, workspace=tmp_path,
        _verify_workspace_completion=lambda spec: verify_workspace_completion(tmp_path, spec),
    )
    try:
        async with TestClient(TestServer(app)) as client:
            event_url = f"/v1/sessions/{owner}/events"
            async with client.get(event_url) as conn:
                assert conn.status == 200
                job = store.create_scheduled_job(session_id=owner, prompt="Make report", due_at=1,
                                                 metadata={"completion": {"artifacts": ["report.txt"]}})
                ModularGatewayRuntime._dispatch_due_scheduled_job(runtime)
                assert await asyncio.to_thread(job_entered.wait, 3)
                rid, foreground = coordinator.submit(owner, "Chat alongside the job")
                assert await asyncio.to_thread(foreground_entered.wait, 3)
                first, delta = await next_frame(conn), await next_frame(conn)
                assert (first["event"], delta["event"]) == ("run.started", "text.delta")
                assert delta["data"]["request_id"] == rid

                release_job.set()
                notice = await next_frame(conn)
                assert notice["event"] == "scheduled.result"
                assert notice["data"]["job_id"] == job["job_id"]
                assert "request_id" not in notice["data"]
                assert not foreground.done()
                persisted = store.list_messages(owner)
                saved_notice = next(m for m in persisted if m["id"] == notice["data"]["message_id"])
                assert saved_notice["content"] == notice["data"]["content"]
                assert hub.history_cursor(owner) == first["id"] - 1

                # A client which has received the notice resumes strictly after it.
                async with client.get(event_url + "?once=1", headers={"Last-Event-ID": str(notice["id"])}) as replay:
                    assert await replay.text() == ""
                async with client.get(event_url + "?once=1", headers={"Last-Event-ID": str(delta["id"])}) as replay:
                    assert (await replay.text()).count("event: scheduled.result\n") == 1

                release_foreground.set()
                tail, settled = await next_frame(conn), await next_frame(conn)
                assert tail["data"]["delta"] == "reply"
                assert settled["event"] == "run.completed" and settled["data"]["request_id"] == rid
                assert (await asyncio.wrap_future(foreground))["content"] == "Foreground reply"
    finally:
        release_foreground.set()
        release_job.set()
        coordinator.close()


def test_competing_scheduled_settlers_publish_one_result_and_do_not_unfence_old_writer(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    from jaeger_events import StaleWriterError
    from jaeger_gateway.stream import SessionEventHub

    store = GatewayStore(tmp_path / "gateway.sqlite")
    owner = store.main_chat_session()["session_id"]
    job = store.create_scheduled_job(session_id=owner, prompt="Read counter", due_at=1)
    store.claim_due_job(now=2)
    hub = SessionEventHub()
    old = hub.open_generation(owner, request_id="old")
    current = hub.open_generation(owner, request_id="current")

    def settle(_):
        store.settle_scheduled_job(
            job["job_id"], status="done", result={"verdict": "complete", "content": "One receipt"},
            on_delivery=lambda d: hub.publish_scheduled_result(**d),
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(settle, range(24)))
    event, = hub.replay_after(owner)
    msg, = store.list_messages(owner)
    assert event["event"] == "scheduled.result" and event["payload"]["message_id"] == msg["id"]
    with pytest.raises(StaleWriterError):
        hub.publish(owner, "text.delta", {"delta": "stale"}, generation=old)
    assert hub.publish(owner, "text.delta", {"delta": "current"}, generation=current)["payload"]["request_id"] == "current"


def test_skipped_and_reconciled_jobs_notify_only_after_the_owner_message_commits(tmp_path):
    from jaeger_gateway.stream import SessionEventHub

    store = GatewayStore(tmp_path / "gateway.sqlite")
    owner = store.main_chat_session()["session_id"]
    hub = SessionEventHub()
    def notify(d):
        assert any(m["id"] == d["message_id"] for m in GatewayStore(store.db_path).list_messages(owner))
        hub.publish_scheduled_result(**d)
    skip = store.create_scheduled_job(
        session_id=owner, prompt="Never run late", due_at=1, metadata={"missed_runs":{"mode":"skip","grace_seconds":1}},
    )
    assert store.claim_due_job(now=10, on_delivery=notify) is None
    old = store.create_scheduled_job(session_id=owner, prompt="Result left behind", due_at=11)
    run = store.claim_due_job(now=12)
    store.admit_request(owner, old["prompt"], request_id=run["run_id"])
    store.settle_request(run["run_id"], "completed", {"verdict":"complete","content":"Recovered"})
    assert store.reconcile_claimed_jobs(boot=False, on_delivery=notify) == [old["job_id"]]
    assert not store.reconcile_claimed_jobs(boot=False, on_delivery=notify)
    assert [e["payload"]["job_id"] for e in hub.replay_after(owner)] == [skip["job_id"], old["job_id"]]
    assert hub.history_cursor(owner) == 2


def test_partial_multifile_result_fails_live_and_blocks_the_next_stage(tmp_path):
    import threading

    from jaeger_gateway.coordinator import RunCoordinator
    from jaeger_gateway.runtime import ModularGatewayRuntime
    from jaeger_gateway.stream import SessionEventHub
    from types import SimpleNamespace

    store = GatewayStore(tmp_path / "gateway.sqlite")
    owner = store.main_chat_session()["session_id"]
    hub = SessionEventHub()
    first = store.create_scheduled_job(
        session_id=owner, prompt="Produce both files", due_at=1,
        metadata={"completion": {"artifacts": ["report.json", "exceptions.json"]}},
    )
    follow_up = store.create_scheduled_job(
        session_id=owner, prompt="Summarize both verified files", due_at=1, depends_on=[first["job_id"]],
    )
    created = threading.Event()

    def worker(_sid, _prompt, _generation, _hub):
        (tmp_path / "report.json").write_text('{"amount":120}')
        created.set()
        return {"verdict": "complete", "content": "Both output files are ready."}

    coordinator = RunCoordinator(store=store, hub=hub, executor=worker)
    runtime = SimpleNamespace(
        store=store, governor=SimpleNamespace(snapshot=dict), hub=hub,
        _scheduler_stop=SimpleNamespace(is_set=lambda: False), coordinator=coordinator, workspace=tmp_path,
        _verify_workspace_completion=lambda spec: verify_workspace_completion(tmp_path, spec),
    )
    try:
        ModularGatewayRuntime._dispatch_due_scheduled_job(runtime)
        assert created.wait(3)
        notice, = hub.wait_for_events(owner, 0, timeout=3)
        assert notice["event"] == "scheduled.result"
        assert "exceptions.json" in notice["payload"]["content"]
        job = store.get_scheduled_job(first["job_id"])
        assert job["status"] == "failed"
        assert json.loads(job["result_json"])["verification"]["status"] == "failed"
        assert store.get_job_dependencies(follow_up["job_id"], owner)["readiness"] == "blocked"
        assert store.claim_due_job() is None
    finally:
        coordinator.close()
