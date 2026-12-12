"""A delivery failure must not change an already settled worker outcome."""

import pytest
from jaeger_orchestration import SubagentOrchestrator


@pytest.mark.parametrize("failure", ["mailbox", "events", "callback"])
def test_settlement_is_not_retried_or_rewritten_when_delivery_fails(failure, caplog):
    attempts = []

    def deliver(which):
        attempts.append(which)
        if failure == which:
            raise OSError("private-delivery-failure")

    class Mailbox:
        def send(self, *args, **kwargs):
            deliver("mailbox")

    class Events:
        def publish(self, *args, **kwargs):
            deliver("events")

    class Worker:
        def run_turn(self, task):
            attempts.append("run")
            return {"verdict": "complete", "steps": 2, "content": "the recorded result"}

    pool = SubagentOrchestrator(
        loop_factory=lambda *a, **kw: Worker(), events=Events(), mailbox=Mailbox()
    )
    try:
        aid = pool.spawn(
            "worker job", role="review", on_complete=lambda result: deliver("callback")
        )
        result = pool.await_result(aid, timeout=2)
        rec = pool.get_agent(aid)
        assert result["status"] == rec["status"] == "completed"
        assert rec["summary"] == "the recorded result"
        assert attempts == ["run", "mailbox", "events", "callback"]
        assert rec["delivery_failures"] == [failure]
        assert result["delivery_failures"] == [failure]
        assert "private-delivery-failure" not in caplog.text
        assert "OSError" in caplog.text
    finally:
        pool.close()
