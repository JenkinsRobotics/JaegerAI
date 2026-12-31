"""Tests for WorkerPromotionService: 3 passing jobs over >=2 days + owner-only manual promotion."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from jaeger_orchestration.assignment_runtime import AssignmentRuntime
from jaeger_orchestration.worker_promotion import WorkerPromotionService


def _seed_completed(rt: AssignmentRuntime, *, assignee: str, title: str, finished_at: float, tools: list[str]) -> str:
    enq = rt.enqueue(assignee=assignee, title=title, brief=f"Run {title}", requester="sess_main")
    aid = enq.get("assignment_id") or enq["assignment"]["assignment_id"]
    rt.start_execution(aid, agent_id=assignee)
    rt.record_execution_end(
        aid,
        verdict="complete",
        content="Verified build artifact.",
        evidence={"ok_tool_calls": 2, "steps": 2},
    )
    with sqlite3.connect(str(rt._db)) as conn:
        import json as _j
        conn.execute("UPDATE assignments SET evidence_json = ? WHERE assignment_id = ?", (_j.dumps({"ok_tool_calls": 2, "steps": 2, "allowed_tools": tools, "role_preset": assignee}), aid))
    with sqlite3.connect(str(rt._db)) as conn:
        conn.execute("UPDATE assignments SET finished_at = ?, updated_at = ? WHERE assignment_id = ?", (finished_at, finished_at, aid))
    return aid


def test_no_proposal_before_3_jobs_over_2_days(tmp_path: Path) -> None:
    rt = AssignmentRuntime(tmp_path)
    day0 = 1_700_000_000.0
    day1 = day0 + 86_400.0
    svc = WorkerPromotionService(rt, clock=lambda: day1 + 100.0)

    # 3 jobs on the SAME day -> must NOT propose
    _seed_completed(rt, assignee="qa_worker", title="Audit release #1", finished_at=day0 + 10, tools=["read_file"])
    _seed_completed(rt, assignee="qa_worker", title="Audit release #2", finished_at=day0 + 20, tools=["read_file"])
    _seed_completed(rt, assignee="qa_worker", title="Audit release #3", finished_at=day0 + 30, tools=["read_file"])
    assert svc.list_proposals() == []

    # Move 3rd job to day1 (now 3 passing jobs across 2 distinct days) -> proposal created
    _seed_completed(rt, assignee="qa_worker", title="Audit release #4", finished_at=day1 + 10, tools=["read_file"])
    proposals = svc.list_proposals(status="pending")
    assert len(proposals) == 1
    assert proposals[0]["passing_jobs"] >= 3
    assert proposals[0]["distinct_days"] >= 2

    # Non-owner cannot approve or dismiss
    with pytest.raises(PermissionError):
        svc.approve_proposal(proposals[0]["proposal_id"], actor="worker_a", owner_authenticated=False)
    with pytest.raises(PermissionError):
        svc.dismiss_proposal(proposals[0]["proposal_id"], actor="worker_a", owner_authenticated=False)

    # Owner can approve
    registered: list[dict] = []
    svc_owner = WorkerPromotionService(rt, register_teammate=lambda spec: (registered.append(spec) or spec), clock=lambda: day1 + 200.0)
    approved = svc_owner.approve_proposal(proposals[0]["proposal_id"], actor="owner", owner_authenticated=True, name="QA Steward")
    assert approved["ok"] is True
    assert approved["teammate"]["name"] == "QA Steward"
    assert approved["teammate"]["credentials_copied"] is False
    assert len(registered) == 1


def test_owner_manual_promotion_bypasses_threshold_and_blocks_non_owner(tmp_path: Path) -> None:
    rt = AssignmentRuntime(tmp_path)
    enq = rt.enqueue(assignee="release_helper", title="Cut notes", brief="Draft notes", requester="sess_main")
    aid = enq.get("assignment_id") or enq["assignment"]["assignment_id"]
    svc = WorkerPromotionService(rt)

    with pytest.raises(PermissionError):
        svc.manual_promote(aid, name="Release Bot", actor="jaeger", owner_authenticated=False)

    res = svc.manual_promote(aid, name="Release Bot", role="release_ops", actor="owner", owner_authenticated=True)
    assert res["ok"] is True
    assert res["teammate"]["bot_id"] == "release_bot"
    assert res["teammate"]["linked_assignments"] == [aid]
    assert res["teammate"]["credentials_copied"] is False
