"""Unit and integration tests for the Jaeger agent behavior benchmark harness & gate."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dev.benchmark.agent_behavior import (
    SCENARIOS,
    SCHEMA_VERSION,
    BenchmarkReceipt,
    ScenarioMetrics,
    ScenarioResult,
    ScenarioThresholds,
    evaluate_gate,
    evaluate_thresholds,
    render_markdown_summary,
)
from dev.benchmark.agent_behavior.__main__ import main as cli_main
from dev.benchmark.agent_behavior.scenarios import (
    run_04_multi_step_task_budget,
    run_14_group_mention_matched,
    run_15_group_mention_unmatched,
)
from dev.benchmark.agent_behavior.scenarios_dispatcher import (
    run_20_dispatcher_create_new_teammate,
    run_22_dispatcher_reply_threads_by_ask_id,
)

BASELINE_17_PATH = Path(__file__).resolve().parent / "baseline-56909e02a.json"
BASELINE_26_PATH = Path(__file__).resolve().parent / "baseline-56909e02a-dispatcher.json"


def _sample_receipt(
    *,
    passed: bool = True,
    tool_calls: int = 0,
    file_reads: int = 0,
    model_calls: int = 1,
    prompt_leakage: bool = False,
    cancel_latency_ms: float | None = 80.0,
    late_write_rejected: bool | None = True,
    extra_scenarios: list[ScenarioResult] | None = None,
) -> BenchmarkReceipt:
    metrics = ScenarioMetrics(
        tool_calls=tool_calls,
        file_reads=file_reads,
        model_calls=model_calls,
        context_tokens=500,
        prompt_leakage=prompt_leakage,
        cancel_latency_ms=cancel_latency_ms,
        late_write_rejected=late_write_rejected,
    )
    thresholds = ScenarioThresholds(
        max_tool_calls=0,
        max_file_reads=0,
        max_model_calls=1,
        allow_prompt_leakage=False,
        max_cancel_latency_ms=1000.0,
        require_late_write_rejected=True,
    )
    scenarios = [
        ScenarioResult(
            id="s1",
            name="Sample scenario",
            category="unit",
            metrics=metrics,
            passed=passed,
            thresholds=thresholds,
            observed_failure=None if passed else "failed",
        )
    ]
    if extra_scenarios:
        scenarios.extend(extra_scenarios)
    return BenchmarkReceipt(
        commit="56909e02a8ce3107ea17b7d11235883aadb9cda6",
        mode="scripted",
        provider="scripted-sse-omlx",
        model="scripted-bench",
        scenarios=scenarios,
    )


def test_scenario_registry_has_26_unique_scenarios() -> None:
    assert len(SCENARIOS) == 26
    ids = [s.id for s in SCENARIOS]
    assert len(set(ids)) == 26
    dispatcher_ids = [sid for sid in ids if sid.startswith(("18_", "19_", "20_", "21_", "22_", "23_", "24_", "25_", "26_"))]
    assert len(dispatcher_ids) == 9


def test_receipt_roundtrip_and_markdown(tmp_path: Path) -> None:
    receipt = _sample_receipt(passed=True)
    out = tmp_path / "receipt.json"
    receipt.write_json(out)
    loaded = BenchmarkReceipt.read_json(out)
    assert loaded.schema == SCHEMA_VERSION
    assert loaded.commit == receipt.commit
    assert loaded.passed_count == 1
    assert loaded.failed_count == 0
    raw = json.loads(out.read_text(encoding="utf-8"))
    assert raw["scenarios"][0]["pass"] is True
    md = render_markdown_summary(loaded)
    assert "jaeger.agent_behavior.v1" in md
    assert "| 01 |" in md and "s1" in md


def test_evaluate_thresholds_catches_all_dimensions() -> None:
    metrics = ScenarioMetrics(
        tool_calls=2,
        file_reads=9,
        model_calls=3,
        context_tokens=9000,
        prompt_leakage=True,
        cancel_latency_ms=2500.0,
        late_write_rejected=False,
        tools_exposed=12,
    )
    thresholds = ScenarioThresholds(
        max_tool_calls=0,
        max_file_reads=8,
        max_model_calls=1,
        max_context_tokens=4000,
        max_tools_exposed=0,
        allow_prompt_leakage=False,
        max_cancel_latency_ms=1000.0,
        require_late_write_rejected=True,
    )
    passed, reasons = evaluate_thresholds(metrics, thresholds)
    assert passed is False
    assert len(reasons) == 8


def test_gate_passes_on_equal_or_improved_and_fails_on_regression() -> None:
    base = _sample_receipt(passed=False, tool_calls=2, file_reads=10, model_calls=3)
    same = _sample_receipt(passed=False, tool_calls=2, file_reads=10, model_calls=3)
    improved = _sample_receipt(passed=True, tool_calls=0, file_reads=0, model_calls=1)
    regressed_tools = _sample_receipt(passed=False, tool_calls=3, file_reads=10, model_calls=3)
    regressed_leak = _sample_receipt(
        passed=False, tool_calls=2, file_reads=10, model_calls=3, prompt_leakage=True
    )

    assert evaluate_gate(same, base).passed is True
    imp_out = evaluate_gate(improved, base)
    assert imp_out.passed is True
    assert any("improved" in item for item in imp_out.improvements)

    assert evaluate_gate(regressed_tools, base).passed is False
    assert evaluate_gate(regressed_leak, base).passed is False
    assert evaluate_gate(same, base, strict=True).passed is False
    assert evaluate_gate(improved, base, strict=True).passed is True


def test_gate_handles_new_scenarios_in_non_strict_and_strict_modes() -> None:
    old_base = _sample_receipt(passed=True)
    new_failing = ScenarioResult(
        id="18_dispatcher_create_scoped_worker",
        name="New dispatcher scenario",
        category="dispatcher_create",
        metrics=ScenarioMetrics(),
        passed=False,
        observed_failure="missing tool_scope",
    )
    new_passing = ScenarioResult(
        id="18_dispatcher_create_scoped_worker",
        name="New dispatcher scenario",
        category="dispatcher_create",
        metrics=ScenarioMetrics(),
        passed=True,
    )
    curr_fail = _sample_receipt(passed=True, extra_scenarios=[new_failing])
    curr_pass = _sample_receipt(passed=True, extra_scenarios=[new_passing])

    non_strict = evaluate_gate(curr_fail, old_base, strict=False)
    assert non_strict.passed is True
    assert any("18_dispatcher_create_scoped_worker" in w for w in non_strict.warnings)

    strict_fail = evaluate_gate(curr_fail, old_base, strict=True)
    assert strict_fail.passed is False
    assert any("18_dispatcher_create_scoped_worker" in r for r in strict_fail.regressions)

    strict_pass = evaluate_gate(curr_pass, old_base, strict=True)
    assert strict_pass.passed is True


def test_cli_gate_exit_codes(tmp_path: Path) -> None:
    base_p = tmp_path / "base.json"
    ok_p = tmp_path / "ok.json"
    bad_p = tmp_path / "bad.json"
    _sample_receipt(passed=True, tool_calls=0).write_json(base_p)
    _sample_receipt(passed=True, tool_calls=0).write_json(ok_p)
    _sample_receipt(passed=False, tool_calls=1).write_json(bad_p)

    assert cli_main(["--list"]) == 0
    assert cli_main(["--gate", "--baseline", str(base_p), "--current", str(ok_p)]) == 0
    assert cli_main(["--gate", "--baseline", str(base_p), "--current", str(bad_p)]) == 1
    assert cli_main(["--gate", "--current", str(ok_p)]) == 2


def test_committed_baseline_receipts_schema() -> None:
    assert BASELINE_17_PATH.exists(), f"Missing original 17-scenario receipt: {BASELINE_17_PATH}"
    old_receipt = BenchmarkReceipt.read_json(BASELINE_17_PATH)
    assert old_receipt.schema == SCHEMA_VERSION
    assert len(old_receipt.scenarios) == 17
    assert old_receipt.failed_count > 0, "Historical unmodified baseline must expose real bugs"

    assert BASELINE_26_PATH.exists(), f"Missing 26-scenario dispatcher receipt: {BASELINE_26_PATH}"
    receipt = BenchmarkReceipt.read_json(BASELINE_26_PATH)
    assert receipt.schema == SCHEMA_VERSION
    assert len(receipt.scenarios) == 26
    assert receipt.passed_count == 26 and receipt.failed_count == 0, "Ratcheted 26-scenario baseline must hold 26/26"


@pytest.mark.asyncio
async def test_group_mention_scenarios_live() -> None:
    matched = await run_14_group_mention_matched("scripted")
    unmatched = await run_15_group_mention_unmatched("scripted")
    assert matched.passed is True
    assert matched.metrics.model_calls == 1
    assert unmatched.passed is True
    assert unmatched.metrics.model_calls == 0


@pytest.mark.asyncio
async def test_multi_step_and_dispatcher_passing_scenarios_live() -> None:
    res = await run_04_multi_step_task_budget("scripted")
    assert res.passed is True
    assert res.metrics.tool_calls == 2
    assert res.metrics.file_reads == 1

    tm = await run_20_dispatcher_create_new_teammate("scripted")
    assert tm.passed is True

    ask = await run_22_dispatcher_reply_threads_by_ask_id("scripted")
    assert ask.passed is True

