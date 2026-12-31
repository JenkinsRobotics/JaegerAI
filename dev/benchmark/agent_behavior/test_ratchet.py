"""Ratchet rules: regressions fail, improvements raise, equals stay, nothing lowers."""

from __future__ import annotations

from pathlib import Path

from dev.benchmark.agent_behavior.__main__ import main as cli_main
from dev.benchmark.agent_behavior.metrics import (
    BenchmarkReceipt,
    ScenarioMetrics,
    ScenarioResult,
)
from dev.benchmark.agent_behavior.ratchet import plan_ratchet


def _receipt(*, passed: bool, tool_calls: int = 1, prompt_leakage: bool = False) -> BenchmarkReceipt:
    return BenchmarkReceipt(
        commit="test",
        mode="scripted",
        provider="scripted",
        model="scripted",
        scenarios=[
            ScenarioResult(
                id="01_greeting_zero_tools",
                name="greeting",
                category="A",
                metrics=ScenarioMetrics(tool_calls=tool_calls, prompt_leakage=prompt_leakage),
                passed=passed,
            )
        ],
    )


def test_regression_fails_and_does_not_update() -> None:
    base = _receipt(passed=True, tool_calls=0)
    worse = _receipt(passed=False, tool_calls=2)
    plan = plan_ratchet(worse, base)
    assert plan.regressions
    assert plan.updated is None


def test_improvement_updates_baseline() -> None:
    base = _receipt(passed=False, tool_calls=2)
    better = _receipt(passed=True, tool_calls=0)
    plan = plan_ratchet(better, base)
    assert plan.updated is not None
    assert plan.updated.scenarios[0].passed is True
    assert plan.updated.scenarios[0].metrics.tool_calls == 0


def test_equal_score_passes_without_rewrite() -> None:
    base = _receipt(passed=True, tool_calls=1)
    same = _receipt(passed=True, tool_calls=1)
    plan = plan_ratchet(same, base)
    assert plan.regressions == []
    assert plan.updated is None
    assert plan.improvements == []


def test_update_never_lowers_a_metric() -> None:
    base = _receipt(passed=True, tool_calls=0)
    # More tool calls is a regression, so the baseline stays untouched.
    worse = _receipt(passed=True, tool_calls=4)
    plan = plan_ratchet(worse, base)
    assert plan.updated is None
    assert any("tool_calls" in item for item in plan.regressions)


def test_cli_update_baseline_refuses_regression_and_raises_improvement(tmp_path: Path) -> None:
    base_p = tmp_path / "base.json"
    _receipt(passed=False, tool_calls=2).write_json(base_p)
    better_p = tmp_path / "better.json"
    _receipt(passed=True, tool_calls=0).write_json(better_p)
    worse_p = tmp_path / "worse.json"
    _receipt(passed=False, tool_calls=5).write_json(worse_p)

    assert cli_main(["--update-baseline", "--baseline", str(base_p), "--current", str(better_p)]) == 0
    raised = BenchmarkReceipt.read_json(base_p)
    assert raised.scenarios[0].passed is True
    assert raised.scenarios[0].metrics.tool_calls == 0

    assert cli_main(["--update-baseline", "--baseline", str(base_p), "--current", str(worse_p)]) == 1
    kept = BenchmarkReceipt.read_json(base_p)
    assert kept.scenarios[0].passed is True
    assert kept.scenarios[0].metrics.tool_calls == 0

    assert cli_main(["--gate", "--baseline", str(base_p), "--current", str(better_p)]) == 0
