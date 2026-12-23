"""Phase 8B regression tests for the Engineering Quality Feedback Loop."""

from __future__ import annotations

from pathlib import Path

from jaeger_loop import AgentLoop
from jaeger_loop.quality_gate import (
    format_quality_gate_nudge,
    inspect_python_file_quality,
    snapshot_file_quality_baseline,
)


def _complex_fn_source(name: str = "monster", branches: int = 18) -> str:
    lines = [f"def {name}(x):"]
    for i in range(branches):
        lines.append(f"    if x == {i}:")
        lines.append(f"        return {i}")
    lines.append("    try:")
    lines.append("        return x + 1")
    lines.append("    except Exception:")
    lines.append("        pass")
    lines.append("    return -1")
    return "\n".join(lines) + "\n"


def test_quality_gate_catches_new_debt_and_ignores_preexisting_baseline(tmp_path: Path) -> None:
    legacy = tmp_path / "legacy.py"
    legacy.write_text(_complex_fn_source("old_legacy", branches=18), encoding="utf-8")

    baseline: dict = {}
    snapshot_file_quality_baseline(tmp_path, ["legacy.py", "fresh.py"], baseline)

    # Touching legacy.py without worsening old_legacy must NOT trigger a rewrite nudge.
    assert format_quality_gate_nudge(tmp_path, ["legacy.py"], baseline) is None

    # Adding a brand-new complex function + silent except in fresh.py MUST trigger a nudge.
    fresh = tmp_path / "fresh.py"
    fresh.write_text(_complex_fn_source("newly_added", branches=18), encoding="utf-8")
    nudge = format_quality_gate_nudge(tmp_path, ["fresh.py"], baseline)
    assert nudge is not None
    assert "Engineering Quality Gate" in nudge
    assert "newly_added" in nudge
    assert "cyclomatic complexity" in nudge
    assert "silent broad" in nudge

    # Refactoring fresh.py cleanly clears all findings.
    fresh.write_text("def newly_added(x: int) -> int:\n    return x if 0 <= x < 18 else x + 1\n", encoding="utf-8")
    assert inspect_python_file_quality(fresh) == []
    assert format_quality_gate_nudge(tmp_path, ["fresh.py"], baseline) is None


def test_agent_loop_triggers_bounded_quality_refactor_nudge(tmp_path: Path) -> None:
    """AgentLoop runs one bounded quality-gate refactor nudge on newly introduced Python debt."""
    bad_code = _complex_fn_source("dispatch_all", branches=18)
    clean_code = "def dispatch_all(x: int) -> int:\n    return x if 0 <= x < 18 else -1\n"

    class _Tools:
        def list_tools(self):
            return [
                {"name": "write_file", "description": "write", "input_schema": {"type": "object"}},
                {"name": "shell", "description": "run", "input_schema": {"type": "object"}},
            ]

        def execute(self, name: str, args: dict):
            from jaeger_contracts import ToolResult

            if name == "write_file":
                (tmp_path / args["path"]).write_text(args["content"], encoding="utf-8")
                return ToolResult("write_file", True, output=f"wrote {args['path']}")
            return ToolResult("shell", True, output="1 passed in 0.05s", metadata={"exit_code": 0})

    class _Model:
        name = "test-model"
        calls = 0

        def complete(self, messages, **_kw):
            self.calls += 1
            if self.calls == 1:
                return {
                    "content": "",
                    "tool_calls": [{"id": "c1", "name": "write_file", "arguments": {"path": "app.py", "content": bad_code}}],
                }
            if self.calls == 2:
                return {
                    "content": "",
                    "tool_calls": [{"id": "c2", "name": "shell", "arguments": {"command": "pytest"}}],
                }
            if self.calls == 3:
                # Model tries to finish before refactoring; quality gate should nudge it!
                return {"content": "Implemented dispatch_all and tests pass.", "tool_calls": []}
            if self.calls == 4:
                # Verify quality gate nudge was injected
                assert any("Engineering Quality Gate" in str(m.get("content") or "") for m in messages)
                return {
                    "content": "",
                    "tool_calls": [{"id": "c3", "name": "write_file", "arguments": {"path": "app.py", "content": clean_code}}],
                }
            if self.calls == 5:
                return {
                    "content": "",
                    "tool_calls": [{"id": "c4", "name": "shell", "arguments": {"command": "pytest"}}],
                }
            return {"content": "Refactored dispatch_all cleanly and re-verified tests.", "tool_calls": []}

    from types import SimpleNamespace

    model = _Model()
    events: list[str] = []
    bus = SimpleNamespace(publish=lambda topic, _payload=None, **_kw: events.append(topic))
    loop = AgentLoop(model=model, tools=_Tools(), workspace=tmp_path, events=bus)
    res = loop.run_turn("Implement app.py and verify it.")
    assert res["verdict"] == "complete"
    assert "turn.quality_gate_nudge" in events
    assert "def dispatch_all(x: int)" in (tmp_path / "app.py").read_text(encoding="utf-8")
