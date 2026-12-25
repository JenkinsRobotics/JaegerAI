"""Isolated pytest suite for extensions/salvaged/mscript-choreography."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest


class _StubContext:
    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self.config = dict(config or {})
        self.tools: dict[str, Any] = {}
        self.hooks: dict[str, list[Any]] = {}
        self.slots: dict[tuple[str, str], Any] = {}

    def register_tool(self, name: str, handler: Any = None, **_kwargs: Any) -> None:
        self.tools[name] = handler

    def on(self, hook_name: str, callback: Any) -> None:
        self.hooks.setdefault(hook_name, []).append(callback)

    def register_slot(self, slot_type: str, name: str, impl: Any, **_kwargs: Any) -> None:
        self.slots[(slot_type, name)] = impl


def _load_module():
    entry = Path(__file__).parent / "extension.py"
    spec = importlib.util.spec_from_file_location("salvaged_mscript_test", str(entry))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SAMPLE_SCRIPT = """
[Header start]
! Demo greet sequence
[Header end]

[Resources start]
K[1:eye]: 'characters/demo/faces/happy.json'
K[2]: 'characters/demo/faces/blink.json'
[Resources end]

[Main start]
LBL[1:top]
BITMAP K[1:eye] FG[255, 128, 0] D[1.5]
WAIT D[0.5]
BITMAP K[2] D[1.0]
[Main end]

[Track_voice start]
SAY TEXT[hello]
[Track_voice end]
"""


def test_parse_valid_mscript_and_tracks() -> None:
    mod = _load_module()
    parsed = mod.MscriptParser().parse(SAMPLE_SCRIPT)
    assert parsed["header"] == ["Demo greet sequence"]
    assert parsed["resources"] == {
        "1": "characters/demo/faces/happy.json",
        "2": "characters/demo/faces/blink.json",
    }
    assert parsed["labels"] == {"1": 0}
    assert len(parsed["main"]) == 4
    assert parsed["main"][1]["args"]["FG"] == [255, 128, 0]
    assert "Track_voice" in parsed["tracks"]
    assert parsed["warnings"] == []


def test_unknown_section_raises_value_error() -> None:
    mod = _load_module()
    bad = "[BogusSection start]\nWAIT D[1.0]\n[BogusSection end]\n"
    with pytest.raises(ValueError, match="unknown MochiScript section"):
        mod.MscriptParser().parse(bad)


def test_timeline_simulation_and_runaway_guard() -> None:
    mod = _load_module()
    sim = mod.MscriptTimelineSimulator()

    res = sim.simulate(SAMPLE_SCRIPT)
    assert res["completed"] is True
    assert res["runaway_detected"] is False
    assert res["cue_count"] == 2
    assert res["cues"][0]["time_s"] == 0.0
    assert res["cues"][0]["args"]["asset_path"] == "characters/demo/faces/happy.json"
    assert res["cues"][1]["time_s"] == 2.0
    assert res["elapsed_s"] == 3.0

    runaway_script = "[Main start]\nLBL[1]\nJMP LBL[1]\n[Main end]\n"
    runaway_res = sim.simulate(runaway_script, max_jumps_per_frame=8)
    assert runaway_res["runaway_detected"] is True
    assert runaway_res["completed"] is False


def test_register_and_teardown() -> None:
    mod = _load_module()
    ctx = _StubContext()
    mod.register(ctx)
    assert "parse_mscript" in ctx.tools
    assert "step_mscript_timeline" in ctx.tools
    assert ("orchestrator", "mscript-choreography") in ctx.slots
    assert "on_routine_run" in ctx.hooks

    out = ctx.tools["step_mscript_timeline"]({"source": SAMPLE_SCRIPT})
    assert out["cue_count"] == 2
    mod.teardown()
