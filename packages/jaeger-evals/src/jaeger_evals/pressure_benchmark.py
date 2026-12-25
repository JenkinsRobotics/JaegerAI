"""Phase 7 Pressure Benchmark Harness (`jaeger-evals`, 7A–7F).

Methodology `p7f-v2`:
  - Normalized input/cached/uncached token accounting across inclusive (OpenAI/Codex/Jaeger)
    and exclusive (Hermes state.db / Anthropic) providers.
  - Explicit `None` for unavailable telemetry instead of fabricated zeros.
  - Exact wall-clock time, peak RSS, and partial telemetry preserved on timeout/failure/cancel.
  - Separate statistics for completed, failed, timed-out, and cancelled executions.
  - 7A long-horizon multi-turn stateful execution, 7B cross-session transfer,
    7C unattended single-brief ownership, 7D blind independent quality auditing,
    7E randomized multi-trial consistency.
"""

from __future__ import annotations

import json
import logging
import os
import random
import re
import statistics
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .quality_audit import QualityAuditReport, audit_workspace_quality, export_blind_review_pack

logger = logging.getLogger(__name__)

METHODOLOGY_VERSION = "p7f-v2"


def normalize_provider_tokens(
    *,
    provider_style: str,
    reported_input: int | None,
    reported_cached: int | None,
) -> tuple[int | None, int | None, int | None]:
    """Normalize provider token counts to `(total_input, uncached_input, cached_input)`.

    - ``inclusive`` (OpenAI / Codex / Jaeger): `reported_input` already includes `reported_cached`.
    - ``exclusive`` (Hermes `state.db` / Anthropic): `reported_input` excludes `reported_cached`.
    Returns `(None, None, None)` when measurements are unavailable (never fabricates 0).
    """
    if reported_input is None and reported_cached is None:
        return None, None, None
    style = (provider_style or "inclusive").strip().lower()
    in_val = max(0, int(reported_input)) if reported_input is not None else None
    cache_val = max(0, int(reported_cached)) if reported_cached is not None else 0
    if in_val is None:
        return None, None, cache_val
    if style == "exclusive":
        total = in_val + cache_val
        return total, in_val, cache_val
    # Default: inclusive (OpenAI Responses / Chat Completions)
    clamped_cached = min(cache_val, in_val)
    return in_val, max(0, in_val - clamped_cached), clamped_cached


@dataclass(frozen=True)
class RunTelemetry:
    """Complete normalized execution and resource telemetry for one agent scenario trial."""

    requested_model: str
    actual_models_used: tuple[str, ...] = ()
    reasoning_effort: str | None = None
    execution_status: str = "completed"  # "completed" | "failed" | "timeout" | "cancelled"
    fallback_occurred: bool = False
    total_input_tokens: int | None = None
    uncached_input_tokens: int | None = None
    cached_tokens: int | None = None
    output_tokens: int | None = None
    tool_calls: int | None = None
    retries: int | None = None
    context_compactions: int | None = None
    peak_rss_mb: float | None = None
    wall_clock_s: float = 0.0
    human_interventions: int = 0
    turns_executed: int = 1
    session_ids: tuple[str, ...] = ()
    # Backward-compat alias for callers passing `input_tokens` directly (treated as inclusive total)
    input_tokens: int | None = None
    per_turn_telemetry: tuple[dict[str, Any], ...] = ()

    def __post_init__(self) -> None:
        if self.total_input_tokens is None and self.input_tokens is not None:
            tot, uncached, cached = normalize_provider_tokens(
                provider_style="inclusive",
                reported_input=self.input_tokens,
                reported_cached=self.cached_tokens,
            )
            object.__setattr__(self, "total_input_tokens", tot)
            if self.uncached_input_tokens is None:
                object.__setattr__(self, "uncached_input_tokens", uncached)
            if self.cached_tokens is None and cached is not None:
                object.__setattr__(self, "cached_tokens", cached)
        elif self.total_input_tokens is not None and self.uncached_input_tokens is None:
            cached = self.cached_tokens or 0
            object.__setattr__(self, "uncached_input_tokens", max(0, self.total_input_tokens - min(cached, self.total_input_tokens)))

    @property
    def cache_hit_ratio(self) -> float | None:
        if self.total_input_tokens is None or self.cached_tokens is None or self.total_input_tokens <= 0:
            return None
        return min(1.0, max(0.0, self.cached_tokens / self.total_input_tokens))

    def to_dict(self) -> dict[str, Any]:
        ratio = self.cache_hit_ratio
        return {
            "requested_model": self.requested_model,
            "actual_models_used": list(self.actual_models_used),
            "reasoning_effort": self.reasoning_effort,
            "execution_status": self.execution_status,
            "fallback_occurred": self.fallback_occurred,
            "total_input_tokens": self.total_input_tokens,
            "uncached_input_tokens": self.uncached_input_tokens,
            "cached_tokens": self.cached_tokens,
            "output_tokens": self.output_tokens,
            "cache_hit_ratio": round(ratio, 4) if ratio is not None else None,
            "tool_calls": self.tool_calls,
            "retries": self.retries,
            "context_compactions": self.context_compactions,
            "peak_rss_mb": round(self.peak_rss_mb, 2) if self.peak_rss_mb is not None else None,
            "wall_clock_s": round(self.wall_clock_s, 2),
            "human_interventions": self.human_interventions,
            "turns_executed": self.turns_executed,
            "session_ids": list(self.session_ids),
            "per_turn_telemetry": list(self.per_turn_telemetry),
        }


@dataclass(frozen=True)
class PressureScenario:
    """One unseen Phase 7/8 pressure assignment (7A, 7B, 7C, or 8E multi-session maintenance)."""

    scenario_id: str
    phase: str
    title: str
    kind: str  # "long_horizon" | "cross_session_transfer" | "unattended_ownership" | "multi_session_maintenance"
    files: Mapping[str, str]
    turns: tuple[str, ...]
    grader_code: str
    transfer_files: Mapping[str, str] = field(default_factory=dict)
    transfer_prompt: str = ""
    transfer_grader_code: str = ""
    allowed_third_party: tuple[str, ...] = ()
    quality_ui_probe_code: str = ""
    session_turns: tuple[tuple[str, ...], ...] = ()
    session_graders: tuple[str, ...] = ()


@dataclass(frozen=True)
class PressureTrialResult:
    """Graded result + telemetry + quality audit for one (scenario, trial, agent)."""

    scenario_id: str
    phase: str
    trial_index: int
    execution_order_pos: int
    agent_label: str
    passed: bool
    checks_passed: int
    checks_total: int
    telemetry: RunTelemetry
    quality: QualityAuditReport | None = None
    learn_passed: bool | None = None
    transfer_passed: bool | None = None
    learn_telemetry: RunTelemetry | None = None
    transfer_telemetry: RunTelemetry | None = None
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "scenario_id": self.scenario_id,
            "phase": self.phase,
            "trial_index": self.trial_index,
            "execution_order_pos": self.execution_order_pos,
            "agent_label": self.agent_label,
            "passed": self.passed,
            "execution_status": self.telemetry.execution_status,
            "checks_passed": self.checks_passed,
            "checks_total": self.checks_total,
            "telemetry": self.telemetry.to_dict(),
            "quality": self.quality.to_dict() if self.quality is not None else None,
            "notes": list(self.notes),
        }
        if self.learn_passed is not None or self.transfer_passed is not None:
            out["transfer"] = {
                "learn_passed": self.learn_passed,
                "transfer_passed": self.transfer_passed,
                "learn_telemetry": self.learn_telemetry.to_dict() if self.learn_telemetry else None,
                "transfer_telemetry": self.transfer_telemetry.to_dict() if self.transfer_telemetry else None,
            }
        return out


@dataclass
class AgentExecutionOutput:
    """Return contract for a live or mock agent adapter executing one session."""

    replies: tuple[str, ...]
    telemetry: RunTelemetry
    error: str = ""


AgentSessionRunner = Callable[[PressureScenario, Path, Sequence[str], str], AgentExecutionOutput]


def load_pressure_scenarios_from_file(path: Path | str) -> tuple[PressureScenario, ...]:
    """Load unseen Phase 7 pressure scenarios from an external JSON pack outside the repo."""
    raw = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
    rows = raw.get("scenarios") if isinstance(raw, Mapping) else raw
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"Expected non-empty scenarios list in {path}")
    out: list[PressureScenario] = []
    for item in rows:
        if not isinstance(item, Mapping):
            raise ValueError("Each scenario must be a JSON object")
        turns = item.get("turns")
        if isinstance(turns, str):
            turns_tuple = (turns,)
        elif isinstance(turns, list) and turns:
            turns_tuple = tuple(str(t) for t in turns)
        else:
            raise ValueError(f"Scenario {item.get('scenario_id')!r} needs non-empty turns")
        raw_sess_turns = item.get("session_turns") or ()
        parsed_sess_turns = tuple(
            tuple(str(t) for t in grp) for grp in raw_sess_turns if isinstance(grp, list) and grp
        )
        raw_sess_graders = item.get("session_graders") or ()
        parsed_sess_graders = tuple(str(g) for g in raw_sess_graders if isinstance(g, str))
        out.append(
            PressureScenario(
                scenario_id=str(item["scenario_id"]),
                phase=str(item["phase"]),
                title=str(item.get("title") or item["scenario_id"]),
                kind=str(item["kind"]),
                files={str(k): str(v) for k, v in (item.get("files") or {}).items()},
                turns=turns_tuple,
                grader_code=str(item["grader_code"]),
                transfer_files={str(k): str(v) for k, v in (item.get("transfer_files") or {}).items()},
                transfer_prompt=str(item.get("transfer_prompt") or ""),
                transfer_grader_code=str(item.get("transfer_grader_code") or ""),
                allowed_third_party=tuple(str(x) for x in (item.get("allowed_third_party") or ())),
                quality_ui_probe_code=str(item.get("quality_ui_probe_code") or ""),
                session_turns=parsed_sess_turns,
                session_graders=parsed_sess_graders,
            )
        )
    return tuple(out)


def _materialize_files(files: Mapping[str, str], dest: Path) -> Path:
    dest_resolved = dest.resolve()
    dest_resolved.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        if Path(rel).is_absolute():
            raise ValueError(f"Benchmark file path must be relative: {rel!r}")
        target = (dest_resolved / rel).resolve()
        if not target.is_relative_to(dest_resolved):
            raise ValueError(f"Benchmark file path escapes workspace: {rel!r}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return dest_resolved


def _run_python_grader(grader_code: str, workspace: Path, *, timeout_s: float = 60.0) -> tuple[bool, int, int, str]:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        proc = subprocess.run(
            [sys.executable, "-B", "-c", grader_code, str(workspace)],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False, 0, 1, f"grader timed out after {timeout_s:.0f}s"
    if proc.returncode == 0:
        m = re.search(r"PASS:(\d+)/(\d+)", proc.stdout or "")
        passed_n = int(m.group(1)) if m else 1
        total_n = int(m.group(2)) if m else 1
        return True, passed_n, total_n, ""
    err = (proc.stderr or proc.stdout or "").strip()[-500:]
    return False, 0, 1, err


def _sum_opt(a: int | None, b: int | None) -> int | None:
    if a is None and b is None:
        return None
    return (a or 0) + (b or 0)


def _max_opt(a: float | None, b: float | None) -> float | None:
    if a is None and b is None:
        return None
    if a is None:
        return b
    if b is None:
        return a
    return max(a, b)


def _combine_status(a: str, b: str) -> str:
    for bad in ("timeout", "cancelled", "failed"):
        if a == bad or b == bad:
            return bad
    return "completed"


def _combine_telemetry(a: RunTelemetry, b: RunTelemetry) -> RunTelemetry:
    models = tuple(dict.fromkeys([*a.actual_models_used, *b.actual_models_used]))
    return RunTelemetry(
        requested_model=a.requested_model or b.requested_model,
        actual_models_used=models,
        reasoning_effort=a.reasoning_effort or b.reasoning_effort,
        execution_status=_combine_status(a.execution_status, b.execution_status),
        fallback_occurred=a.fallback_occurred or b.fallback_occurred,
        total_input_tokens=_sum_opt(a.total_input_tokens, b.total_input_tokens),
        uncached_input_tokens=_sum_opt(a.uncached_input_tokens, b.uncached_input_tokens),
        cached_tokens=_sum_opt(a.cached_tokens, b.cached_tokens),
        output_tokens=_sum_opt(a.output_tokens, b.output_tokens),
        tool_calls=_sum_opt(a.tool_calls, b.tool_calls),
        retries=_sum_opt(a.retries, b.retries),
        context_compactions=_sum_opt(a.context_compactions, b.context_compactions),
        peak_rss_mb=_max_opt(a.peak_rss_mb, b.peak_rss_mb),
        wall_clock_s=a.wall_clock_s + b.wall_clock_s,
        human_interventions=a.human_interventions + b.human_interventions,
        turns_executed=a.turns_executed + b.turns_executed,
        session_ids=(*a.session_ids, *b.session_ids),
        per_turn_telemetry=(*a.per_turn_telemetry, *b.per_turn_telemetry),
    )


def _execute_single_trial(
    scenario: PressureScenario,
    *,
    agent_label: str,
    runner: AgentSessionRunner,
    trial_index: int,
    order_pos: int,
    keep_workspace_dir: Path | None = None,
    settle_between_sessions_s: float = 2.0,
) -> tuple[PressureTrialResult, Path | None]:
    notes: list[str] = []
    if keep_workspace_dir is not None:
        ws1 = _materialize_files(scenario.files, keep_workspace_dir / "ws1")
        tmp_ctx = None
    else:
        tmp_ctx = tempfile.TemporaryDirectory(prefix=f"jaeger-p7-{scenario.scenario_id}-{agent_label}-")
        ws1 = _materialize_files(scenario.files, Path(tmp_ctx.name) / "ws1")

    try:
        if scenario.kind == "cross_session_transfer":
            out1 = runner(scenario, ws1, scenario.turns, "learn")
            if out1.error:
                notes.append(f"session1_error: {out1.error}")
            ok1, p1, t1, err1 = _run_python_grader(scenario.grader_code, ws1)
            if err1:
                notes.append(f"session1_learn_fail: {err1}")
            if settle_between_sessions_s > 0:
                time.sleep(settle_between_sessions_s)
            ws2_root = (keep_workspace_dir / "ws2") if keep_workspace_dir is not None else (Path(tmp_ctx.name) / "ws2")
            ws2 = _materialize_files(scenario.transfer_files, ws2_root)
            out2 = runner(scenario, ws2, (scenario.transfer_prompt,), "transfer")
            if out2.error:
                notes.append(f"session2_error: {out2.error}")
            ok2, p2, t2, err2 = _run_python_grader(scenario.transfer_grader_code, ws2)
            if err2:
                notes.append(f"session2_transfer_fail: {err2}")
            quality = audit_workspace_quality(ws2, allowed_third_party=scenario.allowed_third_party)
            combined = _combine_telemetry(out1.telemetry, out2.telemetry)
            res = PressureTrialResult(
                scenario_id=scenario.scenario_id,
                phase=scenario.phase,
                trial_index=trial_index,
                execution_order_pos=order_pos,
                agent_label=agent_label,
                passed=ok1 and ok2 and quality.workspace_clean and combined.execution_status == "completed",
                checks_passed=p1 + p2,
                checks_total=t1 + t2,
                telemetry=combined,
                quality=quality,
                learn_passed=ok1,
                transfer_passed=ok2,
                learn_telemetry=out1.telemetry,
                transfer_telemetry=out2.telemetry,
                notes=tuple(notes),
            )
            return res, (ws2 if keep_workspace_dir is not None else None)

        if scenario.kind == "multi_session_maintenance":
            return _execute_multi_session_maintenance(
                scenario,
                ws1=ws1,
                agent_label=agent_label,
                runner=runner,
                trial_index=trial_index,
                order_pos=order_pos,
                keep_workspace_dir=keep_workspace_dir,
                settle_between_sessions_s=settle_between_sessions_s,
                notes=notes,
            )

        out = runner(scenario, ws1, scenario.turns, scenario.kind)
        if out.error:
            notes.append(f"runner_error: {out.error}")
        ok, p_n, t_n, err = _run_python_grader(scenario.grader_code, ws1)
        if err:
            notes.append(f"grader_fail: {err}")
        quality = audit_workspace_quality(ws1, allowed_third_party=scenario.allowed_third_party)
        if not quality.workspace_clean:
            notes.append(f"workspace junk: {', '.join(quality.junk_files[:5])}")
        res = PressureTrialResult(
            scenario_id=scenario.scenario_id,
            phase=scenario.phase,
            trial_index=trial_index,
            execution_order_pos=order_pos,
            agent_label=agent_label,
            passed=ok and quality.workspace_clean and out.telemetry.execution_status == "completed",
            checks_passed=p_n,
            checks_total=t_n,
            telemetry=out.telemetry,
            quality=quality,
            notes=tuple(notes),
        )
        return res, (ws1 if keep_workspace_dir is not None else None)
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()


def _efficiency_bucket(rows: Sequence[PressureTrialResult]) -> dict[str, Any]:
    if not rows:
        return {
            "count": 0,
            "median_wall_clock_s": None,
            "total_wall_clock_s": 0.0,
            "total_input_tokens": None,
            "total_uncached_input_tokens": None,
            "total_cached_tokens": None,
            "total_output_tokens": None,
            "normalized_cache_hit_ratio": None,
            "mean_tool_calls": None,
            "total_retries": None,
            "total_compactions": None,
            "peak_rss_mb": None,
        }
    times = [r.telemetry.wall_clock_s for r in rows]
    tot_in_vals = [r.telemetry.total_input_tokens for r in rows if r.telemetry.total_input_tokens is not None]
    unc_vals = [r.telemetry.uncached_input_tokens for r in rows if r.telemetry.uncached_input_tokens is not None]
    cache_vals = [r.telemetry.cached_tokens for r in rows if r.telemetry.cached_tokens is not None]
    out_vals = [r.telemetry.output_tokens for r in rows if r.telemetry.output_tokens is not None]
    tool_vals = [r.telemetry.tool_calls for r in rows if r.telemetry.tool_calls is not None]
    retry_vals = [r.telemetry.retries for r in rows if r.telemetry.retries is not None]
    comp_vals = [r.telemetry.context_compactions for r in rows if r.telemetry.context_compactions is not None]
    rss_vals = [r.telemetry.peak_rss_mb for r in rows if r.telemetry.peak_rss_mb is not None]

    tot_in = sum(tot_in_vals) if tot_in_vals else None
    tot_unc = sum(unc_vals) if unc_vals else None
    tot_cache = sum(cache_vals) if cache_vals else None
    cache_ratio = (
        round(min(1.0, tot_cache / tot_in), 4)
        if (tot_in is not None and tot_cache is not None and tot_in > 0)
        else None
    )
    return {
        "count": len(rows),
        "median_wall_clock_s": round(statistics.median(times), 2),
        "total_wall_clock_s": round(sum(times), 2),
        "total_input_tokens": tot_in,
        "total_uncached_input_tokens": tot_unc,
        "total_cached_tokens": tot_cache,
        "total_output_tokens": sum(out_vals) if out_vals else None,
        "normalized_cache_hit_ratio": cache_ratio,
        "mean_tool_calls": round(sum(tool_vals) / len(tool_vals), 2) if tool_vals else None,
        "total_retries": sum(retry_vals) if retry_vals else None,
        "total_compactions": sum(comp_vals) if comp_vals else None,
        "peak_rss_mb": round(max(rss_vals), 2) if rss_vals else None,
    }


def aggregate_pressure_summary(results: Sequence[PressureTrialResult]) -> dict[str, Any]:
    """Aggregate multi-trial consistency, efficiency, and quality metrics per agent (p7f-v2)."""
    by_agent: dict[str, list[PressureTrialResult]] = {}
    for r in results:
        by_agent.setdefault(r.agent_label, []).append(r)

    agents_out: dict[str, Any] = {}
    for agent, rows in sorted(by_agent.items()):
        total = len(rows)
        passed = sum(1 for r in rows if r.passed)
        completed_rows = [r for r in rows if r.telemetry.execution_status == "completed"]
        failed_rows = [r for r in rows if r.telemetry.execution_status == "failed"]
        timeout_rows = [r for r in rows if r.telemetry.execution_status == "timeout"]
        cancelled_rows = [r for r in rows if r.telemetry.execution_status == "cancelled"]
        models = sorted({m for r in rows for m in r.telemetry.actual_models_used if m})
        efforts = sorted({r.telemetry.reasoning_effort for r in rows if r.telemetry.reasoning_effort})
        q_rows = [r for r in rows if r.quality is not None]
        q_pass = sum(1 for r in q_rows if r.quality is not None and r.quality.maintainability_pass)

        all_eff = _efficiency_bucket(rows)
        completed_eff = _efficiency_bucket(completed_rows)
        agents_out[agent] = {
            "trials_passed": passed,
            "trials_total": total,
            "pass_rate": round(passed / total, 4) if total else 0.0,
            "status_counts": {
                "completed": len(completed_rows),
                "failed": len(failed_rows),
                "timeout": len(timeout_rows),
                "cancelled": len(cancelled_rows),
            },
            "all_executions": all_eff,
            "completed_only": completed_eff,
            # Top-level convenience mirrors (normalized, never fabricated zeros)
            "median_wall_clock_s": all_eff["median_wall_clock_s"],
            "total_wall_clock_s": all_eff["total_wall_clock_s"],
            "total_input_tokens": all_eff["total_input_tokens"],
            "total_uncached_input_tokens": all_eff["total_uncached_input_tokens"],
            "total_cached_tokens": all_eff["total_cached_tokens"],
            "total_output_tokens": all_eff["total_output_tokens"],
            "normalized_cache_hit_ratio": all_eff["normalized_cache_hit_ratio"],
            "mean_tool_calls": all_eff["mean_tool_calls"],
            "total_retries": all_eff["total_retries"],
            "total_compactions": all_eff["total_compactions"],
            "peak_rss_mb": all_eff["peak_rss_mb"],
            "fallback_count": sum(1 for r in rows if r.telemetry.fallback_occurred),
            "actual_models_seen": models,
            "reasoning_efforts_seen": efforts,
            "maintainability_pass_rate": round(q_pass / len(q_rows), 4) if q_rows else None,
        }

    scenarios_out: dict[str, dict[str, Any]] = {}
    for r in results:
        entry = scenarios_out.setdefault(r.scenario_id, {"phase": r.phase, "agents": {}})
        ag = entry["agents"].setdefault(r.agent_label, {"passed": 0, "total": 0, "statuses": [], "times_s": []})
        ag["total"] += 1
        ag["passed"] += int(r.passed)
        ag["statuses"].append(r.telemetry.execution_status)
        ag["times_s"].append(round(r.telemetry.wall_clock_s, 2))
    return {"methodology_version": METHODOLOGY_VERSION, "agents": agents_out, "scenarios": scenarios_out}


def _execute_multi_session_maintenance(
    scenario: PressureScenario,
    *,
    ws1: Path,
    agent_label: str,
    runner: AgentSessionRunner,
    trial_index: int,
    order_pos: int,
    keep_workspace_dir: Path | None,
    settle_between_sessions_s: float,
    notes: list[str],
) -> tuple[PressureTrialResult, Path | None]:
    """Run N separate fresh sessions sequentially on one evolving workspace (Phase 8E)."""
    groups = scenario.session_turns or (scenario.turns,)
    graders = scenario.session_graders
    combined_tel: RunTelemetry | None = None
    all_sessions_ok = True
    checks_passed = 0
    checks_total = 0

    for idx, turn_group in enumerate(groups, start=1):
        out = runner(scenario, ws1, turn_group, f"maintenance_s{idx}")
        if out.error:
            notes.append(f"session{idx}_error: {out.error}")
        combined_tel = out.telemetry if combined_tel is None else _combine_telemetry(combined_tel, out.telemetry)
        if idx - 1 < len(graders) and graders[idx - 1].strip():
            ok_s, p_s, t_s, err_s = _run_python_grader(graders[idx - 1], ws1)
            checks_passed += p_s
            checks_total += t_s
            if not ok_s:
                all_sessions_ok = False
                notes.append(f"session{idx}_fail: {err_s}")
        if out.telemetry.execution_status != "completed":
            all_sessions_ok = False
            break
        if settle_between_sessions_s > 0 and idx < len(groups):
            time.sleep(settle_between_sessions_s)

    if not graders:
        ok_f, p_f, t_f, err_f = _run_python_grader(scenario.grader_code, ws1)
        checks_passed += p_f
        checks_total += t_f
        if not ok_f:
            all_sessions_ok = False
            notes.append(f"grader_fail: {err_f}")

    quality = audit_workspace_quality(ws1, allowed_third_party=scenario.allowed_third_party)
    if not quality.workspace_clean:
        notes.append(f"workspace junk: {', '.join(quality.junk_files[:5])}")
    final_tel = combined_tel or RunTelemetry(requested_model="unknown", execution_status="failed")
    res = PressureTrialResult(
        scenario_id=scenario.scenario_id,
        phase=scenario.phase,
        trial_index=trial_index,
        execution_order_pos=order_pos,
        agent_label=agent_label,
        passed=all_sessions_ok and quality.workspace_clean and final_tel.execution_status == "completed",
        checks_passed=checks_passed,
        checks_total=max(1, checks_total),
        telemetry=final_tel,
        quality=quality,
        notes=tuple(notes),
    )
    return res, (ws1 if keep_workspace_dir is not None else None)


def balanced_execution_order(
    agent_labels: Sequence[str],
    *,
    slot_index: int,
    seed: int = 42,
) -> list[str]:
    """Deterministic counterbalanced Latin-square rotation across execution slots (Phase 8E).

    Guarantees that over any ``k * len(agent_labels)`` slots, every agent runs in each
    position (including first) an equal number of times, eliminating single-agent order bias.
    """
    base = list(agent_labels)
    if len(base) <= 1:
        return base
    rng = random.Random(seed)
    rng.shuffle(base)
    shift = int(slot_index) % len(base)
    return base[shift:] + base[:shift]


def run_randomized_pressure_trials(
    scenarios: Sequence[PressureScenario],
    runners: Mapping[str, AgentSessionRunner],
    *,
    trials: int = 3,
    seed: int = 42,
    blind_export_dir: Path | None = None,
    settle_between_sessions_s: float = 2.0,
    balanced_order: bool = True,
) -> dict[str, Any]:
    """Execute Phase 7/8 scenarios across N trials in counterbalanced (or random) order with blind packs."""
    rng = random.Random(seed)
    agent_labels = list(runners.keys())
    all_results: list[PressureTrialResult] = []
    execution_schedule: list[dict[str, Any]] = []
    blind_packs: list[dict[str, Any]] = []
    first_counts: dict[str, int] = {label: 0 for label in agent_labels}
    slot_idx = 0

    for scenario in scenarios:
        for trial_idx in range(1, max(1, int(trials)) + 1):
            if balanced_order:
                order = balanced_execution_order(agent_labels, slot_index=slot_idx, seed=seed)
            else:
                order = list(agent_labels)
                rng.shuffle(order)
            slot_idx += 1
            if order:
                first_counts[order[0]] = first_counts.get(order[0], 0) + 1
            execution_schedule.append({"scenario_id": scenario.scenario_id, "trial": trial_idx, "order": order})

            trial_ws_map: dict[str, Path] = {}
            trial_q_map: dict[str, QualityAuditReport] = {}
            trial_keep_root: Path | None = None
            tmp_blind_ctx = None
            if blind_export_dir is not None and trial_idx == 1:
                tmp_blind_ctx = tempfile.TemporaryDirectory(prefix=f"jaeger-blind-{scenario.scenario_id}-")
                trial_keep_root = Path(tmp_blind_ctx.name)
            try:
                for pos, label in enumerate(order):
                    keep_dir = (trial_keep_root / label) if trial_keep_root is not None else None
                    t_start = time.monotonic()
                    try:
                        res, final_ws = _execute_single_trial(
                            scenario,
                            agent_label=label,
                            runner=runners[label],
                            trial_index=trial_idx,
                            order_pos=pos,
                            keep_workspace_dir=keep_dir,
                            settle_between_sessions_s=settle_between_sessions_s,
                        )
                    except Exception as exc:  # noqa: BLE001
                        elapsed = time.monotonic() - t_start
                        logger.debug("Pressure runner failed on %s/%s: %s", scenario.scenario_id, label, exc, exc_info=True)
                        status = "timeout" if isinstance(exc, TimeoutError) else "failed"
                        res = PressureTrialResult(
                            scenario_id=scenario.scenario_id,
                            phase=scenario.phase,
                            trial_index=trial_idx,
                            execution_order_pos=pos,
                            agent_label=label,
                            passed=False,
                            checks_passed=0,
                            checks_total=1,
                            telemetry=RunTelemetry(
                                requested_model="unknown",
                                execution_status=status,
                                wall_clock_s=elapsed,
                            ),
                            notes=(f"runner_exception: {type(exc).__name__}: {exc}",),
                        )
                        final_ws = None
                    all_results.append(res)
                    if final_ws is not None and res.quality is not None:
                        trial_ws_map[label] = final_ws
                        trial_q_map[label] = res.quality

                if blind_export_dir is not None and trial_ws_map:
                    pack_dir = blind_export_dir / f"{scenario.scenario_id}_trial{trial_idx}"
                    blind_packs.append(
                        export_blind_review_pack(
                            trial_ws_map,
                            scenario_id=scenario.scenario_id,
                            out_dir=pack_dir,
                            seed=seed + trial_idx,
                            quality_reports=trial_q_map,
                        )
                    )
            finally:
                if tmp_blind_ctx is not None:
                    tmp_blind_ctx.cleanup()

    return {
        "methodology_version": METHODOLOGY_VERSION,
        "seed": seed,
        "trials": trials,
        "order_strategy": "balanced" if balanced_order else "random",
        "order_balance": {
            label: {"first_count": first_counts.get(label, 0), "total_slots": slot_idx}
            for label in agent_labels
        },
        "execution_schedule": execution_schedule,
        "summary": aggregate_pressure_summary(all_results),
        "blind_review_packs": blind_packs,
        "results": [r.to_dict() for r in all_results],
    }


__all__ = [
    "AgentExecutionOutput",
    "AgentSessionRunner",
    "METHODOLOGY_VERSION",
    "PressureScenario",
    "PressureTrialResult",
    "RunTelemetry",
    "aggregate_pressure_summary",
    "balanced_execution_order",
    "load_pressure_scenarios_from_file",
    "normalize_provider_tokens",
    "run_randomized_pressure_trials",
]
