"""Acceptance tests for zero-tool greeting/smalltalk turn policy (Workstream A)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from jaeger_loop.loop import AgentLoop
from jaeger_loop.turn_policy import (
    classify_turn_intent,
    closes_conversation,
    evaluate_turn_policy,
)
from jaeger_models.router import ReplayModel
from jaeger_tools.registry import ToolRegistry, ToolResult, ToolSpec


def test_classify_turn_intent_and_closers() -> None:
    assert classify_turn_intent("hello") == "greeting"
    assert classify_turn_intent("Hey Jaeger!") == "greeting"
    assert classify_turn_intent("hello\n<system-reminder>Current local date/time: 2026-12-30</system-reminder>") == "greeting"
    assert classify_turn_intent("thanks, appreciate it!") == "smalltalk"
    assert closes_conversation("okay thanks, all done") is True
    assert classify_turn_intent("How much free space is left on unas?") == "task"
    assert classify_turn_intent("Read sample.txt and summarize line 1.") == "task"

    g = evaluate_turn_policy("hello")
    assert g.allow_tools is False
    assert g.policy == "greeting_zero_tools"

    s = evaluate_turn_policy("thanks, appreciate it!")
    assert s.allow_tools is False
    assert s.policy == "smalltalk_zero_tools"


def test_greeting_and_smalltalk_expose_zero_tools_in_agent_loop(tmp_path: Path) -> None:
    called: list[str] = []
    tools = ToolRegistry(workspace=tmp_path)
    tools.register(
        ToolSpec(
            name="self_health",
            description="Check health",
            schema={"type": "object", "properties": {}},
            handler=lambda _a: (called.append("self_health") or ToolResult("self_health", True, output="ok")),
            read_only=True,
        )
    )

    for utterance, expected_policy in (("hello", "greeting_zero_tools"), ("thanks, appreciate it!", "smalltalk_zero_tools")):
        model = ReplayModel([{"content": "Hi there!", "tool_calls": []}])
        loop = AgentLoop(model=model, tools=tools, system_prompt="You are Jaeger.", progressive_tools=False)
        res = loop.run_turn(utterance)
        assert res["content"] == "Hi there!"
        assert len(model.calls) == 1
        sent_tools: list[Any] = model.calls[0]["kwargs"].get("tools") or []
        assert sent_tools == []
        assert res["context_receipt"]["policy"] == expected_policy
    assert called == []
