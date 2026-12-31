"""Standalone integration tests for jaeger-loop wiring models, tools, authority, memory, reliability & events."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from jaeger_authority import PolicyEngine, UnconfinedSandbox
from jaeger_contracts import ExecutionLoopPort, ToolResult
from jaeger_events import EventBus
from jaeger_loop import AgentLoop, TaskConvergenceController, TurnVerdict
from jaeger_memory import SqliteStateMemory
from jaeger_models import ReplayModel
from jaeger_reliability import ReliabilityEngine
from jaeger_tools import ToolRegistry, ToolSpec


def test_agent_loop_parallel_reads_arg_repair_policy_and_checkpoints(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    bus = EventBus()
    seen_events: list[str] = []
    bus.subscribe("*", lambda ev: seen_events.append(ev.event_type))

    mem = SqliteStateMemory(tmp_path / "state")
    rel = ReliabilityEngine(repeat_threshold=3)
    tools = ToolRegistry(workspace=ws, policy=PolicyEngine(), sandbox=UnconfinedSandbox())

    active_reads = [0]
    max_concurrent = [0]
    lock = threading.Lock()

    def slow_read(args):
        with lock:
            active_reads[0] += 1
            max_concurrent[0] = max(max_concurrent[0], active_reads[0])
        time.sleep(0.03)
        with lock:
            active_reads[0] -= 1
        return ToolResult("read_num", True, f"val={args['n']}")

    tools.register(ToolSpec(
        name="read_num",
        description="Read a number.",
        schema={"properties": {"n": {"type": "integer"}}},
        handler=slow_read,
        tier="read_only",
        read_only=True,
    ))
    tools.register_shell_tool()

    # Step 1: two concurrent read_only calls (with stringified int repaired by ReliabilityEngine!)
    # Step 2: safe shell echo inside workspace (zero-nag ALLOW)
    # Step 3: final answer
    model = ReplayModel([
        {
            "content": "",
            "tool_calls": [
                {"id": "c1", "name": "read_num", "arguments": "{'n': '1'}"},
                {"id": "c2", "name": "read_num", "arguments": "{'n': '2'}"},
            ],
        },
        {
            "content": "",
            "tool_calls": [{"id": "c3", "name": "shell", "arguments": {"command": "echo DONE"}}],
        },
        {"content": "All engineering checks passed."},
    ])

    loop = AgentLoop(model=model, tools=tools, memory=mem, reliability=rel, events=bus, session_id="s-eng")
    assert isinstance(loop, ExecutionLoopPort)

    out = loop.run_turn("Inspect and build")
    assert out["verdict"] == TurnVerdict.COMPLETE.value
    assert out["steps"] == 3
    assert out["content"] == "All engineering checks passed."
    assert out["checkpoint_id"] is not None
    assert max_concurrent[0] >= 2  # verified parallel execution of read_only batch!
    assert "turn.complete" in seen_events


def test_agent_loop_normalizes_transcript_and_blocks_duplicate_side_effects(tmp_path: Path) -> None:
    executed = []
    tools = ToolRegistry(workspace=tmp_path)

    def record(args):
        executed.append(args["value"])
        return ToolResult("record", True, "saved")

    tools.register(ToolSpec(name="record", description="Record a fixture value", schema={"required": ["value"]}, handler=record))
    original = {"id": "write-1", "name": "record", "arguments": {"value": 1}}
    model = ReplayModel([
        {"tool_calls": [original, original, {"name": "record", "arguments": "{garbled"},
                        {"name": "record", "arguments": '{"value": 2}'}]},
        {"tool_calls": [original, {"id": "conflict", "name": "record", "arguments": {"value": 3}},
                        {"id": "conflict", "name": "record", "arguments": {"value": 4}}]},
        {"content": "Done."},
    ])
    result = AgentLoop(model=model, tools=tools).run_turn("Record the fixture values")
    assert executed == [1, 2]
    requests = [call["id"] for message in result["messages"] for call in message.get("tool_calls", [])]
    replies = [message for message in result["messages"] if message["role"] == "tool"]
    assert [row["tool_call_id"] for row in replies] == requests
    assert len(requests) == len(set(requests)) == 5
    assert "valid JSON object" in replies[1]["content"]
    assert "replayed" in replies[3]["content"]
    assert "conflicting" in replies[4]["content"]


def test_agent_loop_halts_on_stuck_repetition(tmp_path: Path) -> None:
    tools = ToolRegistry(workspace=tmp_path, policy=PolicyEngine(), sandbox=UnconfinedSandbox())
    tools.register_shell_tool()

    repeated = {"content": "", "tool_calls": [{"id": "x", "name": "shell", "arguments": {"command": "echo hi"}}]}
    model = ReplayModel([repeated, repeated, repeated, repeated])
    loop = AgentLoop(model=model, tools=tools, reliability=ReliabilityEngine(repeat_threshold=3))

    out = loop.run_turn("Do task", max_steps=10)
    assert out["verdict"] == TurnVerdict.LOOP_HALTED.value
    assert out["steps"] == 3


def test_agent_loop_forces_answer_after_read_only_stall(tmp_path: Path) -> None:
    tools = ToolRegistry(workspace=tmp_path, policy=PolicyEngine(), sandbox=UnconfinedSandbox())
    tools.register(ToolSpec(
        name="session_search",
        description="Search prior sessions.",
        schema={"properties": {"query": {"type": "string"}}},
        handler=lambda args: ToolResult("session_search", True, f"match:{args['query']}"),
        tier="read_only",
        read_only=True,
    ))
    searches = [
        {
            "content": "",
            "tool_calls": [{
                "id": f"s{i}",
                "name": "session_search",
                "arguments": {"query": f"different query {i}"},
            }],
        }
        for i in range(16)
    ]
    model = ReplayModel([*searches, {"content": "Answer synthesized from existing matches."}])
    loop = AgentLoop(model=model, tools=tools)

    out = loop.run_turn("Find the answer", max_steps=30)

    assert out["verdict"] == TurnVerdict.COMPLETE.value
    assert out["steps"] == 16
    assert out["content"] == "Answer synthesized from existing matches."
    assert len([m for m in out["messages"] if m.get("role") == "tool"]) == 16


def test_agent_loop_caps_multi_call_batches_at_global_tool_budget(tmp_path: Path) -> None:
    tools = ToolRegistry(workspace=tmp_path, policy=PolicyEngine(), sandbox=UnconfinedSandbox())
    calls: list[int] = []
    tools.register(ToolSpec(
        name="read_num",
        description="Read a number.",
        schema={"properties": {"n": {"type": "integer"}}},
        handler=lambda args: (calls.append(args["n"]) or ToolResult("read_num", True, str(args["n"]))),
        tier="read_only",
        read_only=True,
    ))
    oversized_batch = {
        "content": "",
        "tool_calls": [
            {"id": f"r{i}", "name": "read_num", "arguments": {"n": i}}
            for i in range(50)
        ],
    }
    model = ReplayModel([oversized_batch, {"content": "Budget reached; reporting verified results only."}])
    loop = AgentLoop(model=model, tools=tools)

    out = loop.run_turn("Read the values", max_steps=4)

    assert out["verdict"] == TurnVerdict.BUDGET_EXHAUSTED.value
    assert len(calls) == 40
    assert sorted(calls) == list(range(40))
    assert out["content"] == "Budget reached; reporting verified results only."


def test_agent_loop_accepts_reasoning_scaled_tool_budget(tmp_path: Path) -> None:
    tools = ToolRegistry(workspace=tmp_path, policy=PolicyEngine(), sandbox=UnconfinedSandbox())
    calls: list[int] = []
    tools.register(ToolSpec(
        name="probe",
        description="Probe a value.",
        schema={"properties": {"n": {"type": "integer"}}},
        handler=lambda args: (calls.append(args["n"]) or ToolResult("probe", True, str(args["n"]))),
        tier="read_only",
        read_only=True,
    ))
    model = ReplayModel([
        {"content": "", "tool_calls": [
            {"id": f"p{i}", "name": "probe", "arguments": {"n": i}} for i in range(9)
        ]},
        {"content": "Low-budget summary."},
    ])
    loop = AgentLoop(model=model, tools=tools)

    out = loop.run_turn("Quick check", max_steps=8, max_tool_calls=6, max_read_stall=3)

    assert out["verdict"] == TurnVerdict.BUDGET_EXHAUSTED.value
    assert sorted(calls) == list(range(6))
    assert out["content"] == "Low-budget summary."


def test_slice6_state_machine_capability_ordering_mailbox_two_tier_and_cancel_scope(tmp_path: Path) -> None:
    from jaeger_loop import (
        CancelScope,
        CapabilityOrdering,
        LoopOperation,
        LoopState,
        LoopStateMachine,
        MailPriority,
        TurnMailbox,
        TwoTierLoopDetector,
        instantiate_middlewares_for_run,
    )

    # 1. Goose state machine operations & effects
    sm = LoopStateMachine()
    eff1 = sm.apply(LoopOperation.START_TURN, {"prompt": "hi"})
    assert sm.state == LoopState.CALLING_MODEL and eff1[0].kind == "invoke_model"
    eff2 = sm.apply(LoopOperation.APPROVAL_REQUIRED, {"tool": "shell"})
    assert sm.state == LoopState.AWAITING_APPROVAL
    assert [e.kind for e in eff2] == ["checkpoint", "request_approval"]
    sm.apply(LoopOperation.APPROVAL_GRANTED)
    assert sm.state == LoopState.EXECUTING_TOOLS
    sm.apply(LoopOperation.MODEL_TEXT_ONLY)
    assert sm.state == LoopState.COMPLETED

    # 2. Pydantic-AI CapabilityOrdering + for_run isolation
    class _MW:
        def __init__(self, name: str, ordering: CapabilityOrdering):
            self.name = name
            self.capability_ordering = ordering
            self.run_id = None

        def for_run(self, run_id: str):
            clone = _MW(self.name, self.capability_ordering)
            clone.run_id = run_id
            return clone

    mw_b = _MW("audit", CapabilityOrdering("audit", priority=50, after=("auth",)))
    mw_a = _MW("auth", CapabilityOrdering("auth", priority=100))
    mw_c = _MW("telemetry", CapabilityOrdering("telemetry", priority=10, before=("auth",)))
    ordered = instantiate_middlewares_for_run([mw_b, mw_a, mw_c], "run-42")
    assert [m.name for m in ordered] == ["telemetry", "auth", "audit"]
    assert all(m.run_id == "run-42" for m in ordered)
    assert mw_a.run_id is None  # parent template unmutated

    # 3. Codex TurnMailbox priority (ABORT > STEER > NORMAL)
    box = TurnMailbox()
    box.post("normal note", priority=MailPriority.NORMAL)
    box.steer("change direction")
    box.abort("stop now")
    drained = box.drain()
    assert [m.priority for m in drained] == [MailPriority.ABORT, MailPriority.STEER, MailPriority.NORMAL]

    # 4. Gemini CLI 2-tier oscillation detector (A -> B -> A -> B -> A -> B)
    det = TwoTierLoopDetector(max_identical=10, oscillation_repeats=3)
    halt = None
    for i in range(6):
        tool = "read_a" if i % 2 == 0 else "read_b"
        halt = det.record(tool, {"x": i % 2}, {"ok": True})
    assert halt is not None and "oscillation" in halt

    # 5. Isolated sub-agent CancelScope tree
    parent = CancelScope()
    child_a = parent.child()
    child_b = parent.child()
    child_a.cancel("subagent timeout")
    assert child_a.is_cancelled and not parent.is_cancelled and not child_b.is_cancelled
    parent.cancel("user stop")
    assert parent.is_cancelled and child_b.is_cancelled



def test_budget_exhaustion_reports_last_tool_result_without_granting_more_tools(tmp_path: Path) -> None:
    tools = ToolRegistry(workspace=tmp_path, policy=PolicyEngine(), sandbox=UnconfinedSandbox())
    tools.register_shell_tool()

    class BudgetModel:
        name = "budget-test"
        calls = 0

        def complete(self, messages, *, tools):
            self.calls += 1
            if self.calls == 1:
                assert tools
                return {"tool_calls": [{"id": "last", "name": "shell", "arguments": {"command": "echo VERIFIED"}}]}
            assert tools == []
            assert messages[-2]["role"] == "tool"
            assert "VERIFIED" in messages[-2]["content"]
            return {"content": "Verified output. More work remains."}

    model = BudgetModel()
    result = AgentLoop(model=model, tools=tools).run_turn("Check output", max_steps=1)
    assert model.calls == 2
    assert result["steps"] == 1
    assert result["verdict"] == TurnVerdict.BUDGET_EXHAUSTED.value
    assert result["content"] == "Verified output. More work remains."


class _TinyWindowModel(ReplayModel):
    """ReplayModel whose profile reports a tiny context window (1000 tokens)."""

    def profile(self, model_id: str | None = None):
        from jaeger_contracts import ModelProfile
        return ModelProfile(model_id=model_id or "tiny", provider="test", context_window=1000)


def test_agent_loop_extra_slice_resumes_without_replaying_tool(tmp_path: Path) -> None:
    """max_steps=1 + extra_slices=1: slice 1 runs one tool and yields; slice 2 resumes
    from the same transcript (tool result already present, tool NOT re-executed),
    emits exactly one turn.continued, and reaches COMPLETE."""
    bus = EventBus()
    seen_events: list[str] = []
    bus.subscribe("*", lambda ev: seen_events.append(ev.event_type))

    tools = ToolRegistry(workspace=tmp_path, policy=PolicyEngine(), sandbox=UnconfinedSandbox())
    executions = [0]

    def probe(args):
        executions[0] += 1
        return ToolResult("probe", True, "probe-ok")

    tools.register(ToolSpec(
        name="probe",
        description="Harmless probe.",
        schema={"properties": {}},
        handler=probe,
        tier="read_only",
        read_only=True,
    ))

    model = ReplayModel([
        {"content": "", "tool_calls": [{"id": "t1", "name": "probe", "arguments": {}}]},
        {"content": "Final answer."},
    ])
    loop = AgentLoop(model=model, tools=tools, events=bus, session_id="s-slice")
    out = loop.run_turn("Do it", max_steps=1, extra_slices=1)

    assert out["verdict"] == TurnVerdict.COMPLETE.value
    assert out["content"] == "Final answer."
    assert out["steps"] == 2
    assert executions[0] == 1  # tool executed exactly once across both slices
    assert seen_events.count("turn.continued") == 1
    assert seen_events.index("turn.continued") < seen_events.index("turn.complete")
    # Transcript carries the tool result into the second slice; no duplicate tool call.
    tool_msgs = [m for m in out["messages"] if m.get("role") == "tool"]
    assert len(tool_msgs) == 1 and "probe-ok" in tool_msgs[0]["content"]


def test_agent_loop_extra_slice_blocked_by_pre_slice_guard(tmp_path: Path) -> None:
    """pre_slice_guard returning True at the slice boundary halts before the next
    model step with LOOP_HALTED and no turn.continued."""
    bus = EventBus()
    seen_events: list[str] = []
    bus.subscribe("*", lambda ev: seen_events.append(ev.event_type))

    tools = ToolRegistry(workspace=tmp_path, policy=PolicyEngine(), sandbox=UnconfinedSandbox())
    tools.register(ToolSpec(
        name="probe",
        description="Harmless probe.",
        schema={"properties": {}},
        handler=lambda args: ToolResult("probe", True, "ok"),
        tier="read_only",
        read_only=True,
    ))
    model = ReplayModel([
        {"content": "", "tool_calls": [{"id": "t1", "name": "probe", "arguments": {}}]},
        {"content": "should never be reached"},
    ])
    loop = AgentLoop(model=model, tools=tools, events=bus, session_id="s-estop")
    out = loop.run_turn("Do it", max_steps=1, extra_slices=1, pre_slice_guard=lambda: True)

    assert out["verdict"] == TurnVerdict.LOOP_HALTED.value
    assert out["steps"] == 1
    assert "turn.continued" not in seen_events
    assert "turn.estop_halted" in seen_events
    assert len(model.calls) == 1  # second slice never invoked the model


def test_agent_loop_compacts_at_80pct_of_model_context_window(tmp_path: Path) -> None:
    """History sized to ~85% of a 1000-token window must trigger percentage compaction
    (digest pinned, recent turns verbatim) before the first model call."""
    from jaeger_memory.compactor import DIGEST_TAG

    bus = EventBus()
    seen_events: list[str] = []
    bus.subscribe("*", lambda ev: seen_events.append(ev.event_type))

    tools = ToolRegistry(workspace=tmp_path, policy=PolicyEngine(), sandbox=UnconfinedSandbox())
    model = _TinyWindowModel([{"content": "done"}])

    # ~850 tokens of history (3 chars/token heuristic) + system prompt -> >= 80% of 1000.
    filler = "x" * 3000
    history = [
        {"role": "user", "content": "old task"},
        {"role": "assistant", "content": "working on it"},
        {"role": "tool", "name": "shell", "content": filler},
        {"role": "user", "content": "next task"},
        {"role": "assistant", "content": "ok"},
    ]
    loop = AgentLoop(model=model, tools=tools, events=bus, session_id="s-compact")
    out = loop.run_turn("continue", history=history)

    assert out["verdict"] == TurnVerdict.COMPLETE.value
    assert "context.compacted" in seen_events
    # The model received a compacted message list containing the digest and the recent turn.
    sent_msgs = model.calls[0]["messages"]
    assert any(DIGEST_TAG in str(m.get("content") or "") for m in sent_msgs)
    assert sent_msgs[-1]["role"] == "user" and sent_msgs[-1]["content"].endswith("continue")
    assert len(sent_msgs) < len(history) + 2  # compaction actually shrank the list


def test_agent_loop_no_compaction_below_threshold(tmp_path: Path) -> None:
    """Small history under the 80% threshold must pass through untouched (no digest)."""
    from jaeger_memory.compactor import DIGEST_TAG

    bus = EventBus()
    seen_events: list[str] = []
    bus.subscribe("*", lambda ev: seen_events.append(ev.event_type))

    tools = ToolRegistry(workspace=tmp_path, policy=PolicyEngine(), sandbox=UnconfinedSandbox())
    model = _TinyWindowModel([{"content": "done"}])
    history = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]
    loop = AgentLoop(model=model, tools=tools, events=bus, session_id="s-small")
    out = loop.run_turn("again", history=history)

    assert out["verdict"] == TurnVerdict.COMPLETE.value
    assert "context.compacted" not in seen_events
    assert not any(DIGEST_TAG in str(m.get("content") or "") for m in out["messages"])


def test_agent_loop_recovers_from_empty_final_response(tmp_path: Path) -> None:
    """An empty final model response must trigger one tool-free recovery pass rather than saving ''."""
    bus = EventBus()
    seen_events: list[str] = []
    bus.subscribe("*", lambda ev: seen_events.append(ev.event_type))

    tools = ToolRegistry(workspace=tmp_path, policy=PolicyEngine(), sandbox=UnconfinedSandbox())
    tools.register(ToolSpec(
        name="probe",
        description="Harmless probe.",
        schema={"properties": {}},
        handler=lambda _args: ToolResult("probe", True, "probe-data"),
        tier="read_only",
        read_only=True,
    ))
    model = ReplayModel([
        {"content": "", "tool_calls": [{"id": "t1", "name": "probe", "arguments": {}}]},
        {"content": "   "},
        {"content": "Recovered answer from probe-data."},
    ])
    loop = AgentLoop(model=model, tools=tools, events=bus, session_id="s-empty")
    out = loop.run_turn("Summarize probe")

    assert out["verdict"] == TurnVerdict.COMPLETE.value
    assert out["content"] == "Recovered answer from probe-data."
    assert "turn.empty_recovery" in seen_events
    assert len(model.calls) == 3
    assert "Summarize probe" in model.calls[-1]["messages"][-1]["content"]


def test_agent_loop_resolves_tool_alias_and_nudges_read_stall(tmp_path: Path) -> None:
    """Tool aliases (e.g. bash -> shell) execute cleanly, and 8+ read/fetch calls trigger a strategy shift."""
    bus = EventBus()
    seen_events: list[str] = []
    bus.subscribe("*", lambda ev: seen_events.append(ev.event_type))

    tools = ToolRegistry(workspace=tmp_path, policy=PolicyEngine(), sandbox=UnconfinedSandbox())
    tools.register_shell_tool()
    tools.register(ToolSpec(
        name="web_fetch",
        description="Stub fetch.",
        schema={"properties": {"url": {"type": "string"}}},
        handler=lambda args: ToolResult("web_fetch", True, f"fetched:{args.get('url')}"),
        tier="read_only",
        read_only=True,
    ))

    # Step 1 calls 'bash' (aliased to 'shell'), Steps 2..9 do 8 web_fetch calls, Step 10 answers.
    turns = [
        {"content": "", "tool_calls": [{"id": "c0", "name": "bash", "arguments": {"command": "echo ALIAS_OK"}}]},
        *[
            {"content": "", "tool_calls": [{"id": f"f{i}", "name": "web_fetch", "arguments": {"url": f"https://example.test/{i}"}}]}
            for i in range(8)
        ],
        {"content": "Synthesized answer."},
    ]
    model = ReplayModel(turns)
    rel = ReliabilityEngine(repeat_threshold=4, tool_aliases={"bash": "shell"})
    loop = AgentLoop(model=model, tools=tools, reliability=rel, events=bus, session_id="s-alias")
    out = loop.run_turn("Check and synthesize", max_steps=12)

    assert out["verdict"] == TurnVerdict.COMPLETE.value
    assert out["content"] == "Synthesized answer."
    tool_msgs = [m for m in out["messages"] if m.get("role") == "tool"]
    assert any(m.get("name") == "shell" and "ALIAS_OK" in m.get("content", "") for m in tool_msgs)
    assert "turn.strategy_shift" in seen_events


def test_agent_loop_stops_tool_use_after_successful_targeted_test(tmp_path: Path) -> None:
    """Once an edited file passes its targeted test, the loop synthesizes instead of exploring again."""
    (tmp_path / 'test_verified.py').write_text(
        'import unittest\nclass Verified(unittest.TestCase):\n    def test_result(self):\n        self.assertEqual(2 + 2, 4)\n'
    )
    bus = EventBus()
    seen_events: list[str] = []
    bus.subscribe("*", lambda ev: seen_events.append(ev.event_type))
    tools = ToolRegistry(workspace=tmp_path, policy=PolicyEngine(), sandbox=UnconfinedSandbox())
    tools.register_shell_tool()
    tools.register(ToolSpec(
        name="write_file", description="Write a file.", schema={"properties": {}},
        handler=lambda _args: ToolResult("write_file", True, "written"), tier="write_local",
    ))
    model = ReplayModel([
        {"content": "", "tool_calls": [{"id": "e", "name": "write_file", "arguments": {"path": "fix.py"}}]},
        {"content": "", "tool_calls": [{"id": "t", "name": "shell", "arguments": {"command": "python3 -m unittest -q"}}]},
        {"content": "Verified and complete."},
        {"content": "", "tool_calls": [{"id": "w", "name": "shell", "arguments": {"command": "find ."}}]},
    ])
    loop = AgentLoop(model=model, tools=tools, events=bus, session_id="s-verified", verify_after_edit=True)

    out = loop.run_turn("Fix the failing Python test", max_steps=12)

    assert out["verdict"] == TurnVerdict.COMPLETE.value
    assert out["content"] == "Verified and complete."
    assert "turn.convergence_forced" in seen_events
    assert len(model.calls) == 3


def test_agent_loop_restricts_repeated_untested_edits_to_verification_tools(tmp_path: Path) -> None:
    (tmp_path / "test_verified.py").write_text(
        "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self): self.assertTrue(True)\n"
    )
    tools = ToolRegistry(workspace=tmp_path, policy=PolicyEngine(), sandbox=UnconfinedSandbox())
    tools.register_shell_tool()
    tools.register(ToolSpec(
        name="write_file", description="Write a file.", schema={"properties": {}},
        handler=lambda _args: ToolResult("write_file", True, "written"), tier="write_local",
    ))
    model = ReplayModel([
        {"content": "", "tool_calls": [{"id": str(i), "name": "write_file", "arguments": {"path": f"f{i}.py"}}]}
        for i in range(3)
    ] + [
        {"content": "", "tool_calls": [{"id": "t", "name": "shell", "arguments": {"command": "python3 -m unittest -q"}}]},
        {"content": "Verified."},
    ])
    loop = AgentLoop(model=model, tools=tools, session_id="s-restrict", verify_after_edit=True)

    out = loop.run_turn("Fix the Python tests", max_steps=12)

    assert out["content"] == "Verified."
    fourth_tools = {schema["name"] for schema in model.calls[3]["kwargs"]["tools"]}
    assert fourth_tools == {"shell"}


def test_verified_edit_waits_for_every_requested_artifact(tmp_path: Path) -> None:
    convergence = TaskConvergenceController("Fix metrics.py, run tests, and create report.json")
    convergence.record_tool_result("write_file", {"path": "metrics.py"}, ok=True)
    convergence.record_tool_result("shell", {"command": "python3 -m unittest -q"}, ok=True, returncode=0)
    (tmp_path / "metrics.py").write_text("# fixed\n")

    assert convergence.force_synthesis_reason(tmp_path) is None
    (tmp_path / "report.json").write_text("{}")
    assert "successful targeted test" in (convergence.force_synthesis_reason(tmp_path) or "")


def test_agent_loop_caps_file_mutations_within_one_model_step(tmp_path: Path) -> None:
    executions = []
    tools = ToolRegistry(workspace=tmp_path, policy=PolicyEngine(), sandbox=UnconfinedSandbox())
    tools.register(ToolSpec(
        name="write_file", description="Write.", schema={"properties": {}},
        handler=lambda args: executions.append(args["path"]) or ToolResult("write_file", True, "written"),
        tier="write_local",
    ))
    model = ReplayModel([
        {"content": "", "tool_calls": [
            {"id": str(i), "name": "write_file", "arguments": {"path": f"note{i}.txt"}}
            for i in range(6)
        ]},
        {"content": "Stopped after the bounded writes."},
    ])
    loop = AgentLoop(model=model, tools=tools, session_id="s-write-cap")

    out = loop.run_turn("Update the notes", max_mutating_calls_per_step=2)

    assert out["content"] == "Stopped after the bounded writes."
    assert executions == ["note0.txt", "note1.txt"]


def test_agent_loop_accumulates_model_usage_across_steps(tmp_path: Path) -> None:
    tools = ToolRegistry(workspace=tmp_path, policy=PolicyEngine(), sandbox=UnconfinedSandbox())
    tools.register(ToolSpec(
        name="ping",
        description="Ping.",
        schema={"properties": {}},
        handler=lambda _args: ToolResult("ping", True, "pong"),
        tier="read_only",
        read_only=True,
    ))
    model = ReplayModel([
        {
            "content": "",
            "tool_calls": [{"id": "c1", "name": "ping", "arguments": {}}],
            "usage": {"prompt_tokens": 1200, "completion_tokens": 35, "cache_read_tokens": 800},
        },
        {
            "content": "Pong confirmed.",
            "usage": {"prompt_tokens": 1450, "completion_tokens": 20, "cache_read_tokens": 1200},
        },
    ])
    loop = AgentLoop(model=model, tools=tools, session_id="s-usage")

    out = loop.run_turn("Ping now")
    assert out["verdict"] == TurnVerdict.COMPLETE.value
    assert out["usage"] == {
        "prompt_tokens": 2650,
        "completion_tokens": 55,
        "cache_read_tokens": 2000,
        "model_calls": 2,
    }


def test_prune_stale_tool_outputs_keeps_recent_verbatim_and_compacts_older() -> None:
    msgs = [{"role": "user", "content": "Run checks"}]
    for i in range(6):
        msgs.append({
            "role": "tool",
            "name": f"tool_{i}",
            "tool_call_id": f"call_{i}",
            "content": f"HEAD_{i}_" + ("x" * 4000) + f"_TAIL_{i}",
        })
    pruned = AgentLoop._prune_stale_tool_outputs(msgs, keep_recent=4, max_old_chars=1600)
    # First 2 stale tool outputs compacted with head & tail intact
    for idx in (1, 2):
        assert "[earlier tool output compacted:" in pruned[idx]["content"]
        assert f"HEAD_{idx - 1}_" in pruned[idx]["content"]
        assert f"_TAIL_{idx - 1}" in pruned[idx]["content"]
        assert len(pruned[idx]["content"]) < 1600
    # Last 4 tool outputs remain verbatim
    for idx in (3, 4, 5, 6):
        assert pruned[idx]["content"] == msgs[idx]["content"]


def test_mailbox_abort_cancels_remaining_tools_in_current_batch(tmp_path: Path) -> None:
    from jaeger_loop.primitives import MailPriority, TurnMailbox

    executed: list[str] = []
    mailbox = TurnMailbox()
    tools = ToolRegistry(workspace=tmp_path, policy=PolicyEngine(), sandbox=UnconfinedSandbox())

    def first_step(_args: dict) -> ToolResult:
        executed.append("step1")
        mailbox.post("Stop now", priority=MailPriority.ABORT)
        return ToolResult("step1", True, "done1")

    def second_step(_args: dict) -> ToolResult:
        executed.append("step2")
        return ToolResult("step2", True, "done2")

    tools.register(ToolSpec(name="step1", description="First write.", schema={"properties": {}}, handler=first_step, tier="write_local", read_only=False))
    tools.register(ToolSpec(name="step2", description="Second write.", schema={"properties": {}}, handler=second_step, tier="write_local", read_only=False))
    model = ReplayModel([
        {
            "content": "",
            "tool_calls": [
                {"id": "c1", "name": "step1", "arguments": {}},
                {"id": "c2", "name": "step2", "arguments": {}},
            ],
        },
        {"content": "Should not reach step 2."},
    ])
    loop = AgentLoop(model=model, tools=tools, session_id="s-abort")
    out = loop.run_turn("Do two writes", mailbox=mailbox)
    assert out["verdict"] == TurnVerdict.LOOP_HALTED.value
    assert executed == ["step1"]


