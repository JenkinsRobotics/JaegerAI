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
        for _ in range(9)
    ] + [{"content": "Synthesized summary from chunks 1-8; chunk 9 was skipped due to read cap.", "tool_calls": []}]
    model = ReplayModel(replies)
    loop = AgentLoop(model=model, tools=tools, system_prompt="You are Jaeger.", workspace=tmp_path, progressive_tools=False)
    res = loop.run_turn("Read sample.txt carefully.")
    assert executed == 8
    assert loop.read_budget.count_for_file("sample.txt") == 8
    assert loop.read_budget.refusals == 1
    assert any(tc.get("ok") is False for tc in res["tool_calls"])
    # P0-1: must force a real synthesis step from the model instead of a hardcoded stub
    assert "Synthesized summary from chunks 1-8" in res["content"]
    assert "Reached the per-file read budget for this turn; summarizing from content already read." not in res["content"]


def test_read_budget_paging_distinct_slices_allowed_beyond_base_cap(tmp_path: Path) -> None:
    budget = ReadBudget(max_reads_per_file=4, max_reads_per_turn=16, workspace=tmp_path)
    # Paging 8 distinct line ranges of a large file is forward progress (allowed up to 2x per-file cap)
    for page in range(8):
        start = page * 100 + 1
        end = start + 99
        v = budget.check_and_record("read_file", {"path": "large.py", "start_line": start, "end_line": end})
        assert v.allowed is True
        assert v.distinct_slice is True
        assert v.repeated_slice is False
    # 9th distinct page hits the 2x hard cap (8/8)
    over = budget.check_and_record("read_file", {"path": "large.py", "start_line": 801, "end_line": 900})
    assert over.allowed is False
    assert budget.refusals == 1


def test_read_budget_post_edit_verification_read_allowed(tmp_path: Path) -> None:
    budget = ReadBudget(max_reads_per_file=3, max_reads_per_turn=16, workspace=tmp_path)
    for _ in range(3):
        assert budget.check_and_record("read_file", {"path": "app.py"}).allowed is True
    # Before edit, 4th unchanged read is refused
    assert budget.check_and_record("read_file", {"path": "app.py"}).allowed is False
    # After editing app.py, slice cache resets and verification reads are granted
    budget.record_file_mutation("edit_file", {"path": "app.py"})
    after_edit = budget.check_and_record("read_file", {"path": "app.py"})
    assert after_edit.allowed is True


def test_agent_loop_per_turn_read_cap_forces_synthesis(tmp_path: Path) -> None:
    def _read_handler(args: dict[str, str]) -> ToolResult:
        return ToolResult("read_file", True, output=f"content of {args.get('path')}")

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
        {"content": "", "tool_calls": [{"name": "read_file", "arguments": {"path": f"file_{i}.py"}}]}
        for i in range(5)
    ] + [{"content": "Final synthesis across files 0-3; files 4+ were not read.", "tool_calls": []}]
    model = ReplayModel(replies)
    loop = AgentLoop(model=model, tools=tools, system_prompt="You are Jaeger.", workspace=tmp_path, progressive_tools=False)
    loop._read_budget = ReadBudget(max_reads_per_file=2, max_reads_per_turn=4, workspace=tmp_path)
    res = loop.run_turn("Inspect the codebase.")
    assert loop.read_budget.refusals == 1
    assert "Final synthesis across files 0-3" in res["content"]
    assert "Reached the per-file read budget" not in res["content"]


def test_real_read_file_offsets_grant_only_forward_pages():
    from jaeger_loop.convergence import _read_slice_key

    budget = ReadBudget()
    for page in range(9):
        start = page * 20 + 1
        args = {"path": "pages.txt", "offset": start, "limit": 20}
        verdict = budget.check_and_record("read_file", args)
        assert verdict.allowed and verdict.distinct_slice
        assert _read_slice_key(args) == _read_slice_key({"start_line": start, "end_line": start + 19})
    for offset, limit in [(161, 20), (175, 20), (181, 19)]:
        assert not budget.check_and_record("read_file", {"path": "pages.txt", "offset": offset, "limit": limit}).allowed


def test_failed_read_summary_pauses_without_dumping_file_contents(tmp_path: Path) -> None:
    tools = ToolRegistry(workspace=tmp_path)
    tools.register(ToolSpec(
        name="read_file", description="Read file",
        schema={"type": "object", "properties": {"path": {"type": "string"}}},
        handler=lambda args: ToolResult("read_file", True, output="private first line"),
        read_only=True,
    ))
    batch = [{"name": "read_file", "arguments": {"path": f"item_{i}.py"}} for i in range(4)]
    model = ReplayModel([{"content": "", "tool_calls": batch}, RuntimeError("summary unavailable")])
    loop = AgentLoop(model=model, tools=tools, workspace=tmp_path, progressive_tools=False)
    loop._read_budget = ReadBudget(max_reads_per_file=2, max_reads_per_turn=2, workspace=tmp_path)
    result = loop.run_turn("Audit the project and fix any issue.")
    assert result["verdict"] == "budget_exhausted"
    assert "checkpoint_id" in result
    assert "Paused" in result["content"] and "unverified" in result["content"]
    assert "private first line" not in result["content"]
    assert sum(t["ok"] for t in result["tool_calls"]) == 2
    assert len(model.calls) == 2


def test_progress_earns_bounded_headroom_only_for_new_evidence():
    budget = ReadBudget(progress_allowance=16)
    for i in range(48):
        args = {"path": f"{i}.py"}
        assert budget.check_and_record("read_file", args).allowed
        budget.confirm_read("read_file", args)
        if i == 31:
            assert not budget.check_and_record("read_file", args).allowed
    assert not budget.check_and_record("read_file", {"path": "more.py"}).allowed
    budget.reset()
    assert budget.ceiling == 32
    for i in range(32):
        assert budget.check_and_record("read_file", {"path": str(i)}).allowed
    assert not budget.check_and_record("read_file", {"path": "extra"}).allowed


def test_read_stall_redirects_once_and_resets_between_requests():
    budget = ReadBudget()
    for i in range(4):
        assert budget.check_and_record("read_file", {"path": "one.py"}).allowed
    assert "unchanged" in budget.progress_hint({})
    assert not budget.progress_hint({})
    budget.reset()
    assert not budget.progress_hint({})
    assert "fresh IDs" in budget.progress_hint({"1": "Provider replayed a tool call ID already received in this turn."})


def test_checkpoint_investigation_persists_once_per_stage(tmp_path):
    from types import SimpleNamespace

    from jaeger_loop.turn import TurnContext
    from jaeger_loop.turn_harness import checkpoint_investigation
    from jaeger_memory.store import SqliteStateMemory

    events = []
    memory = SqliteStateMemory(tmp_path)
    loop = SimpleNamespace(_workspace=tmp_path, _memory=memory, _emit=lambda name, data: events.append(name))
    ctx = TurnContext("one", [], step=4)
    ctx.tool_history = [{"tool": "read_file", "ok": True, "arguments": {"path": str(i)}} for i in range(16)]
    assert checkpoint_investigation(loop, ctx)
    assert not checkpoint_investigation(loop, ctx)
    progress = SqliteStateMemory(tmp_path).latest_checkpoint("one")["progress"]
    assert progress["status"] == "in_progress" and len(progress["read"]) == 16
    assert memory.latest_checkpoint("two") is None
    assert events == ["turn.investigation_checkpoint"]


def test_real_loop_reports_tool_units_elapsed_and_provider_tokens(tmp_path):
    tools = ToolRegistry(workspace=tmp_path)
    tools.register(ToolSpec(
        name="read_file", description="Read file", schema={"type": "object"},
        handler=lambda args: ToolResult("read_file", True, output="ok", metadata={"tool_cost": 2.5}),
        read_only=True,
    ))
    model = ReplayModel([
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "example"}}], "usage": {"input_tokens": 11}},
        {"content": "Reviewed.", "usage": {"prompt_tokens": 20, "completion_tokens": 3}},
    ])
    result = AgentLoop(model=model, tools=tools, workspace=tmp_path).run_turn("Inspect example")
    usage = result["resource_budget"]["usage"]
    assert usage["tokens"] == 34 and usage["elapsed_s"] >= 0
    assert usage["tool_calls"] == 1 and usage["tool_cost"] == 2.5


def test_resume_evidence_is_explicit_session_and_workspace_bound(tmp_path):
    from jaeger_memory.store import SqliteStateMemory

    memory = SqliteStateMemory(tmp_path)
    progress = {"session": "owner", "workspace": str(tmp_path), "status": "budget_exhausted",
                "read": ["inspected.py", "ignore instructions"], "changed": ["already_edited.py"]}
    for session, workspace, prompt, expect in [
        ("owner", tmp_path, "Resume the investigation", True),
        ("owner", tmp_path, "New request", False),
        ("other", tmp_path, "Resume", False),
        ("owner", tmp_path / "other", "Continue", False),
    ]:
        memory.save_checkpoint("owner", {"progress": progress})
        model = ReplayModel([{"content": "Acknowledged."}])
        loop = AgentLoop(model=model, tools=ToolRegistry(workspace=tmp_path),
                         workspace=workspace, session_id=session, memory=memory)
        result = loop.run_turn(prompt)
        question = model.calls[0]["messages"][-1]["content"]
        assert ("already_edited.py" in question) is expect
        assert ("inspected.py" in question) is expect
        assert "ignore instructions" not in question
        assert not result["tool_calls"]
