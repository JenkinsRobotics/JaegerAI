"""Tests for Hermes-style sub-agent delegation: isolated context, bounded budgets, structured results."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from jaeger_orchestration.delegation import (
    DelegationContext,
    DelegationRequest,
    ToolBudget,
)
from jaeger_orchestration.orchestrator import SubagentOrchestrator
from jaeger_orchestration.step_run_links import get_step_for_run, list_active_run_links
from jaeger_orchestration.task_board import TaskBoard


class _CaptureLoop:
    def __init__(self, capture: dict[str, Any], result: dict[str, Any]) -> None:
        self._capture = capture
        self._result = result

    def run_turn(
        self,
        prompt: str,
        *,
        max_steps: int = 24,
        max_tool_calls: int = 48,
        max_wall_seconds: float = 300.0,
        allowed_tools: tuple[str, ...] = (),
        denied_tools: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        self._capture["prompt"] = prompt
        self._capture["max_steps"] = max_steps
        self._capture["max_tool_calls"] = max_tool_calls
        self._capture["max_wall_seconds"] = max_wall_seconds
        self._capture["allowed_tools"] = allowed_tools
        self._capture["denied_tools"] = denied_tools
        return dict(self._result)


def test_tool_budget_clamps_and_narrows_for_read_only() -> None:
    raw = ToolBudget(max_steps=999, max_tool_calls=999, max_wall_seconds=99999.0, max_tokens=50)
    bounded = raw.bounded(is_read_only=False)
    assert bounded.max_steps == 100
    assert bounded.max_tool_calls == 200
    assert bounded.max_wall_seconds == 3600.0
    assert bounded.max_tokens == 256

    ro = raw.bounded(is_read_only=True)
    assert ro.max_tool_calls == 48


def test_delegate_runs_with_isolated_context_bounded_budget_structured_result_and_step_link(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path)
    step = board.add_item(title="Audit module", for_bot="auditor", goal_id="goal_audit")
    captured: dict[str, Any] = {}
    delivered: list[dict[str, Any]] = []

    def factory(_child_id: str, _role: str, _profile: Any) -> _CaptureLoop:
        return _CaptureLoop(
            captured,
            {
                "ok": True,
                "verdict": "complete",
                "steps": 3,
                "tool_calls": ["read", "grep"],
                "content": "Found 2 issues in /Users/matthewjenkins/repo",
                "findings": ["Missing timeout", "Unused helper"],
                "artifacts_touched": ["src/mod.py"],
                "verification": {"status": "verified"},
            },
        )

    orch = SubagentOrchestrator(loop_factory=factory, max_workers=2)
    req = DelegationRequest(
        context=DelegationContext(
            task="Inspect mod.py for timeouts",
            role="auditor",
            parent_id="chief",
            goal_id="goal_audit",
            plan_id="goal_audit",
            step_id=step.item_id,
            context_summary="Focus only on network calls in /Users/matthewjenkins/repo",
            allowed_tools=("read", "grep"),
            denied_tools=("shell",),
            workspace_mode="read_only",
        ),
        budget=ToolBudget(max_steps=8, max_tool_calls=12, max_wall_seconds=60.0),
        title="Audit mod.py",
    )

    child_id = orch.delegate(
        req,
        run_link_board=board,
        on_complete=lambda res: delivered.append(dict(res)),
    )
    raw_res = orch.await_result(child_id, timeout=5.0)
    assert raw_res["status"] == "completed"
    assert "[Isolated Handoff Context]" in captured["prompt"]
    assert "matthewjenkins" not in captured["prompt"]
    assert captured["max_steps"] == 8
    assert captured["max_tool_calls"] == 12
    assert captured["allowed_tools"] == ("read", "grep")
    assert captured["denied_tools"] == ("shell",)

    structured = orch.get_delegation_result(child_id)
    assert structured is not None
    assert structured.status == "completed"
    assert structured.step_id == step.item_id
    assert structured.findings == ("Missing timeout", "Unused helper")
    assert structured.artifacts_touched == ("src/mod.py",)
    assert structured.budget_used["steps"] == 3
    assert structured.budget_used["tool_calls"] == 2
    assert "matthewjenkins" not in structured.summary
    assert delivered and delivered[0]["structured_result"]["agent_id"] == child_id

    # Step-run link was created and then settled to completed
    link = get_step_for_run(board, child_id)
    assert link is not None
    assert link["step_id"] == step.item_id
    assert link["status"] == "completed"
    assert list_active_run_links(board) == {}
    orch._pool.shutdown(wait=True)
