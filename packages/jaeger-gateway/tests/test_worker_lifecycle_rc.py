"""RC regressions using real worker threads, SQLite, and controlled model failures."""
import sqlite3
import threading
import time
from types import SimpleNamespace as NS

import pytest
from jaeger_gateway import GatewayStore
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.runtime_modules import grokbot_team_service as team
from jaeger_gateway.runtime_modules.reactive_wake_coordinator import (
    MAX_REACTIVE_WAKE_DEPTH,
    ReactiveWakeCoordinator,
)
from jaeger_loop import TurnMailbox
from jaeger_orchestration.orchestrator import SubagentOrchestrator


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    workspace = tmp_path / "project"
    workspace.mkdir()
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=workspace)
    try:
        yield rt
    finally:
        rt.close()


@pytest.mark.parametrize("failure", ["empty", "partial"])
def test_failed_follow_up_never_passes(runtime, failure):
    class Incomplete:
        def run_turn(self, prompt):
            return dict(ok=False, verdict="incomplete", content="Partial", error="Test failure")

    def build(*args):
        if failure == "empty":
            raise RuntimeError("Test failure")
        return Incomplete()

    runtime.subagents._loop_factory = build
    store = runtime.follow_ups
    store.schedule(bot_id="fixture", minutes=1, note="Check progress")
    item, = store.claim_due(now=time.time()+120)
    aid = team.dispatch_follow_up(runtime, item)["agent_id"]
    if failure == "empty":
        with pytest.raises(RuntimeError, match="Test failure"):
            runtime.subagents.await_result(aid)
    else:
        runtime.subagents.await_result(aid)
    with sqlite3.connect(store._db) as conn:
        assert conn.execute("SELECT status FROM bot_follow_ups").fetchone() == ("failed",)
    notices = [e["payload"] for e in runtime.global_bus.recent() if e["event"] == "scheduled.result"]
    assert len(notices) == 1 and notices[0]["ok"] is False


def test_queued_stop_skips_construction_and_stays_cancelled():
    started, release = threading.Event(), threading.Event()
    built = []

    class Hold:
        def run_turn(self, prompt, mailbox=None):
            started.set()
            assert release.wait(5)
            return dict(ok=True, verdict="complete", content="OK")

    def build(child, role, profile):
        built.append(role)
        if role == "queued":
            raise RuntimeError("cancelled job entered factory")
        return Hold()

    runner = SubagentOrchestrator(loop_factory=build, mailbox_factory=TurnMailbox, max_workers=1)
    results = []
    try:
        runner.spawn("hold", role="first")
        assert started.wait(3)
        aid = runner.spawn("waiting", role="queued", on_complete=results.append)
        assert runner.cancel(aid)
        release.set()
        assert runner.await_result(aid)["status"] == "cancelled"
        assert built == ["first"]
        assert [r["status"] for r in results] == ["cancelled"]
    finally:
        release.set()
        runner.close()


def test_review_cap_survives_restart(tmp_path):
    path = tmp_path / "reviews.db"
    store = GatewayStore(path)
    sid = store.main_chat_session()["session_id"]
    sent = []
    rt = NS(store=store, governor=NS(snapshot=dict), coordinator=NS(submit=lambda *a, **kw: sent.append(kw)))
    wake = ReactiveWakeCoordinator(rt, debounce_s=60)
    try:
        for i in range(MAX_REACTIVE_WAKE_DEPTH + 1):
            admitted = wake.on_subagent_settled(origin_session=sid, origin=None, spawn_request_id="request",
                agent_id=f"worker{i}", role="worker", title="Task", status="completed",
                verdict="complete", steps=1, summary="done")
            if i == MAX_REACTIVE_WAKE_DEPTH:
                assert not admitted
                break
            timer = wake._timers[sid]
            timer.cancel()
            timer.function(*timer.args)
    finally:
        wake.close()
    rt.store = GatewayStore(path)
    recovered = ReactiveWakeCoordinator(rt, debounce_s=60)
    try:
        recovered.restore_reviews()
        assert not recovered._timers and not recovered.reviews.pending()
        assert len(sent) == MAX_REACTIVE_WAKE_DEPTH
    finally:
        recovered.close()


def test_retention_preserves_slow_worker_and_releases_old_results():
    from jaeger_gateway.runtime_modules.worker_activity import worker_activity

    ready, release = threading.Event(), threading.Event()
    retired = []

    class Child:
        def run_turn(self, prompt):
            if prompt == "slow":
                ready.set()
                assert release.wait(10)
            return dict(ok=True, verdict="complete", content="OK", steps=1)

    runner = SubagentOrchestrator(loop_factory=lambda *args: Child(), max_workers=2,
                                  history_limit=32, on_retire=retired.append)
    rt = NS(subagents=runner, _subagent_meta={}, events=NS(history=lambda aid: []),
            store=NS(get_session=lambda sid: None))
    slow = runner.spawn("slow", role="worker")
    try:
        assert ready.wait(3)
        for _ in range(100):
            runner.await_result(runner.spawn("short", role="worker"))
        view = worker_activity(rt)["subagents"]
        assert len(view) == 25 and view[0]["agent_id"] == slow
        assert runner.active_count() == 1
    finally:
        release.set()
        runner.close()
    assert len(retired) == 69 and slow not in retired
    for cache in (runner._agents, runner._profiles, runner._futures, runner._delegation_results):
        assert len(cache) == 32 and not set(retired).intersection(cache)


def test_worker_detail_shows_only_safe_execution_events(runtime):
    from jaeger_gateway.runtime_modules.worker_activity import worker_activity, worker_detail

    sid = runtime.store.create_session(workspace=str(runtime.workspace))["session_id"]

    class Child:
        def run_turn(self, prompt):
            return {"content": "Checked /Users/private/file", "verdict": "complete", "ok": True}

    runtime.subagents._loop_factory = lambda *args: Child()
    aid = runtime.subagents.spawn("secret prompt", role="worker", title="Review")
    runtime._subagent_meta[aid] = {"origin_session": sid, "planner_model": "planner", "spawn_request_id": "turn-a",
                                   "prior_transcript": "private transcript", "review_pending": True}
    runtime.subagents.await_result(aid)
    activity = worker_activity(runtime)["subagents"][0]
    assert activity["parent_request"] == "turn-a"
    assert "report" not in activity and activity["planner_review"] == "queued"
    detail = worker_detail(runtime, aid)["subagent"]
    assert detail["planner_model"] == "planner" and "Checked" in detail["report"]
    assert "private" not in str(detail) and "secret prompt" not in str(detail)


def test_shutdown_signals_and_drains_cooperative_turns(tmp_path):
    from jaeger_gateway import RunCoordinator, SessionEventHub
    store = GatewayStore(tmp_path / "shutdown.sqlite3")
    sid = store.main_chat_session()["session_id"]
    started = threading.Event()
    stopped = threading.Event()

    def execute(*args):
        mailbox = coordinator.get_active_mailbox(sid)
        started.set()
        if mailbox.abort_event.wait(4):
            stopped.set()
        return {"content": "late completion"}

    coordinator = RunCoordinator(store=store, hub=SessionEventHub(), executor=execute)
    try:
        _, turn = coordinator.submit(sid, "Check shutdown")
        assert started.wait(2)
        coordinator.close()
        assert stopped.is_set() and not coordinator.active_runs()
        outcome = turn.result(timeout=1)
        assert outcome["verdict"] == "interrupted" and "shutdown" in outcome["content"].lower()
    finally:
        coordinator.close()
