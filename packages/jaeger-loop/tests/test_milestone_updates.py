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


def test_task_turn_sends_milestone_rule_without_rewriting_user_prompt(tmp_path) -> None:
    from pathlib import Path

    from jaeger_loop.loop import AgentLoop
    from jaeger_models.router import ReplayModel
    from jaeger_tools.registry import ToolRegistry

    assert isinstance(tmp_path, Path)
    model = ReplayModel([{"content": "Done.", "tool_calls": []}])
    loop = AgentLoop(
        model=model,
        tools=ToolRegistry(workspace=tmp_path),
        system_prompt="You are Jaeger.",
        workspace=tmp_path,
        progressive_tools=False,
    )
    loop.run_turn("Inspect the build output and report the ETA")
    sent = model.calls[0]["messages"]
    assert sent[0]["role"] == "system"
    assert sent[0]["content"] == "You are Jaeger."
    assert sent[-1]["role"] == "user"
    assert sent[-1]["content"].endswith("Inspect the build output and report the ETA")
    assert "<milestone_update_policy>" in sent[-1]["content"]
    milestone = [m for m in sent if "<milestone_update_policy>" in str(m.get("content") or "")]
    assert len(milestone) == 1
    assert "Include a grounded ETA." in milestone[0]["content"]

    greet = ReplayModel([{"content": "Hi.", "tool_calls": []}])
    gloop = AgentLoop(
        model=greet,
        tools=ToolRegistry(workspace=tmp_path),
        system_prompt="You are Jaeger.",
        workspace=tmp_path,
        progressive_tools=False,
    )
    gloop.run_turn("hello")
    gsent = greet.calls[0]["messages"]
    assert not any("<milestone_update_policy>" in str(m.get("content") or "") for m in gsent)
