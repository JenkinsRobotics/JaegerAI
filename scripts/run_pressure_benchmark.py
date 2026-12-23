#!/usr/bin/env python3
"""Phase 7 Pressure Benchmark Runner (7A Long-Horizon, 7B Cross-Session Transfer, 7C Unattended, 7D Blind Audit, 7E Multi-Trial, 7F Telemetry).

Methodology `p7f-v2`:
  - Normalized input/cached/uncached token accounting across inclusive (OpenAI/Codex/Jaeger)
    and exclusive (Hermes state.db) providers.
  - Exact wall-clock time, peak RSS, and partial telemetry preserved on timeout/failure/cancel.
  - Explicit `None` (`—`) for unavailable measurements instead of fabricated zeros.
  - Separate completed vs failed/timeout/cancelled execution statistics.
  - Never mutates earlier benchmark scorecards.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from jaeger_evals import (
    METHODOLOGY_VERSION,
    AgentExecutionOutput,
    PressureScenario,
    RunTelemetry,
    load_pressure_scenarios_from_file,
    normalize_provider_tokens,
    run_randomized_pressure_trials,
)

logger = logging.getLogger(__name__)

DEFAULT_JAEGER_GATEWAY = "http://127.0.0.1:33418"
DEFAULT_SUITE_FILE = Path("~/.jaeger/benchmarks/pressure-v1/scenarios.json").expanduser()
DEFAULT_OUT_ROOT = Path("~/.jaeger/benchmarks").expanduser()
_TERMINAL_STATES = frozenset({"completed", "complete", "done", "failed", "error", "cancelled", "loop_halted", "incomplete"})
_HERMES_SID_RE = re.compile(r"session_id:\s*([A-Za-z0-9._-]+)")


def _http_json(
    url: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    timeout_s: float = 20.0,
) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Sec-Fetch-Site": "same-origin"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _git_head_short() -> str:
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return res.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _pid_rss_mb(pid: int) -> float | None:
    if pid <= 0:
        return None
    try:
        res = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True, timeout=5, check=False)
        raw = res.stdout.strip()
        return round(int(raw) / 1024.0, 2) if raw.isdigit() else None
    except (OSError, subprocess.SubprocessError):
        return None


def _hermes_session_ids_snapshot() -> set[str]:
    db_path = Path("~/.hermes/state.db").expanduser()
    if not db_path.is_file():
        return set()
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            return {str(r[0]) for r in conn.execute("SELECT id FROM sessions").fetchall() if r and r[0]}
        finally:
            conn.close()
    except sqlite3.Error:
        logger.debug("Unable to snapshot Hermes session IDs", exc_info=True)
        return set()


def _read_hermes_session_telemetry(session_id: str) -> dict[str, Any]:
    db_path = Path("~/.hermes/state.db").expanduser()
    if not session_id or not db_path.is_file():
        return {}
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            row = conn.execute(
                "SELECT model, input_tokens, output_tokens, cache_read_tokens, tool_call_count "
                "FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            compactions = 0
            retries = 0
            try:
                msg_rows = conn.execute(
                    "SELECT role, content FROM messages WHERE session_id = ?",
                    (session_id,),
                ).fetchall()
                for role, content in msg_rows:
                    txt = str(content or "")
                    if role == "tool" and (txt.startswith("ERROR:") or '"error"' in txt[:200]):
                        retries += 1
                    if "[context compressed" in txt.lower() or "compacted summary" in txt.lower():
                        compactions += 1
            except sqlite3.Error:
                logger.debug("Unable to inspect Hermes messages table for %s", session_id, exc_info=True)
            if not row:
                return {}
            return {
                "model": str(row[0] or ""),
                "input_tokens": int(row[1]) if row[1] is not None else None,
                "output_tokens": int(row[2]) if row[2] is not None else None,
                "cached_tokens": int(row[3]) if row[3] is not None else None,
                "tool_calls": int(row[4]) if row[4] is not None else None,
                "retries": retries,
                "context_compactions": compactions,
            }
        finally:
            conn.close()
    except sqlite3.Error:
        logger.debug("Unable to read Hermes state.db for %s", session_id, exc_info=True)
        return {}


def compute_hermes_turn_delta(
    before: dict[str, Any],
    after: dict[str, Any],
) -> dict[str, Any]:
    """Compute honest per-turn Hermes token/tool/compaction deltas from state.db snapshots.

    Uses exclusive-style normalization and preserves explicit `None` when counters are unavailable
    instead of fabricating zeros.
    """
    def _delta(key: str) -> int | None:
        a = after.get(key)
        if a is None:
            return None
        b = before.get(key)
        b_val = int(b) if b is not None else 0
        return max(0, int(a) - b_val)

    raw_in = _delta("input_tokens")
    raw_cache = _delta("cached_tokens")
    tot_in, unc_in, norm_cache = normalize_provider_tokens(
        provider_style="exclusive",
        reported_input=raw_in,
        reported_cached=raw_cache,
    )
    return {
        "model_id": str(after.get("model") or before.get("model") or "") or None,
        "total_input_tokens": tot_in,
        "uncached_input_tokens": unc_in,
        "cached_tokens": norm_cache,
        "output_tokens": _delta("output_tokens"),
        "tool_calls": _delta("tool_calls"),
        "retries": _delta("retries"),
        "context_compactions": _delta("context_compactions"),
    }


def make_jaeger_pressure_runner(
    *,
    gateway: str = DEFAULT_JAEGER_GATEWAY,
    model: str = "",
    reasoning_effort: str = "medium",
    per_turn_timeout_s: float = 240.0,
    cleanup_session: bool = True,
):
    """Stateful multi-turn or single-brief live Jaeger Gateway runner with `p7f-v2` telemetry."""
    base = gateway.rstrip("/")

    def _run(scenario: PressureScenario, workspace: Path, turns: Sequence[str], phase_tag: str) -> AgentExecutionOutput:
        health = _http_json(f"{base}/health")
        gw_pid = int(health.get("pid") or 0)
        requested = model or str(health.get("active_model") or health.get("model") or "jaeger-default")

        created = _http_json(
            f"{base}/v1/sessions",
            method="POST",
            payload={
                "title": f"[P7 {phase_tag}] {scenario.scenario_id}",
                "workspace": str(workspace),
                "metadata": {"benchmark": "phase7", "scenario_id": scenario.scenario_id, "phase_tag": phase_tag},
            },
        )
        sid = str((created.get("session") or {}).get("session_id") or "")
        if not sid:
            raise RuntimeError(f"Gateway did not return session_id: {created}")

        replies: list[str] = []
        actual_models: list[str] = []
        per_turn: list[dict[str, Any]] = []
        fallback_seen = False
        has_token_data = False
        has_tool_data = False
        in_tok = out_tok = cached_tok = tool_calls = retries = compactions = 0
        peak_rss: float | None = _pid_rss_mb(gw_pid)
        exec_status = "completed"
        error_msg = ""
        turns_done = 0
        t0 = time.monotonic()

        try:
            if reasoning_effort:
                try:
                    _http_json(f"{base}/v1/models/routing", method="PUT", payload={"reasoning_effort": reasoning_effort})
                except (urllib.error.URLError, OSError, ValueError):
                    logger.debug("Could not sync reasoning_effort=%s via /v1/models/routing", reasoning_effort, exc_info=True)
            for turn_idx, turn_prompt in enumerate(turns, start=1):
                turn_t0 = time.monotonic()
                body: dict[str, Any] = {"prompt": turn_prompt}
                if model:
                    body["client_controls"] = {"model": model}
                submitted = _http_json(f"{base}/v1/sessions/{sid}/runs", method="POST", payload=body)
                rid = str(submitted.get("request_id") or "")
                if not rid:
                    exec_status = "failed"
                    error_msg = f"Gateway did not return request_id on turn {turn_idx}: {submitted}"
                    break

                deadline = time.monotonic() + max(45.0, float(per_turn_timeout_s))
                final_row: dict[str, Any] = {}
                while time.monotonic() < deadline:
                    row = _http_json(f"{base}/v1/sessions/{sid}/runs/{rid}")
                    cur_rss = _pid_rss_mb(gw_pid)
                    if cur_rss is not None:
                        peak_rss = cur_rss if peak_rss is None else max(peak_rss, cur_rss)
                    status = str(row.get("status") or "").strip().lower()
                    if status in _TERMINAL_STATES:
                        final_row = row
                        break
                    time.sleep(1.5)

                turn_elapsed = round(time.monotonic() - turn_t0, 2)
                if not final_row:
                    exec_status = "timeout"
                    error_msg = f"Jaeger run {rid} (turn {turn_idx}) timed out after {per_turn_timeout_s:.0f}s"
                    try:
                        _http_json(f"{base}/v1/sessions/{sid}/runs/{rid}/cancel", method="POST", payload={})
                    except (urllib.error.URLError, OSError, ValueError):
                        logger.debug("Cancel call failed for timed-out run %s", rid, exc_info=True)
                    per_turn.append({"turn": turn_idx, "status": "timeout", "wall_clock_s": turn_elapsed})
                    break

                turns_done += 1
                row_status = str(final_row.get("status") or "").strip().lower()
                result = final_row.get("result") or {}
                replies.append(str(result.get("content") or final_row.get("error") or ""))
                usage = result.get("usage") or {}
                raw_in = usage.get("prompt_tokens")
                raw_out = usage.get("completion_tokens")
                raw_cache = usage.get("cache_read_tokens")
                t_tot = t_unc = t_cache = None
                if raw_in is not None or raw_cache is not None:
                    has_token_data = True
                    t_tot, t_unc, t_cache = normalize_provider_tokens(
                        provider_style="inclusive",
                        reported_input=int(raw_in) if raw_in is not None else None,
                        reported_cached=int(raw_cache) if raw_cache is not None else 0,
                    )
                    in_tok += t_tot or 0
                    cached_tok += t_cache or 0
                    out_tok += int(raw_out or 0)
                t_comp = int(result.get("context_compactions") or usage.get("context_compactions") or 0)
                compactions += t_comp
                tcalls = result.get("tool_calls") or []
                has_tool_data = True
                t_retries = sum(1 for tc in tcalls if isinstance(tc, dict) and tc.get("ok") is False)
                tool_calls += len(tcalls)
                retries += t_retries
                actual_m = str(result.get("model_id") or requested).strip()
                if actual_m:
                    if actual_m not in actual_models:
                        actual_models.append(actual_m)
                    if model and actual_m != model and not actual_m.endswith(":" + model):
                        fallback_seen = True
                per_turn.append(
                    {
                        "turn": turn_idx,
                        "status": row_status,
                        "model_id": actual_m,
                        "wall_clock_s": turn_elapsed,
                        "total_input_tokens": t_tot,
                        "uncached_input_tokens": t_unc,
                        "cached_tokens": t_cache,
                        "output_tokens": int(raw_out) if raw_out is not None else None,
                        "tool_calls": len(tcalls),
                        "retries": t_retries,
                        "context_compactions": t_comp,
                    }
                )
                if row_status in {"cancelled"}:
                    exec_status = "cancelled"
                    error_msg = str(final_row.get("error") or f"Cancelled on turn {turn_idx}")
                    break
                if row_status in {"failed", "error"}:
                    exec_status = "failed"
                    error_msg = str(final_row.get("error") or f"Failed on turn {turn_idx}")
                    break
        except (urllib.error.URLError, OSError, ValueError, RuntimeError) as exc:
            exec_status = "failed"
            error_msg = f"{type(exc).__name__}: {exc}"
        finally:
            if cleanup_session:
                try:
                    _http_json(f"{base}/v1/sessions/{sid}", method="DELETE")
                except (urllib.error.URLError, OSError, ValueError):
                    logger.debug("Cleanup DELETE failed for P7 session %s", sid, exc_info=True)

        tot_in, unc_in, norm_cached = normalize_provider_tokens(
            provider_style="inclusive",
            reported_input=in_tok if has_token_data else None,
            reported_cached=cached_tok if has_token_data else None,
        )
        return AgentExecutionOutput(
            replies=tuple(replies),
            error=error_msg,
            telemetry=RunTelemetry(
                requested_model=requested,
                actual_models_used=tuple(actual_models) or (requested,),
                reasoning_effort=reasoning_effort or None,
                execution_status=exec_status,
                fallback_occurred=fallback_seen,
                total_input_tokens=tot_in,
                uncached_input_tokens=unc_in,
                cached_tokens=norm_cached,
                output_tokens=out_tok if has_token_data else None,
                tool_calls=tool_calls if has_tool_data else None,
                retries=retries if has_tool_data else None,
                context_compactions=compactions if has_tool_data else None,
                peak_rss_mb=peak_rss,
                wall_clock_s=time.monotonic() - t0,
                human_interventions=max(0, len(turns) - 1),
                turns_executed=turns_done,
                session_ids=(sid,),
                per_turn_telemetry=tuple(per_turn),
            ),
        )

    return _run


def make_hermes_pressure_runner(
    *,
    hermes_bin: str = "",
    model: str = "",
    provider: str = "",
    reasoning_effort: str = "medium",
    per_turn_timeout_s: float = 240.0,
):
    """Stateful multi-turn (`--resume`) or fresh-session live Hermes CLI runner with `p7f-v2` telemetry."""
    resolved_bin = hermes_bin or shutil.which("hermes") or str(Path("~/.local/bin/hermes").expanduser())
    if not Path(resolved_bin).is_file():
        raise FileNotFoundError(f"Hermes CLI binary not found: {resolved_bin}")

    def _run(scenario: PressureScenario, workspace: Path, turns: Sequence[str], phase_tag: str) -> AgentExecutionOutput:
        replies: list[str] = []
        per_turn: list[dict[str, Any]] = []
        session_id = ""
        peak_rss: float | None = None
        exec_status = "completed"
        error_msg = ""
        turns_done = 0
        t0 = time.monotonic()
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        known_sids_before = _hermes_session_ids_snapshot()

        for turn_idx, turn_prompt in enumerate(turns, start=1):
            turn_t0 = time.monotonic()
            stats_before = _read_hermes_session_telemetry(session_id) if session_id else {}
            cmd = [
                resolved_bin,
                "chat",
                "-q",
                turn_prompt,
                "--oneshot",
                "-Q",
                "--in",
                str(workspace),
                "--yolo",
                "--max-turns",
                "30",
                "--run-budget",
                str(int(max(45, per_turn_timeout_s - 10))),
            ]
            if session_id:
                cmd.extend(["--resume", session_id])
            if provider:
                cmd.extend(["--provider", provider])
            if model:
                cmd.extend(["-m", model])
            if reasoning_effort:
                cmd.extend(["--reasoning", reasoning_effort])

            proc = subprocess.Popen(
                cmd,
                cwd=str(workspace),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL,
                text=True,
                env=env,
            )
            deadline = time.monotonic() + max(45.0, float(per_turn_timeout_s))
            timed_out = False
            while proc.poll() is None:
                cur_rss = _pid_rss_mb(proc.pid)
                if cur_rss is not None:
                    peak_rss = cur_rss if peak_rss is None else max(peak_rss, cur_rss)
                if time.monotonic() > deadline:
                    timed_out = True
                    proc.kill()
                    break
                time.sleep(0.5)
            stdout, stderr = proc.communicate()
            combined = (stdout or "") + ("\n" + stderr if stderr else "")
            m = _HERMES_SID_RE.search(combined)
            if m:
                session_id = m.group(1)
            elif not session_id:
                new_sids = sorted(_hermes_session_ids_snapshot() - known_sids_before)
                if len(new_sids) == 1:
                    session_id = new_sids[0]
            stats_after = _read_hermes_session_telemetry(session_id) if session_id else {}
            turn_delta = compute_hermes_turn_delta(stats_before, stats_after) if stats_after else {}
            turn_elapsed = round(time.monotonic() - turn_t0, 2)
            if timed_out:
                exec_status = "timeout"
                error_msg = f"Hermes turn {turn_idx} timed out after {per_turn_timeout_s:.0f}s"
                per_turn.append({"turn": turn_idx, "status": "timeout", "wall_clock_s": turn_elapsed, **turn_delta})
                break
            turns_done += 1
            replies.append((stdout or stderr or "").strip())
            per_turn.append(
                {
                    "turn": turn_idx,
                    "status": "completed" if proc.returncode == 0 else "failed",
                    "wall_clock_s": turn_elapsed,
                    **turn_delta,
                }
            )
            if proc.returncode != 0:
                exec_status = "failed"
                error_msg = f"Hermes exited {proc.returncode} on turn {turn_idx}: {(stderr or stdout or '').strip()[-240:]}"
                break

        # Recover partial session_id from state.db if Hermes was SIGKILLed before printing its footer
        if not session_id:
            new_sids = sorted(_hermes_session_ids_snapshot() - known_sids_before)
            if len(new_sids) == 1:
                session_id = new_sids[0]

        stats = _read_hermes_session_telemetry(session_id)
        tot_in, unc_in, norm_cached = normalize_provider_tokens(
            provider_style="exclusive",
            reported_input=stats.get("input_tokens"),
            reported_cached=stats.get("cached_tokens"),
        )
        actual_m = str(stats.get("model") or model or "hermes-default")
        fallback_seen = bool(model and actual_m and actual_m != model and not actual_m.endswith("/" + model))
        return AgentExecutionOutput(
            replies=tuple(replies),
            error=error_msg,
            telemetry=RunTelemetry(
                requested_model=model or "hermes-default",
                actual_models_used=(actual_m,) if actual_m else (),
                reasoning_effort=reasoning_effort or None,
                execution_status=exec_status,
                fallback_occurred=fallback_seen,
                total_input_tokens=tot_in,
                uncached_input_tokens=unc_in,
                cached_tokens=norm_cached,
                output_tokens=stats.get("output_tokens"),
                tool_calls=stats.get("tool_calls"),
                retries=stats.get("retries"),
                context_compactions=stats.get("context_compactions"),
                peak_rss_mb=peak_rss,
                wall_clock_s=time.monotonic() - t0,
                human_interventions=max(0, len(turns) - 1),
                turns_executed=turns_done,
                session_ids=(session_id,) if session_id else (),
                per_turn_telemetry=tuple(per_turn),
            ),
        )

    return _run


def _fmt(val: Any, suffix: str = "", digits: int = 1) -> str:
    if val is None:
        return "—"
    if isinstance(val, float):
        return f"{val:.{digits}f}{suffix}"
    return f"{val}{suffix}"


def _fmt_pct(val: float | None) -> str:
    return "—" if val is None else f"{val * 100:.1f}%"


def _render_pressure_markdown(run_id: str, suite_name: str, data: dict[str, Any]) -> str:
    summary = data.get("summary") or {}
    agents = summary.get("agents") or {}
    scenarios = summary.get("scenarios") or {}
    lines = [
        f"# Phase 7 Pressure Benchmark (`{run_id}` · methodology=`{data.get('methodology_version', METHODOLOGY_VERSION)}` · suite=`{suite_name}` · trials={data.get('trials')} · seed={data.get('seed')})",
        "",
        f"- **Code revision:** `{data.get('code_revision', 'unknown')}` · **Deployed Jaeger runtime:** `{data.get('deployed_runtime_revision', 'unknown')}` · **Reasoning effort:** `{data.get('reasoning_effort', 'unknown')}`",
        "",
        "## Agent Consistency & Status Summary (All Executions)",
        "",
        "| Agent | Models Seen | Status (C/F/T/X) | Passed | Pass Rate | Median Time (s) | Uncached In | Cached In | Total In | Output Tok | Norm Cache % | Mean Tools | Retries | Compactions | Peak RSS (MB) | Quality Pass |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for agent, s in agents.items():
        models_txt = ", ".join(s.get("actual_models_seen") or ()) or "unknown"
        sc = s.get("status_counts") or {}
        st_txt = f"{sc.get('completed', 0)}/{sc.get('failed', 0)}/{sc.get('timeout', 0)}/{sc.get('cancelled', 0)}"
        lines.append(
            f"| {agent} | `{models_txt}` | `{st_txt}` | {s['trials_passed']}/{s['trials_total']} | "
            f"{_fmt_pct(s.get('pass_rate'))} | {_fmt(s.get('median_wall_clock_s'))} | "
            f"{_fmt(s.get('total_uncached_input_tokens'))} | {_fmt(s.get('total_cached_tokens'))} | "
            f"{_fmt(s.get('total_input_tokens'))} | {_fmt(s.get('total_output_tokens'))} | "
            f"{_fmt_pct(s.get('normalized_cache_hit_ratio'))} | {_fmt(s.get('mean_tool_calls'))} | "
            f"{_fmt(s.get('total_retries'))} | {_fmt(s.get('total_compactions'))} | "
            f"{_fmt(s.get('peak_rss_mb'))} | {_fmt_pct(s.get('maintainability_pass_rate'))} |"
        )

    lines.extend(
        [
            "",
            "## Completed-Only Efficiency Summary (Excludes Timeouts / Failures)",
            "",
            "| Agent | Completed | Median Time (s) | Uncached In | Cached In | Total In | Output Tok | Norm Cache % | Mean Tools | Compactions | Peak RSS (MB) |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for agent, s in agents.items():
        c = s.get("completed_only") or {}
        lines.append(
            f"| {agent} | {c.get('count', 0)} | {_fmt(c.get('median_wall_clock_s'))} | "
            f"{_fmt(c.get('total_uncached_input_tokens'))} | {_fmt(c.get('total_cached_tokens'))} | "
            f"{_fmt(c.get('total_input_tokens'))} | {_fmt(c.get('total_output_tokens'))} | "
            f"{_fmt_pct(c.get('normalized_cache_hit_ratio'))} | {_fmt(c.get('mean_tool_calls'))} | "
            f"{_fmt(c.get('total_compactions'))} | {_fmt(c.get('peak_rss_mb'))} |"
        )

    order_balance = data.get("order_balance") or {}
    if order_balance:
        lines.extend(["", f"## Execution Order Balance (`{data.get('order_strategy', 'balanced')}`)", ""])
        lines.append("| Agent | Ran First | Total Slots |")
        lines.append("|---|---:|---:|")
        for ag, ob in sorted(order_balance.items()):
            lines.append(f"| {ag} | {ob.get('first_count', 0)} | {ob.get('total_slots', 0)} |")

    lines.extend(["", "## Scenario Consistency Matrix", ""])
    agent_names = sorted(agents.keys())
    lines.append("| Scenario | Phase | " + " | ".join(agent_names) + " |")
    lines.append("|---|---|" + "|".join(["---"] * len(agent_names)) + "|")
    for sid, info in scenarios.items():
        cells = []
        for ag in agent_names:
            st = (info.get("agents") or {}).get(ag)
            if not st:
                cells.append("—")
            else:
                statuses = st.get("statuses") or []
                parts = [f"{t:.0f}s({sts[0]})" for t, sts in zip(st["times_s"], statuses, strict=False)]
                cells.append(f"{st['passed']}/{st['total']} ({', '.join(parts)})")
        lines.append(f"| `{sid}` | `{info.get('phase')}` | " + " | ".join(cells) + " |")

    lines.extend(["", "## Trial-Level Details & Exposed Weaknesses", ""])
    for r in data.get("results") or []:
        tel = r.get("telemetry") or {}
        q = r.get("quality") or {}
        notes = "; ".join(r.get("notes") or ()).replace("\n", " ")[:240]
        q_warn = "; ".join(q.get("quality_warnings") or ())[:160]
        extra = ""
        if "transfer" in r:
            tr = r["transfer"]
            extra = f" · learn={'PASS' if tr['learn_passed'] else 'FAIL'} transfer={'PASS' if tr['transfer_passed'] else 'FAIL'}"
        lines.append(
            f"- **[{r['agent_label']} · trial {r['trial_index']} · order #{r['execution_order_pos'] + 1}]** "
            f"`{r['scenario_id']}` -> **{'PASS' if r['passed'] else 'FAIL'}** (`{tel.get('execution_status', 'unknown')}`, "
            f"{r['checks_passed']}/{r['checks_total']}){extra} in `{tel.get('wall_clock_s')}s` "
            f"(uncached={_fmt(tel.get('uncached_input_tokens'))}, cached={_fmt(tel.get('cached_tokens'))}, "
            f"cache={_fmt_pct(tel.get('cache_hit_ratio'))}, tools={_fmt(tel.get('tool_calls'))}, "
            f"compactions={_fmt(tel.get('context_compactions'))}, ruff={_fmt(q.get('ruff_error_count'))})"
            + (f"\n  - Notes: {notes}" if notes else "")
            + (f"\n  - Quality warnings: {q_warn}" if q_warn else "")
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Phase 7 randomized multi-trial pressure benchmark (p7f-v2).")
    parser.add_argument("--target", choices=("jaeger", "hermes", "both"), default="both")
    parser.add_argument("--suite-file", default=str(DEFAULT_SUITE_FILE))
    parser.add_argument("--scenarios", default="", help="Comma-separated subset of scenario_ids.")
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--gateway", default=DEFAULT_JAEGER_GATEWAY)
    parser.add_argument("--jaeger-model", default="codex:gpt-6-sol")
    parser.add_argument("--hermes-bin", default="")
    parser.add_argument("--hermes-provider", default="openai-codex")
    parser.add_argument("--hermes-model", default="gpt-6-sol")
    parser.add_argument("--reasoning", default="medium", help="Reasoning effort passed to both agents.")
    parser.add_argument("--timeout-s", type=float, default=240.0)
    parser.add_argument("--out-dir", default="")
    args = parser.parse_args()

    suite_path = Path(args.suite_file).expanduser().resolve()
    all_scenarios = load_pressure_scenarios_from_file(suite_path)
    if args.scenarios.strip():
        wanted = {s.strip() for s in args.scenarios.split(",") if s.strip()}
        selected = tuple(s for s in all_scenarios if s.scenario_id in wanted)
        if not selected:
            raise SystemExit(f"No matching scenarios in {wanted}. Available: {[s.scenario_id for s in all_scenarios]}")
    else:
        selected = all_scenarios

    run_id = f"pressure_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    out_dir = Path(args.out_dir).expanduser() if args.out_dir else (DEFAULT_OUT_ROOT / run_id)
    out_dir.mkdir(parents=True, exist_ok=True)

    deployed_rev = "unknown"
    if args.target in ("jaeger", "both"):
        try:
            h = _http_json(f"{args.gateway.rstrip('/')}/health")
            deployed_rev = str(h.get("commit") or h.get("git_commit") or "unknown")
        except (urllib.error.URLError, OSError, ValueError):
            logger.debug("Unable to read /health commit before benchmark", exc_info=True)

    runners: dict[str, Any] = {}
    if args.target in ("jaeger", "both"):
        runners["jaeger"] = make_jaeger_pressure_runner(
            gateway=args.gateway,
            model=args.jaeger_model,
            reasoning_effort=args.reasoning,
            per_turn_timeout_s=args.timeout_s,
        )
    if args.target in ("hermes", "both"):
        runners["hermes"] = make_hermes_pressure_runner(
            hermes_bin=args.hermes_bin,
            model=args.hermes_model,
            provider=args.hermes_provider,
            reasoning_effort=args.reasoning,
            per_turn_timeout_s=args.timeout_s,
        )

    data = run_randomized_pressure_trials(
        selected,
        runners,
        trials=max(1, int(args.trials)),
        seed=int(args.seed),
        blind_export_dir=out_dir / "blind_review",
    )
    payload = {
        "run_id": run_id,
        "methodology_version": METHODOLOGY_VERSION,
        "code_revision": _git_head_short(),
        "deployed_runtime_revision": deployed_rev,
        "reasoning_effort": args.reasoning,
        "suite_name": suite_path.stem,
        "live_verified": True,
        **data,
    }
    json_path = out_dir / "report.json"
    md_path = out_dir / "report.md"
    json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(_render_pressure_markdown(run_id, suite_path.stem, payload), encoding="utf-8")
    print(
        json.dumps(
            {
                "run_id": run_id,
                "methodology_version": METHODOLOGY_VERSION,
                "json_report": str(json_path),
                "md_report": str(md_path),
                "blind_review_packs": data["blind_review_packs"],
                "summary": data["summary"],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
