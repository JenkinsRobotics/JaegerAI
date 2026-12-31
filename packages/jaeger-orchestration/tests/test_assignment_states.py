"""Tests for assignment state machine, evidence gating, orphan reaping, and work.* events."""

from __future__ import annotations

import time
from pathlib import Path

from jaeger_orchestration.assignment_runtime import AssignmentRuntime
from jaeger_orchestration.assignment_states import (
    ASSIGNMENT_STATES,
    assignment_to_api_summary,
    assignment_to_work_event,
    can_transition,
    detect_silent_or_orphan,
    has_completion_evidence,
    map_stored_status,
    reap_orphan_assignments,
)


def test_canonical_states_and_transitions() -> None:
    assert "Planned" in ASSIGNMENT_STATES and "Verifying" in ASSIGNMENT_STATES
    assert map_stored_status("queued") == "Planned"
    assert map_stored_status("running") == "Running"
    assert map_stored_status("running", verifying=True) == "Verifying"
    assert map_stored_status("completed") == "Completed"
    assert map_stored_status("needs_input") == "Waiting"
    assert map_stored_status("failed") == "Failed"
    assert can_transition("Planned", "Running")
    assert can_transition("Running", "Verifying")
    assert can_transition("Verifying", "Completed")
    assert not can_transition("Completed", "Running")


def test_completion_requires_evidence() -> None:
    assert not has_completion_evidence({}, "")
    assert not has_completion_evidence({"steps": 0, "ok_tool_calls": 0}, "done")
    assert has_completion_evidence({"ok_tool_calls": 1}, "")
    assert has_completion_evidence({"evidence_verified": True}, "")
    assert has_completion_evidence({"steps": 2}, "Verified output")


def test_orphan_detection_and_work_events(tmp_path: Path) -> None:
    rt = AssignmentRuntime(tmp_path)
    events: list[tuple[str, dict]] = []
    rt.add_change_listener(lambda rec: events.append(assignment_to_work_event(rec)))
    enq = rt.enqueue(assignee="worker_a", title="Audit", brief="Check files", requester="sess_1")
    aid = enq.get("assignment_id") or enq["assignment"]["assignment_id"]
    rt.start_execution(aid, agent_id="worker_a")
    rec = rt.get(aid)
    assert rec is not None
    summary = assignment_to_api_summary(rec)
    assert summary["state"] == "Running"
    assert summary["roster_status"] == "working"
    assert summary["failure_reason"] is None
    stalled = detect_silent_or_orphan(rec, now=rec.updated_at + 400.0, silent_threshold_s=300.0)
    assert stalled["stalled"] is True
    reaped = reap_orphan_assignments(rt, now=rec.updated_at + 400.0, silent_threshold_s=300.0)
    assert len(reaped) == 1 and reaped[0]["assignment_id"] == aid
    failed_rec = rt.get(aid)
    assert failed_rec is not None
    ev_name, payload = assignment_to_work_event(failed_rec)
    assert ev_name == "work.run.finished"
    assert payload["state"] == "Failed"
    assert payload["failure_reason"]
    assert any(name.startswith("work.run.") for name, _ in events)
