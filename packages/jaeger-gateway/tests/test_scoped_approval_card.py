"""Focused unit tests for P1-10 scoped approval card choices and canonical WS respond."""

from __future__ import annotations

from jaeger_gateway.canonical_ws_helpers import approval_row_to_pending_prompt
from jaeger_gateway.contracts.server_requests import ApprovalDecision, ApprovalRequestParams


def test_approval_decision_enum_includes_allow_session() -> None:
    assert ApprovalDecision.ALLOW_SESSION.value == "allow_session"
    params = ApprovalRequestParams(
        prompt_id="ap_1",
        session_id="s_1",
        execution_generation=1,
        tool_name="run_shell",
        summary="Run pytest",
    )
    assert [c.value for c in params.choices] == [
        "approve",
        "allow_session",
        "allow_always",
        "deny",
    ]


def test_approval_row_to_pending_prompt_advertises_scoped_choices() -> None:
    prompt = approval_row_to_pending_prompt({
        "approval_id": "ap_shell_1",
        "session_id": "sess_1",
        "tool_name": "run_shell",
        "prompt": "Run git status",
        "command": "git status",
        "execution_generation": 3,
    })
    assert prompt["approval"]["choices"] == ["approve", "allow_session", "allow_always", "deny"]
    assert prompt["approval"]["command"] == "git status"


def test_approval_row_to_pending_prompt_restricts_schedule_and_worker_choices() -> None:
    sched = approval_row_to_pending_prompt({
        "approval_id": "ap_sched",
        "session_id": "sess_1",
        "tool_name": "schedule-proposal",
        "prompt": "Schedule daily check",
    })
    assert sched["approval"]["choices"] == ["approve", "deny"]

    worker = approval_row_to_pending_prompt({
        "approval_id": "ap_worker",
        "session_id": "sess_1",
        "tool_name": "run_shell",
        "prompt": "[Worker @mac] run deploy",
    })
    assert worker["approval"]["choices"] == ["approve", "deny"]
