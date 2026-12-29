"""Real-execution regression tests for P0 execution reliability stabilization.

Covers:
1. tool_call / extract_tool_call `name` collision and shorthand coercion.
2. Pre-invocation required/type validation with structured `invalid_arguments` errors.
3. Duplicate invalid tool-call short-circuiting and bounded loop halt on varied invalid calls.
4. Subprocess liveness heartbeats and prompt cancellation with process-group cleanup.
5. TurnLivenessWatchdog reporting last activity label on timeout.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from jaeger_authority import PolicyEngine, UnconfinedSandbox
from jaeger_contracts import ToolResult
from jaeger_events import EventBus
from jaeger_loop import AgentLoop
from jaeger_loop.liveness import TurnLivenessWatchdog
from jaeger_memory import SqliteStateMemory
from jaeger_models import ReplayModel
from jaeger_reliability import ReliabilityEngine
from jaeger_tools import ToolRegistry, ToolSpec
from jaeger_tools.arg_coercion import extract_tool_call
from jaeger_tools.builtins_bridge import register_progressive_tool_bridge
from jaeger_tools.registry import (
    _communicate_with_liveness,
    bind_tool_execution_controls,
    run_tool_command,
)


def _skill_registry(ws: Path) -> tuple[ToolRegistry, list[dict[str, Any]]]:
    reg = ToolRegistry(workspace=ws, policy=PolicyEngine(), sandbox=UnconfinedSandbox())
    invocations: list[dict[str, Any]] = []

    def load_workspace_skill(args: dict[str, Any]) -> ToolResult:
        invocations.append(dict(args))
        return ToolResult(tool_name="load_workspace_skill", ok=True, output=f"loaded:{args['name']}")

    def typed_query(args: dict[str, Any]) -> ToolResult:
        invocations.append(dict(args))
        return ToolResult(tool_name="typed_query", ok=True, output=f"limit={args['limit']}")

    reg.register(
        ToolSpec(
            name="load_workspace_skill",
            description="Load a workspace skill by name.",
            schema={
                "type": "object",
                "properties": {"name": {"type": "string", "description": "Skill name"}},
                "required": ["name"],
            },
            handler=load_workspace_skill,
            tier="read_only",
            read_only=True,
        )
    )
    reg.register(
        ToolSpec(
            name="typed_query",
            description="Query with integer limit.",
            schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "limit": {"type": "integer"},
                },
                "required": ["query", "limit"],
            },
            handler=typed_query,
            tier="read_only",
            read_only=True,
        )
    )
    register_progressive_tool_bridge(reg)
    return reg, invocations


def test_extract_tool_call_preserves_name_argument_when_tool_key_present() -> None:
    target, args, err = extract_tool_call({"tool": "load_workspace_skill", "name": "jaeger-bug-defense"})
    assert err is None
    assert target == "load_workspace_skill"
    assert args == {"name": "jaeger-bug-defense"}


def test_tool_call_bridge_executes_load_workspace_skill_with_name_and_shorthand(tmp_path: Path) -> None:
    reg, invocations = _skill_registry(tmp_path)
    res_flat = reg.execute("tool_call", {"tool": "load_workspace_skill", "name": "jaeger-bug-defense"})
    assert res_flat.ok is True
    assert res_flat.output == "loaded:jaeger-bug-defense"

    res_alias = reg.execute(
        "tool_call",
        {"tool": "load_workspace_skill", "arguments": {"skill_id": "demo-skill"}},
    )
    assert res_alias.ok is True
    assert res_alias.output == "loaded:demo-skill"

    res_str = reg.execute(
        "tool_call",
        {"tool": "load_workspace_skill", "arguments": "shorthand-skill"},
    )
    assert res_str.ok is True
    assert res_str.output == "loaded:shorthand-skill"
    assert [i["name"] for i in invocations] == ["jaeger-bug-defense", "demo-skill", "shorthand-skill"]


def test_pre_invocation_validation_returns_structured_error_without_calling_handler(tmp_path: Path) -> None:
    reg, invocations = _skill_registry(tmp_path)

    missing = reg.execute("tool_call", {"tool": "load_workspace_skill", "arguments": {}})
    assert missing.ok is False
    assert missing.metadata.get("error_code") == "invalid_arguments"
    assert missing.metadata.get("via_tool_call") is True
    assert missing.metadata.get("target_tool") == "load_workspace_skill"
    assert "name" in (missing.metadata.get("missing_required") or [])
    assert "When using tool_call, pass:" in (missing.error or missing.output)
    assert invocations == []

    wrong_type = reg.execute("typed_query", {"query": "status", "limit": "not-an-int"})
    assert wrong_type.ok is False
    assert wrong_type.metadata.get("error_code") == "invalid_arguments"
    assert wrong_type.metadata.get("type_errors")
    assert invocations == []


def test_reliability_engine_detects_varied_consecutive_invalid_argument_loops() -> None:
    eng = ReliabilityEngine(repeat_threshold=3)
    history = [
        {
            "tool": "tool_call",
            "target_tool": "load_workspace_skill",
            "error_code": "invalid_arguments",
            "args": {"tool": "load_workspace_skill", "arguments": {}},
            "ok": False,
        },
        {
            "tool": "tool_call",
            "target_tool": "load_workspace_skill",
            "error_code": "invalid_arguments",
            "args": {"tool": "load_workspace_skill", "arguments": {"foo": 1}},
            "ok": False,
        },
        {
            "tool": "tool_call",
            "target_tool": "load_workspace_skill",
            "error_code": "invalid_arguments",
            "args": {"tool": "load_workspace_skill", "arguments": {"bar": 2}},
            "ok": False,
        },
    ]
    assert eng.check_loop(history) is True


def test_agent_loop_short_circuits_duplicate_invalid_call_and_halts_varied_invalid_loop(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    reg, invocations = _skill_registry(ws)
    mem = SqliteStateMemory(tmp_path / "state")
    rel = ReliabilityEngine(repeat_threshold=3)
    bus = EventBus()
    short_circuited_events: list[dict[str, Any]] = []
    bus.subscribe(
        "tool.result",
        lambda ev: short_circuited_events.append(dict(ev.payload)) if ev.payload.get("short_circuited") else None,
    )

    model = ReplayModel(
        [
            {
                "content": "",
                "tool_calls": [
                    {"id": "t1", "name": "tool_call", "arguments": {"tool": "load_workspace_skill", "arguments": {}}}
                ],
            },
            {
                "content": "",
                "tool_calls": [
                    {"id": "t2", "name": "tool_call", "arguments": {"tool": "load_workspace_skill", "arguments": {}}}
                ],
            },
            {
                "content": "",
                "tool_calls": [
                    {
                        "id": "t3",
                        "name": "tool_call",
                        "arguments": {"tool": "load_workspace_skill", "arguments": {"wrong": "x"}},
                    }
                ],
            },
            {
                "content": "",
                "tool_calls": [
                    {
                        "id": "t4",
                        "name": "tool_call",
                        "arguments": {"tool": "load_workspace_skill", "arguments": {"wrong": "y"}},
                    }
                ],
            },
        ]
    )
    loop = AgentLoop(
        model=model,
        tools=reg,
        memory=mem,
        reliability=rel,
        events=bus,
        session_id="sess_p0_test",
    )
    result = loop.run_turn("Load the skill", max_steps=8)

    assert invocations == []
    assert result["verdict"] == "loop_halted"
    tool_msgs = [str(m.get("content") or "") for m in result.get("messages", []) if m.get("role") == "tool"]
    assert any("duplicate invalid call blocked" in msg.lower() for msg in tool_msgs)
    assert any(
        m.get("role") == "user" and "LOOP WARNING" in str(m.get("content") or "")
        for m in result.get("messages", [])
    )


def test_subprocess_emits_liveness_heartbeats_and_cancels_promptly(tmp_path: Path) -> None:
    beats: list[str] = []
    cancel = threading.Event()

    # 1. Legitimate running command emits liveness heartbeats and succeeds
    with subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(0.55); print('alive-ok')"],
        cwd=tmp_path,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as proc:
        out_b, _err_b, cancelled = _communicate_with_liveness(
            proc,
            name="test_sleep",
            timeout=5.0,
            cancel_event=cancel,
            heartbeat=beats.append,
            heartbeat_interval_s=0.1,
        )
    assert cancelled is False
    assert "alive-ok" in out_b.decode("utf-8", errors="replace")
    assert len(beats) >= 2
    assert all(b == "tool_running:test_sleep" for b in beats)

    # 2. Long-running command cancelled via bound cancel_event terminates promptly
    cancel2 = threading.Event()
    beats2: list[str] = []

    def _trigger_cancel() -> None:
        time.sleep(0.15)
        cancel2.set()

    t = threading.Thread(target=_trigger_cancel, daemon=True)
    t.start()
    t0 = time.monotonic()
    with bind_tool_execution_controls(cancel_event=cancel2, heartbeat=beats2.append):
        cancelled_res = run_tool_command(
            "shell",
            [sys.executable, "-c", "import time; time.sleep(30)"],
            cwd=tmp_path,
            timeout=15.0,
            env=dict(os.environ),
            restricted=False,
            receipt={},
        )
    elapsed = time.monotonic() - t0
    t.join(timeout=2.0)

    assert elapsed < 3.0
    assert isinstance(cancelled_res, ToolResult)
    assert cancelled_res.ok is False
    assert "cancelled" in (cancelled_res.error or "").lower()
    assert cancelled_res.metadata.get("cancelled") is True


def test_turn_liveness_watchdog_records_and_reports_last_activity() -> None:
    timed_out: list[str] = []
    wd = TurnLivenessWatchdog(
        session_id="sess_wd_test",
        timeout_s=0.12,
        poll_s=0.02,
        on_timeout=lambda _snap, reason: timed_out.append(reason),
    )
    wd.start()
    try:
        wd.touch(label="cli_stream:codex")
        deadline = time.monotonic() + 2.0
        while not wd.fired and time.monotonic() < deadline:
            time.sleep(0.02)
    finally:
        wd.stop()
    assert wd.fired is True
    assert wd.last_activity_label == "cli_stream:codex"
    assert timed_out and "cli_stream:codex" in timed_out[0]
