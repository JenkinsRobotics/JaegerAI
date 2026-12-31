"""Real-execution regression tests for P1 lifecycle & P2 agent progress aggregation.

Covers:
1. AssignmentRuntime deduplication of active assignments for the same board item.
2. Actionable failure detail and last_error_text retention on loop_halted / failed runs.
3. TaskBoard truthful failure notifications (not mislabeled as canceled), execution_state,
   and list_dependency_blocked_items for downstream waiting items blocked by failed prerequisites.
4. DelegationResult verification_status / evidence_verified distinguishing narrative claims
   from verified tool execution.
5. build_agent_progress grouping multiple concurrent runs under one permanent agent identity.
"""

from __future__ import annotations

from pathlib import Path

from jaeger_contracts import WorkRun, WorkToolCall
from jaeger_orchestration.assignment_runtime import AssignmentRuntime, TurnEvidence
from jaeger_orchestration.delegation import DelegationContext, DelegationResult, ToolBudget
from jaeger_orchestration.plan_supervision import build_agent_progress
from jaeger_orchestration.task_board import TaskBoard


def test_assignment_runtime_dedupes_active_board_item_and_retains_failure_detail(tmp_path: Path) -> None:
    rt = AssignmentRuntime(tmp_path / "runtime.sqlite3")
    r1 = rt.enqueue(
        assignee="alpha",
        title="Implement guard",
        brief="Add guard and run pytest",
        goal_id="goal_1",
        board_item_id="tb_item_1",
    )
    r2 = rt.enqueue(
        assignee="alpha",
        title="Implement guard (duplicate dispatch)",
        brief="Add guard and run pytest",
        goal_id="goal_1",
        board_item_id="tb_item_1",
    )
    assert r1["ok"] is True and not r1.get("deduped")
    assert r2["ok"] is True and r2.get("deduped") is True
    first_id = r1["assignment"]["assignment_id"]
    assert r2["assignment"]["assignment_id"] == first_id

    # Explicit rework creates a new attempt when intended
    r3 = rt.enqueue(
        assignee="alpha",
        title="Implement guard (rework)",
        brief="Rework after review",
        goal_id="goal_1",
        board_item_id="tb_item_1",
        rework=True,
    )
    assert r3["ok"] is True and not r3.get("deduped")
    assert r3["assignment"]["assignment_id"] != first_id

    # Actionable failure retention on loop_halted
    rt.start_execution(first_id)
    settled = rt.record_execution_end(
        first_id,
        verdict="loop_halted",
        content="",
        error="",
        evidence=TurnEvidence(ok_tool_calls=0, failed_tool_calls=3),
    )
    asg = settled["assignment"]
    assert asg["status"] == "failed"
    assert "loop_halted" in str(asg.get("outcome_detail") or "")
    assert "loop_halted" in str(asg.get("last_error_text") or "")


def test_task_board_truthful_failure_notification_execution_state_and_dependency_blocked(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path / "task_board.sqlite3")
    items = board.add_batch(
        [
            {"key": "a", "title": "Upstream build", "for_bot": "alpha", "goal_id": "goal_dep", "task_key": "a"},
            {
                "key": "b",
                "title": "Downstream verify",
                "for_bot": "ares",
                "needs": ["a"],
                "goal_id": "goal_dep",
                "task_key": "b",
            },
            {"key": "c", "title": "Needs owner decision", "for_bot": "alpha", "goal_id": "goal_dep", "task_key": "c"},
        ]
    )
    by_key = {it.task_key: it for it in items}
    item_a = by_key["a"]
    item_b = by_key["b"]
    item_c = by_key["c"]

    # Claim A -> executing
    claimed_a = board.move(item_a.item_id, "take", actor_kind="dispatcher", bot_id="alpha")
    assert claimed_a.execution_state == "executing"
    assert claimed_a.to_dict()["execution_state"] == "executing"

    # Fail A -> truthful notification ("Task failed:", NOT "Task canceled:") + execution_state="failed"
    failed_a = board.move(
        item_a.item_id,
        "failed",
        actor_kind="dispatcher",
        expected_attempt=claimed_a.attempts,
        text="Repeated invalid tool call halted worker",
    )
    assert failed_a.state == "failed"
    assert failed_a.execution_state == "failed"
    assert failed_a.human_status() == "Failed"
    notifs = board.list_notifications(limit=10)
    assert any(n["title"].startswith("Task failed:") for n in notifs)
    assert not any("Task canceled: Upstream build" in n["title"] for n in notifs)

    # Downstream B is still waiting, and list_dependency_blocked_items detects it
    blocked = board.list_dependency_blocked_items(goal_id="goal_dep")
    assert len(blocked) == 1
    assert blocked[0]["item_id"] == item_b.item_id
    assert item_a.item_id in blocked[0]["blocked_by"]

    # Claim C and ask -> execution_state="blocked" (distinct from active executing)
    claimed_c = board.move(item_c.item_id, "take", actor_kind="dispatcher", bot_id="alpha")
    asked_c = board.move(
        item_c.item_id,
        "ask",
        actor_kind="dispatcher",
        expected_attempt=claimed_c.attempts,
        text="Should we migrate legacy rows?",
    )
    assert asked_c.state == "needs_person"
    assert asked_c.execution_state == "blocked"


def test_delegation_result_distinguishes_narrative_claim_from_verified_evidence() -> None:
    ctx = DelegationContext(role="alpha", parent_id="jaeger", task="Implement feature")
    budget = ToolBudget()

    prose_only = DelegationResult.from_raw_result(
        {
            "status": "completed",
            "verdict": "complete",
            "content": "Everything is implemented and production-ready.",
            "steps": 1,
            "tool_calls": [],
        },
        agent_id="sub_alpha_1",
        context=ctx,
        budget=budget,
        elapsed_s=1.2,
    )
    assert prose_only.evidence_verified is False
    assert prose_only.verification_status == "unverified_narrative"

    tools_only = DelegationResult.from_raw_result(
        {
            "status": "completed",
            "verdict": "complete",
            "content": "Inspected files.",
            "steps": 2,
            "tool_calls": [{"name": "read_file", "ok": True}],
        },
        agent_id="sub_alpha_2",
        context=ctx,
        budget=budget,
        elapsed_s=2.0,
    )
    assert tools_only.evidence_verified is False
    assert tools_only.verification_status == "unverified_tools_only"

    claimed = DelegationResult.from_raw_result(
        {
            "status": "completed",
            "verdict": "complete",
            "content": "Implemented fix and tests pass.",
            "steps": 3,
            "tool_calls": [{"name": "edit_file", "ok": True}, {"name": "shell", "ok": True}],
            "verification": {"status": "verified", "checks": ["pytest"]},
        },
        agent_id="sub_alpha_3",
        context=ctx,
        budget=budget,
        elapsed_s=3.5,
    )
    assert claimed.evidence_verified is False
    assert claimed.verification_status == "unverified_tools_only"

    unsigned = DelegationResult.from_raw_result(
        {
            "status": "completed",
            "verdict": "complete",
            "content": "Implemented fix and tests pass.",
            "steps": 3,
            "tool_calls": [{"name": "edit_file", "ok": True}, {"name": "shell", "ok": True}],
            "verification": {"status": "verified", "runs": [{"command": "pytest", "actual_command": "python -m pytest", "exit_code": 0}]},
            "verification_receipt": {"unit_tests_passed": True, "edit_epoch": 1, "commands_run": [
                {"kind": "test", "command": "python -m pytest", "edit_epoch": 1, "ok": True, "exit_code": 0}
            ]},
        },
        agent_id="sub_alpha_3",
        context=ctx,
        budget=budget,
        elapsed_s=3.5,
    )
    # Two matching serialized claims alone can no longer certify execution.
    assert not unsigned.evidence_verified
    assert unsigned.verification_status == "unverified_tools_only"

    stale = DelegationResult.from_raw_result(
        {
            "status": "completed",
            "tool_calls": [{"name": "shell", "ok": True}],
            "verification": {"runs": [{"command": "pytest", "exit_code": 0}]},
            "verification_receipt": {
                "edit_epoch": 2,
                "unit_tests_passed": True,
                "commands_run": [
                    {"command": "pytest", "kind": "test", "ok": True, "exit_code": 0, "edit_epoch": 1}
                ],
            },
        },
        agent_id="sub_alpha_3",
        context=ctx,
        budget=budget,
        elapsed_s=3.5,
    )
    assert not stale.evidence_verified

    failed = DelegationResult.from_raw_result(
        {
            "status": "failed",
            "verdict": "loop_halted",
            "error": "loop_halted",
        },
        agent_id="sub_alpha_4",
        context=ctx,
        budget=budget,
        elapsed_s=4.0,
    )
    assert failed.evidence_verified is False
    assert failed.verification_status == "failed"


def test_build_agent_progress_aggregates_multiple_tasks_under_single_permanent_agent() -> None:
    runs = (
        WorkRun(
            run_id="sub_alpha_aaa",
            kind="subagent",
            agent="alpha",
            session_id="sess_1",
            generation=1,
            status="running",
            task="Fix parser",
            plan_id="plan_1",
            step_id="step_1",
            current_tool=WorkToolCall(
                call_id="c1", tool="edit_file", file="parser.py", summary="edit", started_at=100.0
            ),
            started_at=100.0,
        ),
        WorkRun(
            run_id="sub_alpha_bbb",
            kind="subagent",
            agent="alpha",
            session_id="sess_2",
            generation=1,
            status="running",
            task="Run tests",
            plan_id="plan_1",
            step_id="step_2",
            current_tool=None,
            started_at=105.0,
        ),
        WorkRun(
            run_id="turn_ares_1",
            kind="turn",
            agent="ares",
            session_id="sess_3",
            generation=1,
            status="waiting_approval",
            task="Approve deploy",
            plan_id="",
            step_id="",
            current_tool=None,
            started_at=110.0,
        ),
    )

    views = build_agent_progress(runs, ())
    assert [v.agent for v in views] == ["alpha", "ares"]
    alpha_view = views[0]
    assert alpha_view.active_tasks == 2
    assert alpha_view.worker_ids == ("sub_alpha_aaa", "sub_alpha_bbb")
    assert alpha_view.activity_state == "executing"
    assert alpha_view.current_tool == "edit_file"

    ares_view = views[1]
    assert ares_view.active_tasks == 1
    assert ares_view.activity_state == "blocked"


def test_bound_pytest_execution(tmp_path: Path, monkeypatch) -> None:
    import os
    import subprocess
    import sys

    from jaeger_loop import AgentLoop
    from jaeger_loop.check_binding import CheckBinding, active_check
    from jaeger_models import ReplayModel
    from jaeger_tools import ToolRegistry

    venv_bin = str(Path(sys.executable).parent)
    monkeypatch.setenv("PATH", f"{venv_bin}{os.pathsep}{os.environ.get('PATH', '')}")

    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp_path, check=True)

    git("init", "-q")
    git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "--allow-empty", "-qm", "base")
    test = tmp_path / "test_example.py"
    test.write_text("def test_example(): assert True\n")
    tools = ToolRegistry(workspace=tmp_path)
    tools.register_shell_tool()
    command = "python -m pytest -q test_example.py"
    model = ReplayModel(
        [
            {"tool_calls": [{"name": "shell", "arguments": {"command": command, "cwd": "."}}]},
            *[{"content": "Test completed."}] * 3,
        ]
    )
    binding = CheckBinding("child", tmp_path)
    token = active_check.set(binding)
    try:
        raw = dict(AgentLoop(model=model, tools=tools, workspace=tmp_path).run_turn("Run pytest."))
    finally:
        active_check.reset(token)
    raw["status"] = "completed"

    def settle(agent: str = "child") -> DelegationResult:
        return DelegationResult.from_raw_result(
            raw,
            agent_id=agent,
            context=DelegationContext(role="alpha", parent_id="test", task="Run pytest."),
            budget=ToolBudget(),
            elapsed_s=1,
            trusted_check=binding.validate(),
        )

    verified = settle()
    assert verified.evidence_verified is True, (raw.get("verification"), raw.get("verification_receipt"))
    assert verified.verification_status == "verified"
    assert verified.to_dict()["verified_check"]["command"] == command
    assert not settle("other").evidence_verified
    test.write_text("def test_example(): assert False\n")
    assert not settle().evidence_verified
