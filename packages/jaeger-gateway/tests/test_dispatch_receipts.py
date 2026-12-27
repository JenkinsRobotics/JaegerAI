from types import SimpleNamespace as NS
from unittest.mock import Mock

from jaeger_gateway.runtime_modules import assignment_coordinator as ac
from jaeger_gateway.runtime_modules.reactive_wake_coordinator import (
    ReactiveWakeCoordinator,
)
from jaeger_orchestration import AssignmentRuntime


def runtime(path):
    rt = NS(
        assignments=AssignmentRuntime(path),
        store=NS(dispatch_id="sess_active", get_session=lambda sid: {}),
        governor=NS(snapshot=dict),
        coordinator=NS(submit=Mock()),
        global_bus=Mock(),
        mailbox=Mock(),
    )
    rt.reactive_wake = ReactiveWakeCoordinator(rt)
    return rt


def job(rt, name, reply="resume", finish=True, requester="chief"):
    a = rt.assignments
    key = a.enqueue(
        assignee=name,
        requester=requester,
        title=name,
        brief="check " + name,
        reply=reply,
    )["assignment"]["assignment_id"]
    a.start_execution(key)
    if finish:
        a.record_execution_end(key, verdict="complete", content="result " + name)
    return a.get(key)


def test_independent_delivery(tmp_path):
    rt = runtime(tmp_path)
    job(rt, "busy", finish=False)
    job(rt, "poll", reply="poll")
    job(rt, "silent", reply="none")
    job(rt, "private", requester="sess_elsewhere")
    done = job(rt, "rivet")
    ac._maybe_wake_chief_parent(rt, done)
    rt.coordinator.submit.assert_called_once()
    args, kw = rt.coordinator.submit.call_args
    assert (
        args[0] == "sess_active"
        and "result rivet" in args[1]
        and "result poll" not in args[1]
    )
    assert kw["system_wake"] and not kw["owner_authenticated"]
    assert len(rt.assignments.drain_inbox("chief")) == 1
    assert len(rt.assignments.drain_inbox("sess_elsewhere")) == 1


def test_restart_and_retry(tmp_path):
    rt = runtime(tmp_path)
    job(rt, "rivet")
    rt = runtime(tmp_path)
    rt.store.dispatch_id = "sess_promoted"
    rt.governor.snapshot = lambda: {"estop_active": True}
    ac.retry_chief_wakes(rt)
    rt.coordinator.submit.assert_not_called()
    rt.governor.snapshot = dict
    rt.coordinator.submit.side_effect = RuntimeError("draining")
    ac.retry_chief_wakes(rt)
    first = rt.coordinator.submit.call_args
    assert first.args[0] == "sess_promoted"
    rt.coordinator.submit.side_effect = None
    ac.retry_chief_wakes(rt)
    assert rt.coordinator.submit.call_args == first and first.kwargs["request_id"]
    again = runtime(tmp_path)
    ac.retry_chief_wakes(again)
    again.coordinator.submit.assert_not_called()


def test_replay_after_lost_ack(tmp_path):
    from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub

    calls = []

    def execute(sid, prompt, gen, hub):
        calls.append((sid, prompt))
        return {"ok": True, "content": "reviewed"}

    for attempt in range(2):
        rt = runtime(tmp_path)
        rt.store = GatewayStore(tmp_path / "gateway.db")
        sid = rt.store.main_chat_session()["session_id"]
        rt.coordinator = RunCoordinator(
            store=rt.store, hub=SessionEventHub(), executor=execute
        )
        try:
            if not attempt:
                job(rt, "rivet")
                rt.assignments.acknowledge_chief_wake = Mock(
                    side_effect=RuntimeError("lost ack")
                )
            original = rt.coordinator.submit

            def capture(*args, original=original, **kwargs):
                rid, future = original(*args, **kwargs)
                future.result(timeout=5)
                return rid, future

            rt.coordinator.submit = Mock(side_effect=capture)
            ac.retry_chief_wakes(rt)
            rt.coordinator.submit.assert_called_once()
            assert bool(rt.assignments.pending_chief_wakes()) == (attempt == 0)
            assert len(calls) == 1 and calls[0][0] == sid
        finally:
            rt.coordinator.close()
