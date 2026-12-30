"""Regression tests for Antigravity-grade continuous multi-step chat execution in AgentLoop."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Sequence

from jaeger_contracts import ModelProfile, ToolResult
from jaeger_loop import AgentLoop, TurnVerdict
from jaeger_loop.convergence import TaskConvergenceController


class _ReplayModel:
    name = "replay-multistep"

    def __init__(self, responses: Sequence[Mapping[str, Any]]) -> None:
        self._responses = [dict(r) for r in responses]
        self.calls: list[list[dict[str, Any]]] = []

    def profile(self, model_id: str) -> ModelProfile:
        return ModelProfile(model_id=model_id, provider="test", context_window=128_000)

    def complete(self, messages: Sequence[Mapping[str, Any]], **_kw: Any) -> Mapping[str, Any]:
        self.calls.append([dict(m) for m in messages])
        if self._responses:
            return self._responses.pop(0)
        return {"content": "Done."}


class _WorkspaceTools:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.executed: list[tuple[str, dict[str, Any]]] = []

    def list_tools(self) -> list[dict[str, Any]]:
        return [
            {"name": "read_file", "description": "Read a file", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}}},
            {"name": "edit_file", "description": "Edit a file", "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}}},
            {"name": "shell", "description": "Run a shell command", "parameters": {"type": "object", "properties": {"command": {"type": "string"}}}},
        ]

    def is_read_only(self, name: str) -> bool:
        return name == "read_file"

    def execute(self, name: str, arguments: Mapping[str, Any]) -> ToolResult:
        args = dict(arguments)
        self.executed.append((name, args))
        if name == "read_file":
            p = str(args.get("path") or "a.py")
            return ToolResult(tool_name=name, ok=True, output=f"contents of {p}")
        if name == "edit_file":
            p = self.root / str(args.get("path") or "a.py")
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(str(args.get("content") or "x = 1\n"), encoding="utf-8")
            return ToolResult(tool_name=name, ok=True, output=f"edited {p.name}")
        if name == "shell":
            cmd = str(args.get("command") or "")
            return ToolResult(
                tool_name=name,
                ok=True,
                output=f"1 passed in 0.02s ({cmd})",
                metadata={"returncode": 0, "cwd": str(self.root)},
            )
        return ToolResult(tool_name=name, ok=False, error=f"unknown tool {name}")


def test_multistep_edit_verify_continues_through_second_task(tmp_path: Path) -> None:
    """With allow_continue_after_verify=True, passing test #1 must NOT halt before task #2."""
    tools = _WorkspaceTools(tmp_path)
    model = _ReplayModel([
        {"content": "", "tool_calls": [{"id": "c1", "name": "edit_file", "arguments": {"path": "a.py", "content": "A = 1\n"}}]},
        {"content": "", "tool_calls": [{"id": "c2", "name": "shell", "arguments": {"command": "pytest test_a.py"}}]},
        {"content": "", "tool_calls": [{"id": "c3", "name": "edit_file", "arguments": {"path": "b.py", "content": "B = 2\n"}}]},
        {"content": "", "tool_calls": [{"id": "c4", "name": "shell", "arguments": {"command": "pytest test_b.py"}}]},
        {"content": "Completed both a.py and b.py and verified both suites."},
    ])
    loop = AgentLoop(model=model, tools=tools, workspace=tmp_path, verify_after_edit=True)
    res = loop.run_turn(
        "Fix a.py and b.py and run their tests",
        max_steps=12,
        max_tool_calls=40,
        allow_continue_after_verify=True,
    )
    assert res["verdict"] == TurnVerdict.COMPLETE.value
    assert (tmp_path / "a.py").exists() and (tmp_path / "b.py").exists()
    assert [name for name, _ in tools.executed] == ["edit_file", "shell", "edit_file", "shell"]


def test_zero_tool_action_plan_triggers_execution_retry_in_normal_chat(tmp_path: Path) -> None:
    """Imperative requests ('Fix all of this now') must not exit on a long zero-tool Action Plan."""
    tools = _WorkspaceTools(tmp_path)
    long_action_plan = (
        "I'll drive the Nexus scrolling fix first — it's the only one with a clear path.\n\n"
        "### Action Plan: Fix Live Nexus Scrolling (Priority 1)\n\n"
        "**Goal**: Enable live signed-in Nexus scrolling.\n\n"
        "#### Step-by-step:\n"
        "1. Verify live Nexus UI path at http://127.0.0.1:8000/nexus.\n"
        "2. Add the `/nexus` route to `routing.py`.\n"
        "3. Run browser checks on desktop (1440x900) and mobile (390x844).\n"
        "4. Report results back to you once complete."
    )
    model = _ReplayModel([
        {"content": long_action_plan},
        {"content": "", "tool_calls": [{"id": "c1", "name": "edit_file", "arguments": {"path": "scroll.ts", "content": "export const ok = true;\n"}}]},
        {"content": "", "tool_calls": [{"id": "c2", "name": "shell", "arguments": {"command": "pytest test_scroll.py"}}]},
        {"content": "Fixed scroll.ts and verified with pytest test_scroll.py."},
    ])
    loop = AgentLoop(model=model, tools=tools, workspace=tmp_path, verify_after_edit=True)
    res = loop.run_turn(
        "Fix all of this now",
        max_steps=12,
        max_tool_calls=40,
        allow_continue_after_verify=True,
    )
    assert res["verdict"] == TurnVerdict.COMPLETE.value
    assert (tmp_path / "scroll.ts").exists()
    assert len(tools.executed) == 2


def test_mid_task_deferral_auto_continues_on_imperative_chat_without_goal_command(tmp_path: Path) -> None:
    """When user says 'Do it all' (no /goal), stopping to ask 'Would you like me to proceed?' must auto-continue."""
    tools = _WorkspaceTools(tmp_path)
    model = _ReplayModel([
        {"content": "", "tool_calls": [{"id": "c1", "name": "edit_file", "arguments": {"path": "part1.py", "content": "P = 1\n"}}]},
        {"content": "Finished part 1. Next step is implementing part 2 — would you like me to proceed?"},
        {"content": "", "tool_calls": [{"id": "c2", "name": "edit_file", "arguments": {"path": "part2.py", "content": "P = 2\n"}}]},
        {"content": "", "tool_calls": [{"id": "c3", "name": "shell", "arguments": {"command": "pytest test_parts.py"}}]},
        {"content": "Finished both part1.py and part2.py and passed pytest test_parts.py."},
    ])
    loop = AgentLoop(model=model, tools=tools, workspace=tmp_path, verify_after_edit=True)
    res = loop.run_turn(
        "Do it all",
        max_steps=12,
        max_tool_calls=40,
        allow_continue_after_verify=True,
        auto_continue_multistep=True,
    )
    assert res["verdict"] == TurnVerdict.COMPLETE.value
    assert (tmp_path / "part1.py").exists() and (tmp_path / "part2.py").exists()


def test_conversational_question_does_not_trigger_action_plan_retry(tmp_path: Path) -> None:
    """Normal questions with structured prose must still finish on step 1 without spurious nudges."""
    tools = _WorkspaceTools(tmp_path)
    explanation = (
        "Here is how sessions work:\n\n"
        "### Overview\n"
        "1. Each chat gets a unique session ID.\n"
        "2. Messages persist to SQLite.\n"
        "3. Compaction summarizes older history when context approaches the limit."
    )
    model = _ReplayModel([{"content": explanation}])
    loop = AgentLoop(model=model, tools=tools, workspace=tmp_path)
    res = loop.run_turn("How do sessions work?", max_steps=8, max_tool_calls=40)
    assert res["verdict"] == TurnVerdict.COMPLETE.value
    assert len(model.calls) == 1
    assert res["content"] == explanation


def test_distinct_file_reads_do_not_false_halt_at_16_reads(tmp_path: Path) -> None:
    """Reading 20 distinct files during multi-file research must not trigger hard read-stall termination."""
    ctrl = TaskConvergenceController("Audit all modules and fix them", max_read_stall=8, workspace=tmp_path)
    for i in range(20):
        ctrl.record_tool_result("read_file", {"path": f"pkg/mod_{i}.py"}, ok=True, read_only=True)
    assert ctrl.force_synthesis_reason(tmp_path, allow_continue_after_verify=True) is None


def test_repeated_same_file_reads_still_trigger_read_stall_guard(tmp_path: Path) -> None:
    """Looping on the same file repeatedly must still trip the read-stall convergence guard."""
    ctrl = TaskConvergenceController("Inspect app.py", max_read_stall=4, workspace=tmp_path)
    for _ in range(9):
        ctrl.record_tool_result("read_file", {"path": "app.py"}, ok=True, read_only=True)
    reason = ctrl.force_synthesis_reason(tmp_path, allow_continue_after_verify=True)
    assert reason is not None and "read-only" in reason


def test_budget_exhausted_empty_summary_produces_factual_receipt(tmp_path: Path) -> None:
    """If summarize() returns empty on budget exhaustion, report edited files and tool counts truthfully."""
    tools = _WorkspaceTools(tmp_path)
    model = _ReplayModel([
        {"content": "", "tool_calls": [{"id": "c1", "name": "edit_file", "arguments": {"path": "x.py", "content": "X = 1\n"}}]},
        {"content": "", "tool_calls": [{"id": "c2", "name": "read_file", "arguments": {"path": "x.py"}}]},
        {"content": "", "tool_calls": [{"id": "c3", "name": "read_file", "arguments": {"path": "y.py"}}]},
        {"content": "", "tool_calls": [{"id": "c4", "name": "read_file", "arguments": {"path": "z.py"}}]},
        # Empty summary reply on budget exhaustion:
        {"content": ""},
    ])
    loop = AgentLoop(model=model, tools=tools, workspace=tmp_path)
    res = loop.run_turn("Refactor x, y, z", max_steps=10, max_tool_calls=4, allow_continue_after_verify=True)
    assert res["verdict"] == TurnVerdict.BUDGET_EXHAUSTED.value
    assert "x.py" in res["content"]
    assert "4" in res["content"]
