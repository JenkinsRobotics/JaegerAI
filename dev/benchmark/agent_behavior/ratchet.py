"""Deliberate baseline ratchet for the agent behavior benchmark.

--gate only compares. --update-baseline is the only writer, and it only
raises a committed baseline: a scenario may move FAIL -> PASS, and a
metric may only move in the better direction. A regression refuses the
write, so the baseline is never lowered.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field

from .metrics import BenchmarkReceipt, ScenarioResult, evaluate_gate


@dataclass
class RatchetResult:
    regressions: list[str] = field(default_factory=list)
    improvements: list[str] = field(default_factory=list)
    updated: BenchmarkReceipt | None = None


def metric_improvements(current: BenchmarkReceipt, baseline: BenchmarkReceipt) -> list[str]:
    """Better-than-baseline metrics that are not regressions."""
    found: list[str] = []
    base_map = {s.id: s for s in baseline.scenarios}
    for curr in current.scenarios:
        base = base_map.get(curr.id)
        if base is None:
            found.append(f"{curr.id}: new scenario not present in baseline")
            continue
        if not base.passed and curr.passed:
            found.append(f"{curr.id}: improved FAIL -> PASS")
        bm, cm = base.metrics, curr.metrics
        if cm.tool_calls < bm.tool_calls:
            found.append(f"{curr.id}: tool_calls improved {bm.tool_calls} -> {cm.tool_calls}")
        if cm.file_reads < bm.file_reads:
            found.append(f"{curr.id}: file_reads improved {bm.file_reads} -> {cm.file_reads}")
        if cm.model_calls < bm.model_calls:
            found.append(f"{curr.id}: model_calls improved {bm.model_calls} -> {cm.model_calls}")
        if bm.prompt_leakage and not cm.prompt_leakage:
            found.append(f"{curr.id}: prompt_leakage improved True -> False")
        if bm.late_write_rejected is not True and cm.late_write_rejected is True:
            found.append(f"{curr.id}: late_write_rejected improved to True")
        if (
            bm.cancel_latency_ms is not None
            and cm.cancel_latency_ms is not None
            and cm.cancel_latency_ms < bm.cancel_latency_ms
        ):
            found.append(
                f"{curr.id}: cancel_latency_ms improved "
                f"{bm.cancel_latency_ms:.1f} -> {cm.cancel_latency_ms:.1f}"
            )
    return found


def _raise_scenario(base: ScenarioResult, curr: ScenarioResult) -> ScenarioResult:
    raised = deepcopy(base)
    if not base.passed and curr.passed:
        raised.passed = True
        raised.observed_failure = curr.observed_failure
    bm, cm = raised.metrics, curr.metrics
    if cm.tool_calls < bm.tool_calls:
        bm.tool_calls = cm.tool_calls
    if cm.file_reads < bm.file_reads:
        bm.file_reads = cm.file_reads
    if cm.model_calls < bm.model_calls:
        bm.model_calls = cm.model_calls
    if bm.prompt_leakage and not cm.prompt_leakage:
        bm.prompt_leakage = False
    if bm.late_write_rejected is not True and cm.late_write_rejected is True:
        bm.late_write_rejected = True
    if (
        bm.cancel_latency_ms is not None
        and cm.cancel_latency_ms is not None
        and cm.cancel_latency_ms < bm.cancel_latency_ms
    ):
        bm.cancel_latency_ms = cm.cancel_latency_ms
    elif bm.cancel_latency_ms is None and cm.cancel_latency_ms is not None:
        bm.cancel_latency_ms = cm.cancel_latency_ms
    return raised


def plan_ratchet(
    current: BenchmarkReceipt,
    baseline: BenchmarkReceipt | None,
    *,
    strict: bool = False,
) -> RatchetResult:
    """Return the raised baseline, or regressions and no updated receipt."""
    if baseline is None:
        return RatchetResult(
            improvements=["baseline created from this run"],
            updated=deepcopy(current),
        )
    outcome = evaluate_gate(current, baseline, strict=strict)
    if not outcome.passed:
        return RatchetResult(regressions=list(outcome.regressions))
    improvements = metric_improvements(current, baseline)
    if not improvements:
        return RatchetResult()
    raised = deepcopy(baseline)
    curr_map = {s.id: s for s in current.scenarios}
    merged: list[ScenarioResult] = []
    for base_s in baseline.scenarios:
        curr_s = curr_map.get(base_s.id)
        merged.append(base_s if curr_s is None else _raise_scenario(base_s, curr_s))
    known = {s.id for s in baseline.scenarios}
    for curr_s in current.scenarios:
        if curr_s.id not in known:
            merged.append(deepcopy(curr_s))
    raised.scenarios = merged
    raised.commit = current.commit
    raised.mode = current.mode
    raised.provider = current.provider
    raised.model = current.model
    raised.created_at = current.created_at
    return RatchetResult(improvements=improvements, updated=raised)
