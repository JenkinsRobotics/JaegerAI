"""Acceptance tests for Dispatcher parity behavior 7: milestone updates (Workstream A)."""

from __future__ import annotations

from jaeger_loop.prompt_compiler import compile_prompt
from jaeger_loop.turn_policy import (
    build_milestone_update_rule,
    evaluate_turn_policy,
    should_emit_user_update,
)


def test_should_emit_user_update_filters_small_checkins() -> None:
    assert should_emit_user_update("milestone") is True
    assert should_emit_user_update("blocker") is True
    assert should_emit_user_update("completion") is True
    assert should_emit_user_update("checkin") is False
    assert should_emit_user_update("heartbeat") is False


def test_milestone_policy_compiled_into_direct_task_turns_and_handles_eta() -> None:
    task_no_eta = evaluate_turn_policy("Fix the read budget in loop.py")
    assert task_no_eta.milestone_only_updates is True
    assert task_no_eta.eta_requested is False
    rule = build_milestone_update_rule(task_no_eta)
    assert "skip small check-ins" in rule
    assert "ETA only if asked." in rule

    task_with_eta = evaluate_turn_policy("Fix the read budget in loop.py and tell me the ETA")
    assert task_with_eta.eta_requested is True
    eta_rule = build_milestone_update_rule(task_with_eta)
    assert "Include a grounded ETA." in eta_rule

    compiled_task = compile_prompt(
        "direct",
        prompt="Run the test suite and report ETA",
        base_sections=[("core", "Core rules.")],
        available_tools=("shell",),
    )
    assert any(s.name == "milestone_policy" for s in compiled_task.sections)
    assert "Include a grounded ETA." in compiled_task.text

    compiled_greeting = compile_prompt(
        "direct",
        prompt="hello",
        base_sections=[("core", "Core rules.")],
        available_tools=("shell",),
    )
    assert not any(s.name == "milestone_policy" for s in compiled_greeting.sections)
