"""Tests for silent-run detection, orphan reaping, and Failed work.* failure_reason events."""

from __future__ import annotations

from pathlib import Path

from jaeger_orchestration.assignment_runtime import AssignmentRuntime
from jaeger_orchestration.assignment_states import assignment_to_work_event, reap_orphan_assignments


def test_orphan_reaping_emits_failed_work_event_with_reason(tmp_path: Path) -> None:
    rt = AssignmentRuntime(tmp_path)
    published: list[tuple[str, dict]] = []
    rt.add_change_listener(lambda rec: published.append(assignment_to_work_event(rec)))

    enq = rt.enqueue(assignee="worker_stale", title="Long job", brief="Stall test", requester="sess_1")
    aid = enq.get("assignment_id") or enq["assignment"]["assignment_id"]
    rt.start_execution(aid, agent_id="worker_stale")
    rec = rt.get(aid)
    assert rec is not None

    reaped = reap_orphan_assignments(rt, now=rec.updated_at + 600.0, silent_threshold_s=300.0)
    assert len(reaped) == 1
    finished = [p for name, p in published if name == "work.run.finished"]
    assert finished
    assert finished[-1]["state"] == "Failed"
    assert "Orphaned silent run reaped" in str(finished[-1]["failure_reason"])
