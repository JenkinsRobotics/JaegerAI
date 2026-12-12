"""Regression tests for check_back yielding, shell poll loop breaking, and nested-arg recovery."""

from __future__ import annotations

from pathlib import Path

import pytest
from jaeger_authority import PolicyEngine, UnconfinedSandbox
from jaeger_contracts import ToolResult
from jaeger_loop import AgentLoop, TurnVerdict
from jaeger_models import ReplayModel
from jaeger_reliability import ReliabilityEngine
from jaeger_tools import ToolRegistry, ToolSpec


@pytest.mark.parametrize("summary", [True, False])
def test_check_back_stops_foreground_polling_loop(tmp_path: Path, summary: bool) -> None:
    """If a model schedules check_back and keeps polling shell / check_back, the loop must force synthesis quickly."""
    tools = ToolRegistry(workspace=tmp_path, policy=PolicyEngine(), sandbox=UnconfinedSandbox())
    tools.register_shell_tool()
    tools.register(
        ToolSpec(
            name="check_back",
            description="Schedule a delayed check-back.",
            schema={"type": "object", "properties": {"when": {"type": "string"}, "note": {"type": "string"}}, "required": ["when", "note"]},
            handler=lambda args: ToolResult("check_back", True, '{"ok": true, "yield_turn": true}'),
            read_only=False,
            tier="write_local",
        )
    )

    # Simulate the exact 34-step runaway bug: check_back followed by repeated shell polls & repeat check_backs
    responses = [
        {"tool_calls": [{"id": "c1", "name": "check_back", "arguments": {"when": "in 10 minutes", "note": "Check du"}}]},
        {"tool_calls": [{"id": "c2", "name": "shell", "arguments": {"command": "ls /tmp/du_done 2>/dev/null || echo running"}}]},
        {"tool_calls": [{"id": "c3", "name": "shell", "arguments": {"command": "ls /tmp/du_done 2>/dev/null || echo still_running"}}]},
        {"tool_calls": [{"id": "c4", "name": "check_back", "arguments": {"when": "in 10 minutes", "note": "Check du again"}}]},
        {"tool_calls": [{"id": "c5", "name": "shell", "arguments": {"command": "ls /tmp/du_done 2>/dev/null || echo poll_5"}}]},
        {"content": "Scheduled check-back in 10 minutes; the scan is running in the background.", "tool_calls": []},
    ]
    # A model may ignore the final tools-disabled request and attempt another action.
    model = ReplayModel([*responses[:3], responses[-1]] if summary else responses)
    loop = AgentLoop(model=model, tools=tools, reliability=ReliabilityEngine())
    res = loop.run_turn("Clean my NAS", max_steps=20)
    assert res["verdict"] == (TurnVerdict.COMPLETE.value if summary else "incomplete")
    assert len(res["tool_calls"]) == 3 and len(model.calls) == 4
    assert model.calls[-1]["kwargs"]["tools"] == []
    if summary:
        assert res["content"] == responses[-1]["content"]
    else:
        assert "no usable final answer" in res["error"]


@pytest.mark.parametrize("summary", [True, False])
def test_shell_polling_streak_does_not_reset_convergence_and_breaks_early(tmp_path: Path, summary: bool) -> None:
    """Repeated read-only polling shell commands (ls/ps/tail/sleep) must trip convergence instead of spinning 34 steps."""
    tools = ToolRegistry(workspace=tmp_path, policy=PolicyEngine(), sandbox=UnconfinedSandbox())
    tools.register_shell_tool()

    responses = [
        {"tool_calls": [{"id": f"p{i}", "name": "shell", "arguments": {"command": f"ls /tmp/poll_{i} 2>/dev/null || echo wait_{i}"}}]}
        for i in range(1, 10)
    ]
    responses.append({"content": "Stopped polling and reporting status.", "tool_calls": []})
    model = ReplayModel([*responses[:5], responses[-1]] if summary else responses)
    loop = AgentLoop(model=model, tools=tools, reliability=ReliabilityEngine())
    res = loop.run_turn("Check scan progress", max_steps=20)
    assert res["verdict"] == (TurnVerdict.COMPLETE.value if summary else "incomplete")
    assert len(res["tool_calls"]) == 5 and len(model.calls) == 6
    assert model.calls[-1]["kwargs"]["tools"] == []
    if summary:
        assert res["content"] == responses[-1]["content"]
    else:
        assert "no usable final answer" in res["error"]


def test_loop_executes_double_wrapped_shell_arguments_without_failing(tmp_path: Path) -> None:
    """Mistral-style {'arguments': {'command': 'echo ok'}} must execute cleanly on Step 1."""
    tools = ToolRegistry(workspace=tmp_path, policy=PolicyEngine(), sandbox=UnconfinedSandbox())
    tools.register_shell_tool()
    model = ReplayModel([
        {"tool_calls": [{"id": "w1", "name": "shell", "arguments": {"arguments": {"command": "echo UNWRAPPED_OK"}}}]},
        {"content": "Verified UNWRAPPED_OK.", "tool_calls": []},
    ])
    loop = AgentLoop(model=model, tools=tools, reliability=ReliabilityEngine())
    res = loop.run_turn("Run echo", max_steps=5)
    assert res["verdict"] == TurnVerdict.COMPLETE.value
    assert res["tool_calls"][0]["ok"] is True
