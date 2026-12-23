"""Phase 7 Pressure Benchmark Harness (`jaeger-evals`, 7A–7E).

Evaluates AI engineering agents under sustained pressure — designed to expose
weaknesses honestly rather than manufacture perfect scores:
  - 7A: Long-horizon multi-turn stateful project execution (15–25 turns, schema
        migrations, changing/conflicting constraints, context compaction pressure)
  - 7B: True cross-session learning & memory transfer (Session 1 learns an
        unfamiliar proprietary spec -> Session 2 solves a new task without the spec)
  - 7C: Unattended single-brief project ownership (broken dependency discovery,
        crash recovery, full delivery with zero human interventions)
  - 7D: Blind independent engineering quality auditing (`quality_audit.py`)
  - 7E: Randomized execution order, multi-trial consistency, and full resource
        & inference telemetry (actual model/fallbacks, tokens, cache hits, tool
        calls, retries, compactions, peak RSS, wall-clock time).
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


@dataclass(frozen=True)
class RunTelemetry:
    """Complete execution and resource telemetry for one agent scenario trial."""

    requested_model: str
    actual_models_used: tuple[str, ...] = ()
    fallback_occurred: bool = False
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    tool_calls: int = 0
    retries: int = 0
    context_compactions: int = 0
    peak_rss_mb: float = 0.0
    wall_clock_s: float = 0.0
    human_interventions: int = 0
    turns_executed: int = 1
    session_ids: tuple[str, ...] = ()

    @property
    def cache_hit_ratio(self) -> float:
        denom = self.input_tokens + self.cached_tokens
        return (self.cached_tokens / denom) if denom > 0 else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "requested_model": self.requested_model,
            "actual_models_used": list(self.actual_models_used),
            "fallback_occurred": self.fallback_occurred,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cached_tokens": self.cached_tokens,
            "cache_hit_ratio": round(self.cache_hit_ratio, 4),
            "tool_calls": self.tool_calls,
            "retries": self.retries,
            "context_compactions": self.context_compactions,
            "peak_rss_mb": round(self.peak_rss_mb, 2),
            "wall_clock_s": round(self.wall_clock_s, 2),
            "human_interventions": self.human_interventions,
            "turns_executed": self.turns_executed,
            "session_ids": list(self.session_ids),
        }


@dataclass(frozen=True)
class PressureScenario:
    """One unseen Phase 7 pressure assignment (7A, 7B, or 7C)."""

    scenario_id: str
    phase: str  # "7A_long_horizon" | "7B_cross_session_transfer" | "7C_unattended_ownership"
    title: str
    kind: str  # "long_horizon" | "cross_session_transfer" | "unattended_ownership"
    files: Mapping[str, str]
    turns: tuple[str, ...]  # 1 turn for 7C, 10-25 turns for 7A, 1 learn turn for 7B
    grader_code: str
    # Optional 7B Session 2 fields
    transfer_files: Mapping[str, str] = field(default_factory=dict)
    transfer_prompt: str = ""
    transfer_grader_code: str = ""
    allowed_third_party: tuple[str, ...] = ()
    quality_ui_probe_code: str = ""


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
    # 7B cross-session transfer details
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
            )
        )
    return tuple(out)


def _materialize_files(files: Mapping[str, str], dest: Path) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return dest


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


def _combine_telemetry(a: RunTelemetry, b: RunTelemetry) -> RunTelemetry:
    models = tuple(dict.fromkeys([*a.actual_models_used, *b.actual_models_used]))
    return RunTelemetry(
        requested_model=a.requested_model or b.requested_model,
        actual_models_used=models,
        fallback_occurred=a.fallback_occurred or b.fallback_occurred,
        input_tokens=a.input_tokens + b.input_tokens,
        output_tokens=a.output_tokens + b.output_tokens,
        cached_tokens=a.cached_tokens + b.cached_tokens,
        tool_calls=a.tool_calls + b.tool_calls,
        retries=a.retries + b.retries,
        context_compactions=a.context_compactions + b.context_compactions,
        peak_rss_mb=max(a.peak_rss_mb, b.peak_rss_mb),
        wall_clock_s=a.wall_clock_s + b.wall_clock_s,
        human_interventions=a.human_interventions + b.human_interventions,
        turns_executed=a.turns_executed + b.turns_executed,
        session_ids=(*a.session_ids, *b.session_ids),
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
            ok1, p1, t1, err1 = _run_python_grader(scenario.grader_code, ws1)
            if err1:
                notes.append(f"session1_learn_fail: {err1}")
            if settle_between_sessions_s > 0:
                time.sleep(settle_between_sessions_s)
            ws2_root = (keep_workspace_dir / "ws2") if keep_workspace_dir is not None else (Path(tmp_ctx.name) / "ws2")
            ws2 = _materialize_files(scenario.transfer_files, ws2_root)
            out2 = runner(scenario, ws2, (scenario.transfer_prompt,), "transfer")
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
                passed=ok1 and ok2 and quality.workspace_clean,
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

        out = runner(scenario, ws1, scenario.turns, scenario.kind)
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
            passed=ok and quality.workspace_clean,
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


def aggregate_pressure_summary(results: Sequence[PressureTrialResult]) -> dict[str, Any]:
    """Aggregate multi-trial consistency, efficiency, and quality metrics per agent."""
    by_agent: dict[str, list[PressureTrialResult]] = {}
    for r in results:
        by_agent.setdefault(r.agent_label, []).append(r)

    agents_out: dict[str, Any] = {}
    for agent, rows in sorted(by_agent.items()):
        total = len(rows)
        passed = sum(1 for r in rows if r.passed)
        times = [r.telemetry.wall_clock_s for r in rows]
        models = sorted({m for r in rows for m in r.telemetry.actual_models_used if m})
        in_tok = sum(r.telemetry.input_tokens for r in rows)
        out_tok = sum(r.telemetry.output_tokens for r in rows)
        cached_tok = sum(r.telemetry.cached_tokens for r in rows)
        q_pass = sum(1 for r in rows if r.quality and r.quality.maintainability_pass)
        agents_out[agent] = {
            "trials_passed": passed,
            "trials_total": total,
            "pass_rate": round(passed / total, 4) if total else 0.0,
            "median_wall_clock_s": round(statistics.median(times), 2) if times else 0.0,
            "total_wall_clock_s": round(sum(times), 2),
            "total_input_tokens": in_tok,
            "total_output_tokens": out_tok,
            "total_cached_tokens": cached_tok,
            "cache_hit_ratio": round(cached_tok / (in_tok + cached_tok), 4) if (in_tok + cached_tok) else 0.0,
            "mean_tool_calls": round(sum(r.telemetry.tool_calls for r in rows) / total, 2) if total else 0.0,
            "total_retries": sum(r.telemetry.retries for r in rows),
            "total_compactions": sum(r.telemetry.context_compactions for r in rows),
            "peak_rss_mb": round(max((r.telemetry.peak_rss_mb for r in rows), default=0.0), 2),
            "fallback_count": sum(1 for r in rows if r.telemetry.fallback_occurred),
            "actual_models_seen": models,
            "maintainability_pass_rate": round(q_pass / total, 4) if total else 0.0,
        }

    # Per-scenario consistency matrix
    scenarios_out: dict[str, dict[str, Any]] = {}
    for r in results:
        entry = scenarios_out.setdefault(r.scenario_id, {"phase": r.phase, "agents": {}})
        ag = entry["agents"].setdefault(r.agent_label, {"passed": 0, "total": 0, "times_s": []})
        ag["total"] += 1
        ag["passed"] += int(r.passed)
        ag["times_s"].append(round(r.telemetry.wall_clock_s, 2))
    return {"agents": agents_out, "scenarios": scenarios_out}


def run_randomized_pressure_trials(
    scenarios: Sequence[PressureScenario],
    runners: Mapping[str, AgentSessionRunner],
    *,
    trials: int = 3,
    seed: int = 42,
    blind_export_dir: Path | None = None,
    settle_between_sessions_s: float = 2.0,
) -> dict[str, Any]:
    """Execute Phase 7 scenarios across N trials in randomized agent order with blind quality packs."""
    rng = random.Random(seed)
    agent_labels = list(runners.keys())
    all_results: list[PressureTrialResult] = []
    execution_schedule: list[dict[str, Any]] = []
    blind_packs: list[dict[str, Any]] = []

    for scenario in scenarios:
        for trial_idx in range(1, max(1, int(trials)) + 1):
            order = list(agent_labels)
            rng.shuffle(order)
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
                        logger.debug("Pressure runner failed on %s/%s: %s", scenario.scenario_id, label, exc, exc_info=True)
                        res = PressureTrialResult(
                            scenario_id=scenario.scenario_id,
                            phase=scenario.phase,
                            trial_index=trial_idx,
                            execution_order_pos=pos,
                            agent_label=label,
                            passed=False,
                            checks_passed=0,
                            checks_total=1,
                            telemetry=RunTelemetry(requested_model="unknown"),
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
        "seed": seed,
        "trials": trials,
        "execution_schedule": execution_schedule,
        "summary": aggregate_pressure_summary(all_results),
        "blind_review_packs": blind_packs,
        "results": [r.to_dict() for r in all_results],
    }


__all__ = [
    "AgentExecutionOutput",
    "AgentSessionRunner",
    "PressureScenario",
    "PressureTrialResult",
    "RunTelemetry",
    "aggregate_pressure_summary",
    "load_pressure_scenarios_from_file",
    "run_randomized_pressure_trials",
]
