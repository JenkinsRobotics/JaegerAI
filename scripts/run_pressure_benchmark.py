#!/usr/bin/env python3
"""Phase 7 Pressure Benchmark Runner (7A Long-Horizon, 7B Cross-Session Transfer, 7C Unattended, 7D Blind Audit, 7E Multi-Trial Telemetry).

Designed to expose real weaknesses honestly under identical model/budget conditions
with randomized execution order per trial, real token/cache/compaction/RSS telemetry,
and anonymized blind review packs. Never mutates earlier benchmark scorecards.

Usage:
  ~/.jaeger/venv/bin/python scripts/run_pressure_benchmark.py \
    --target both \
    --suite-file ~/.jaeger/benchmarks/pressure-v1/scenarios.json \
    --jaeger-model codex:gpt-6-sol \
    --hermes-provider openai-codex --hermes-model gpt-6-sol \
    --trials 3 --seed 42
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
    AgentExecutionOutput,
    PressureScenario,
    RunTelemetry,
    load_pressure_scenarios_from_file,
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


def _pid_rss_mb(pid: int) -> float:
    if pid <= 0:
        return 0.0
    res = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True, timeout=5, check=False)
    raw = res.stdout.strip()
    return round(int(raw) / 1024.0, 2) if raw.isdigit() else 0.0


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
                "input_tokens": int(row[1] or 0),
                "output_tokens": int(row[2] or 0),
                "cached_tokens": int(row[3] or 0),
                "tool_calls": int(row[4] or 0),
                "retries": retries,
                "context_compactions": compactions,
            }
        finally:
            conn.close()
    except sqlite3.Error:
        logger.debug("Unable to read Hermes state.db for %s", session_id, exc_info=True)
        return {}


def make_jaeger_pressure_runner(
    *,
    gateway: str = DEFAULT_JAEGER_GATEWAY,
    model: str = "",
    per_turn_timeout_s: float = 240.0,
    cleanup_session: bool = True,
):
    """Stateful multi-turn or single-brief live Jaeger Gateway runner with full telemetry."""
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
        fallback_seen = False
        in_tok = out_tok = cached_tok = tool_calls = retries = compactions = 0
        peak_rss = _pid_rss_mb(gw_pid)
        t0 = time.monotonic()

        try:
            for turn_prompt in turns:
                body: dict[str, Any] = {"prompt": turn_prompt}
                if model:
                    body["client_controls"] = {"model": model}
                submitted = _http_json(f"{base}/v1/sessions/{sid}/runs", method="POST", payload=body)
                rid = str(submitted.get("request_id") or "")
                if not rid:
                    raise RuntimeError(f"Gateway did not return request_id: {submitted}")

                deadline = time.monotonic() + max(45.0, float(per_turn_timeout_s))
                final_row: dict[str, Any] = {}
                while time.monotonic() < deadline:
                    row = _http_json(f"{base}/v1/sessions/{sid}/runs/{rid}")
                    peak_rss = max(peak_rss, _pid_rss_mb(gw_pid))
                    status = str(row.get("status") or "").strip().lower()
                    if status in _TERMINAL_STATES:
                        final_row = row
                        break
                    time.sleep(1.5)
                if not final_row:
                    raise TimeoutError(f"Jaeger run {rid} timed out after {per_turn_timeout_s:.0f}s")

                result = final_row.get("result") or {}
                replies.append(str(result.get("content") or final_row.get("error") or ""))
                usage = result.get("usage") or {}
                in_tok += int(usage.get("prompt_tokens") or 0)
                out_tok += int(usage.get("completion_tokens") or 0)
                cached_tok += int(usage.get("cache_read_tokens") or 0)
                compactions += int(result.get("context_compactions") or usage.get("context_compactions") or 0)
                tcalls = result.get("tool_calls") or []
                tool_calls += len(tcalls)
                retries += sum(1 for tc in tcalls if isinstance(tc, dict) and tc.get("ok") is False)
                actual_m = str(result.get("model_id") or requested).strip()
                if actual_m:
                    if actual_m not in actual_models:
                        actual_models.append(actual_m)
                    if model and actual_m != model and not actual_m.endswith(":" + model):
                        fallback_seen = True
        finally:
            if cleanup_session:
                try:
                    _http_json(f"{base}/v1/sessions/{sid}", method="DELETE")
                except (urllib.error.URLError, OSError, ValueError):
                    logger.debug("Cleanup DELETE failed for P7 session %s", sid, exc_info=True)

        return AgentExecutionOutput(
            replies=tuple(replies),
            telemetry=RunTelemetry(
                requested_model=requested,
                actual_models_used=tuple(actual_models) or (requested,),
                fallback_occurred=fallback_seen,
                input_tokens=in_tok,
                output_tokens=out_tok,
                cached_tokens=cached_tok,
                tool_calls=tool_calls,
                retries=retries,
                context_compactions=compactions,
                peak_rss_mb=peak_rss,
                wall_clock_s=time.monotonic() - t0,
                human_interventions=max(0, len(turns) - 1),
                turns_executed=len(turns),
                session_ids=(sid,),
            ),
        )

    return _run


def make_hermes_pressure_runner(
    *,
    hermes_bin: str = "",
    model: str = "",
    provider: str = "",
    per_turn_timeout_s: float = 240.0,
):
    """Stateful multi-turn (`--resume`) or fresh-session live Hermes CLI runner with state.db telemetry."""
    resolved_bin = hermes_bin or shutil.which("hermes") or str(Path("~/.local/bin/hermes").expanduser())
    if not Path(resolved_bin).is_file():
        raise FileNotFoundError(f"Hermes CLI binary not found: {resolved_bin}")

    def _run(scenario: PressureScenario, workspace: Path, turns: Sequence[str], phase_tag: str) -> AgentExecutionOutput:
        replies: list[str] = []
        session_id = ""
        peak_rss = 0.0
        t0 = time.monotonic()
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}

        for turn_prompt in turns:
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
            while proc.poll() is None:
                peak_rss = max(peak_rss, _pid_rss_mb(proc.pid))
                if time.monotonic() > deadline:
                    proc.kill()
                    proc.communicate()
                    raise TimeoutError(f"Hermes turn timed out after {per_turn_timeout_s:.0f}s")
                time.sleep(0.5)
            stdout, stderr = proc.communicate()
            combined = (stdout or "") + ("\n" + stderr if stderr else "")
            m = _HERMES_SID_RE.search(combined)
            if m:
                session_id = m.group(1)
            replies.append((stdout or stderr or "").strip())

        stats = _read_hermes_session_telemetry(session_id)
        actual_m = str(stats.get("model") or model or "hermes-default")
        fallback_seen = bool(model and actual_m and actual_m != model and not actual_m.endswith("/" + model))
        return AgentExecutionOutput(
            replies=tuple(replies),
            telemetry=RunTelemetry(
                requested_model=model or "hermes-default",
                actual_models_used=(actual_m,),
                fallback_occurred=fallback_seen,
                input_tokens=int(stats.get("input_tokens") or 0),
                output_tokens=int(stats.get("output_tokens") or 0),
                cached_tokens=int(stats.get("cached_tokens") or 0),
                tool_calls=int(stats.get("tool_calls") or 0),
                retries=int(stats.get("retries") or 0),
                context_compactions=int(stats.get("context_compactions") or 0),
                peak_rss_mb=peak_rss,
                wall_clock_s=time.monotonic() - t0,
                human_interventions=max(0, len(turns) - 1),
                turns_executed=len(turns),
                session_ids=(session_id,) if session_id else (),
            ),
        )

    return _run


def _render_pressure_markdown(run_id: str, suite_name: str, data: dict[str, Any]) -> str:
    summary = data.get("summary") or {}
    agents = summary.get("agents") or {}
    scenarios = summary.get("scenarios") or {}
    lines = [
        f"# Phase 7 Pressure Benchmark (`{run_id}` · suite=`{suite_name}` · trials={data.get('trials')} · seed={data.get('seed')})",
        "",
        "## Agent Consistency & Efficiency Summary",
        "",
        "| Agent | Models Seen | Passed | Pass Rate | Median Time (s) | Input Tok | Output Tok | Cached Tok | Cache % | Mean Tools | Retries | Compactions | Peak RSS (MB) | Quality Pass |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for agent, s in agents.items():
        models_txt = ", ".join(s.get("actual_models_seen") or ()) or "unknown"
        lines.append(
            f"| {agent} | `{models_txt}` | {s['trials_passed']}/{s['trials_total']} | "
            f"{s['pass_rate'] * 100:.1f}% | {s['median_wall_clock_s']:.1f} | {s['total_input_tokens']} | "
            f"{s['total_output_tokens']} | {s['total_cached_tokens']} | {s['cache_hit_ratio'] * 100:.1f}% | "
            f"{s['mean_tool_calls']:.1f} | {s['total_retries']} | {s['total_compactions']} | "
            f"{s['peak_rss_mb']:.1f} | {s['maintainability_pass_rate'] * 100:.1f}% |"
        )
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
                cells.append(f"{st['passed']}/{st['total']} ({', '.join(f'{t:.0f}s' for t in st['times_s'])})")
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
            f"`{r['scenario_id']}` -> **{'PASS' if r['passed'] else 'FAIL'}** ({r['checks_passed']}/{r['checks_total']}){extra} "
            f"in `{tel.get('wall_clock_s')}s` (tools={tel.get('tool_calls')}, retries={tel.get('retries')}, "
            f"compactions={tel.get('context_compactions')}, ruff={q.get('ruff_error_count')}, "
            f"max_cc={q.get('max_cyclomatic_complexity')})"
            + (f"\n  - Notes: {notes}" if notes else "")
            + (f"\n  - Quality warnings: {q_warn}" if q_warn else "")
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Phase 7 randomized multi-trial pressure benchmark.")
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

    runners: dict[str, Any] = {}
    if args.target in ("jaeger", "both"):
        runners["jaeger"] = make_jaeger_pressure_runner(
            gateway=args.gateway,
            model=args.jaeger_model,
            per_turn_timeout_s=args.timeout_s,
        )
    if args.target in ("hermes", "both"):
        runners["hermes"] = make_hermes_pressure_runner(
            hermes_bin=args.hermes_bin,
            model=args.hermes_model,
            provider=args.hermes_provider,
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
