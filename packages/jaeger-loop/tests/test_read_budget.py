"""Acceptance tests for per-file and per-turn ReadBudget (Workstream A)."""

from __future__ import annotations

from pathlib import Path

from jaeger_loop.loop import AgentLoop
from jaeger_loop.read_budget import ReadBudget
from jaeger_models.router import ReplayModel
from jaeger_tools.registry import ToolRegistry, ToolResult, ToolSpec


def test_read_budget_allows_8_and_refuses_9th(tmp_path: Path) -> None:
    budget = ReadBudget(max_reads_per_file=8, max_reads_per_turn=32, workspace=tmp_path)
    for i in range(1, 9):
        path = "./sample.txt" if i % 2 == 0 else "sample.txt"
        v = budget.check_and_record("read_file", {"path": path})
        assert v.allowed is True
        assert v.file_count == i

    ninth = budget.check_and_record("read_file", {"path": "sample.txt"})
    assert ninth.allowed is False
    assert ninth.file_count == 8
    assert "8/8" in (ninth.reason or "")
    assert budget.refusals == 1

    # Different file still allowed until per-turn cap
    other = budget.check_and_record("read_file", {"path": "other.txt"})
    assert other.allowed is True
    assert other.file_count == 1

    # Non-read tools are unaffected
    shell_v = budget.check_and_record("shell", {"command": "echo hi"})
    assert shell_v.allowed is True


def test_agent_loop_enforces_per_file_read_cap(tmp_path: Path) -> None:
    executed = 0

    def _read_handler(args: dict[str, str]) -> ToolResult:
        nonlocal executed
        executed += 1
        return ToolResult("read_file", True, output=f"chunk {executed} of {args.get('path')}")

    tools = ToolRegistry(workspace=tmp_path)
    tools.register(
        ToolSpec(
            name="read_file",
            description="Read a file",
            schema={"type": "object", "properties": {"path": {"type": "string"}}},
            handler=_read_handler,
            read_only=True,
        )
    )
    replies = [
        {"content": "", "tool_calls": [{"name": "read_file", "arguments": {"path": "sample.txt"}}]}
        for _ in range(10)
    ] + [{"content": "Done.", "tool_calls": []}]
    model = ReplayModel(replies)
    loop = AgentLoop(model=model, tools=tools, system_prompt="You are Jaeger.", workspace=tmp_path, progressive_tools=False)
    res = loop.run_turn("Read sample.txt carefully.")
    assert executed == 8
    assert loop.read_budget.count_for_file("sample.txt") == 8
    assert loop.read_budget.refusals == 1
    assert any(tc.get("ok") is False for tc in res["tool_calls"])
