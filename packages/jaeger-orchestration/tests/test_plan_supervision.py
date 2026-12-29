"""Tests for Antigravity-style parallel agent supervision and plan approve/steer."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from jaeger_contracts.live_work import LiveWorkSnapshot
from jaeger_orchestration.live_work import LiveWorkSources, build_live_work_snapshot
from jaeger_orchestration.plan_supervision import (
    approve_plan,
    get_plan_supervision,
    steer_plan,
)
from jaeger_orchestration.step_run_links import link_run_to_step, list_active_run_links
from jaeger_orchestration.task_board import TaskBoard


class _FakeOrchestrator:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str, str]] = []

    def send_message(self, sender: str, recipient: str, message: str, *, kind: str = "steer") -> dict[str, Any]:
        self.sent.append((sender, recipient, message, kind))
        return {"ok": True, "delivered_live": True}


def _create_suggested_plan(board: TaskBoard) -> str:
    plan = board.suggest_plan(
        source={"kind": "project", "project_id": "proj_1"},
        title="Parallel Backend + Verify",
        reason="Ship feature cleanly",
        items=[
            {
                "key": "build",
                "title": "Implement API", "brief": "Implement API endpoints",
                "for_bot": "coder",
                "completion": {"artifacts": ["api.py"]},
            },
            {
                "key": "verify",
                "title": "Verify API", "brief": "Verify API endpoints",
                "for_bot": "verifier",
                "needs": ["build"],
                "completion": {"artifacts": ["report.md"]},
            },
        ],
    )
    return str(plan["id"])


def test_approve_and_steer_plan_with_live_subagent_delivery(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path)
    plan_id = _create_suggested_plan(board)

    res = approve_plan(board, plan_id, actor="matthew", note="Looks good", auto_run=True)
    assert res["supervision"]["approval_state"] == "approved"
    assert res["supervision"]["approved_by"] == "matthew"
    assert res["plan"] is not None and res["plan"]["state"] == "active"

    items = board.list_items_for_goals([plan_id])[plan_id]
    build_step = next(i for i in items if i.title == "Implement API")
    link_run_to_step(
        board,
        run_id="sub_coder_123",
        plan_id=plan_id,
        step_id=build_step.item_id,
        agent="coder",
    )

    orch = _FakeOrchestrator()
    steered = steer_plan(
        board,
        plan_id,
        "Keep API backwards compatible",
        actor="matthew",
        orchestrator=orch,
    )
    assert steered["steered_runs"] == ["sub_coder_123"]
    assert steered["delivery_errors"] == []
    assert len(orch.sent) == 1
    assert orch.sent[0] == ("matthew", "sub_coder_123", "Keep API backwards compatible", "steer")

    sup = get_plan_supervision(board, plan_id)
    assert sup["approval_state"] == "steered"
    assert sup["steer_count"] == 1
    assert sup["active_directive"] == "Keep API backwards compatible"


def test_live_work_exposes_explicit_per_agent_progress_without_name_guessing(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path)
    plan_id = _create_suggested_plan(board)
    approve_plan(board, plan_id, actor="owner", auto_run=True)
    items = board.list_items_for_goals([plan_id])[plan_id]
    build_step = next(i for i in items if i.title == "Implement API")

    # Link run with a DIFFERENT agent name than step owner to prove storage link works without name matching
    link_run_to_step(
        board,
        run_id="sub_worker_x",
        plan_id=plan_id,
        step_id=build_step.item_id,
        agent="worker-x",
    )

    snap = build_live_work_snapshot(
        LiveWorkSources(
            module_statuses=lambda: None,
            active_runs=lambda: [],
            subagents=lambda: [{
                "agent_id": "sub_worker_x",
                "role": "worker-x",
                "status": "running",
                "session_id": "sess_wx",
                "task": "Building API",
                "started_at": 100.0,
            }],
            open_tools=lambda sid: [{"call_id": "c1", "tool": "apply_patch", "started_at": 101.0}] if sid == "sess_wx" else [],
            plans=lambda _pid: [{
                "id": plan_id,
                "title": "Parallel Backend + Verify",
                "state": "active",
                "steps": [
                    {
                        "item_id": build_step.item_id,
                        "title": "Implement API", "brief": "Implement API endpoints",
                        "state": "working",
                        "for_bot": "coder",
                    },
                    {
                        "item_id": "step_v",
                        "title": "Verify API", "brief": "Verify API endpoints",
                        "state": "done",
                        "for_bot": "verifier",
                        "verification": {"status": "verified"},
                    },
                ],
            }],
            receipts=lambda _limit: [],
            latest_seq=lambda: 12,
            run_links=lambda: list_active_run_links(board),
            plan_supervision=lambda pid: get_plan_supervision(board, pid),
        )
    )
    assert isinstance(snap, LiveWorkSnapshot)
    payload = snap.to_dict()
    assert payload["plans"][0]["supervision"]["approval_state"] == "approved"

    by_agent = {a["agent"]: a for a in payload["agents"]}
    assert "worker-x" in by_agent
    assert by_agent["worker-x"]["current_step_id"] == build_step.item_id
    assert by_agent["worker-x"]["current_step_title"] == "Implement API"
    assert by_agent["worker-x"]["current_tool"] == "apply_patch"
    assert by_agent["verifier"]["status"] == "idle"
    assert by_agent["verifier"]["steps_done"] == 1
    assert by_agent["verifier"]["progress_fraction"] == 1.0
