"""Regression test for signalling cancellation to an in-flight tool within < 1500 ms."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

from jaeger_loop.loop import AgentLoop
from jaeger_loop.primitives import MailPriority, TurnMailbox
from jaeger_models.router import ReplayModel
from jaeger_tools.registry import ToolRegistry, ToolResult, ToolSpec


def test_inflight_tool_receives_cancel_event_promptly(tmp_path: Path) -> None:
    started = threading.Event()
    release = threading.Event()

    def _slow_tool(_args: dict[str, Any], *, cancel_event: Any = None) -> ToolResult:
        started.set()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and not release.is_set():
            if cancel_event is not None and cancel_event.is_set():
                return ToolResult("slow_probe", False, error="cancelled_by_owner")
            time.sleep(0.01)
        return ToolResult("slow_probe", True, output="completed")

    tools = ToolRegistry(workspace=tmp_path)
    tools.register(
        ToolSpec(
            name="slow_probe",
            description="Slow tool honoring cancel_event",
            schema={"type": "object", "properties": {}},
            handler=_slow_tool,
            read_only=True,
        )
    )
    model = ReplayModel([
        {"content": "", "tool_calls": [{"name": "slow_probe", "arguments": {}}]},
        {"content": "Should not run.", "tool_calls": []},
    ])
    mailbox = TurnMailbox()
    loop = AgentLoop(model=model, tools=tools, system_prompt="You are Jaeger.", progressive_tools=False)

    result_box: dict[str, Any] = {}
    t_cancel_box: list[float] = []

    def _run() -> None:
        result_box["res"] = loop.run_turn("Run slow_probe now.", mailbox=mailbox)

    worker = threading.Thread(target=_run, daemon=True)
    worker.start()
    try:
        assert started.wait(timeout=3.0), "slow_probe did not start"
        t_cancel_box.append(time.perf_counter())
        mailbox.post("Stopped by owner", priority=MailPriority.ABORT)
        worker.join(timeout=3.0)
        elapsed_ms = (time.perf_counter() - t_cancel_box[0]) * 1000.0
    finally:
        release.set()

    assert not worker.is_alive()
    assert elapsed_ms < 1500.0, f"cancel took {elapsed_ms:.1f}ms (target < 1500ms)"
    assert len(model.calls) == 1
