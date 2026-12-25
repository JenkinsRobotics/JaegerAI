"""Isolated pytest suite for extensions/openjarvis/loop-guard-rlm."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any


class _StubContext:
    def __init__(self) -> None:
        self.config: dict[str, Any] = {}
        self.tools: dict[str, Any] = {}
        self.hooks: dict[str, list[Any]] = {}
        self.slots: dict[str, Any] = {}

    def register_tool(self, name: str, handler: Any = None, **_kwargs: Any) -> None:
        self.tools[name] = handler

    def on(self, hook_name: str, callback: Any) -> None:
        self.hooks.setdefault(hook_name, []).append(callback)

    def register_slot(self, slot_type: str, impl: Any) -> None:
        self.slots[slot_type] = impl


def _load_module():
    entry = Path(__file__).parent / "extension.py"
    spec = importlib.util.spec_from_file_location("oj_loop_guard_rlm_test", str(entry))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_loop_guard_detects_identical_oscillation_and_no_progress() -> None:
    mod = _load_module()
    guard = mod.LoopGuard(mod.LoopGuardConfig(max_identical_calls=3, oscillation_window=4, max_no_progress_streak=3))

    # 1. Identical loop
    identical = [
        {"tool": "read_file", "arguments": {"path": "a.py"}},
        {"tool": "read_file", "arguments": {"path": "a.py"}},
        {"tool": "read_file", "arguments": {"path": "a.py"}},
    ]
    v1 = guard.evaluate_history(identical)
    assert v1["thrashing"] is True
    assert v1["loop_type"] == "identical_loop"
    assert v1["recovery_hints"]

    # 2. A<->B oscillation
    osc = [
        {"tool": "search_files", "arguments": {"q": "1"}},
        {"tool": "read_file", "arguments": {"p": "1"}},
        {"tool": "search_files", "arguments": {"q": "2"}},
        {"tool": "read_file", "arguments": {"p": "2"}},
    ]
    v2 = guard.evaluate_history(osc)
    assert v2["thrashing"] is True
    assert v2["loop_type"] == "oscillation"

    # 3. No-progress streak
    no_prog = [
        {"tool": "t1", "arguments": {"i": 1}, "progress": False},
        {"tool": "t2", "arguments": {"i": 2}, "progress": False},
        {"tool": "t3", "arguments": {"i": 3}, "progress": False},
    ]
    v3 = guard.evaluate_history(no_prog)
    assert v3["thrashing"] is True
    assert v3["loop_type"] == "no_progress"


def test_rlm_chunk_planner_overlap_and_prompts() -> None:
    mod = _load_module()
    planner = mod.RLMChunkPlanner()
    payload = ("ERROR line\n" * 100) + ("INFO line\n" * 100)
    plan = planner.plan(payload, task="Find all ERROR lines", chunk_chars=500, overlap_chars=100, max_chunks=10)

    assert plan["chunk_count"] >= 3
    assert plan["truncated"] is False
    # Verify overlap between chunk 0 and chunk 1
    c0, c1 = plan["chunks"][0], plan["chunks"][1]
    assert c1["start_char"] == c0["end_char"] - 100
    assert "[RLM MAP 1/" in c0["map_prompt"]
    assert "[RLM REDUCE" in plan["reduce_prompt"]


def test_register_and_teardown() -> None:
    mod = _load_module()
    ctx = _StubContext()
    mod.register(ctx)
    assert "check_loop_thrash" in ctx.tools
    assert "rlm_chunk_text" in ctx.tools
    assert "orchestrator" in ctx.slots
    assert "on_tool_call" in ctx.hooks

    res = ctx.tools["rlm_chunk_text"]({"text": "abc " * 200, "chunk_chars": 200, "overlap_chars": 50})
    assert res["chunk_count"] >= 4
    mod.teardown()
