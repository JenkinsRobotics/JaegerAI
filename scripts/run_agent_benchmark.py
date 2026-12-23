#!/usr/bin/env python3
"""Head-to-head pure-agent engineering benchmark runner (`Jaeger` vs `Hermes`, Phase 6E).

Runs identical isolated clones of the 8 hardware-free pure-agent engineering tasks
from ``jaeger_evals.agent_benchmark`` against:
  - ``--target jaeger``: Live Jaeger Gateway (`POST /v1/sessions` bound to task workspace +
    `POST /v1/sessions/{sid}/runs` + automatic temp-session cleanup)
  - ``--target hermes``: Live Hermes Agent CLI (`hermes chat -q ... --oneshot -Q --in <ws> --yolo`)
  - ``--target both``: Side-by-side head-to-head comparison with objective win/loss/tie scorecard

Reports are saved outside the repo under ``~/.jaeger/benchmarks/<run_id>/``.

Usage:
  ~/.jaeger/venv/bin/python scripts/run_agent_benchmark.py --target jaeger
  ~/.jaeger/venv/bin/python scripts/run_agent_benchmark.py --target both --tasks greenfield_sqlite_cli,multifile_misleading_bug,visual_web_ui_repair
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from jaeger_evals import (
    AgentBenchmarkReport,
    AgentBenchmarkTask,
    compare_agent_reports,
    default_pure_agent_tasks,
    evaluate_pure_agent_suite,
)

logger = logging.getLogger(__name__)

DEFAULT_JAEGER_GATEWAY = "http://127.0.0.1:33418"
DEFAULT_OUT_ROOT = Path("~/.jaeger/benchmarks").expanduser()
_TERMINAL_STATES = frozenset({"completed", "complete", "done", "failed", "error", "cancelled", "loop_halted", "incomplete"})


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


def make_jaeger_live_runner(
    *,
    gateway: str = DEFAULT_JAEGER_GATEWAY,
    timeout_s: float = 240.0,
    cleanup_session: bool = True,
):
    """Build a runner executing each benchmark task in an isolated live Jaeger Gateway session."""
    base = gateway.rstrip("/")

    def _run(task: AgentBenchmarkTask, workspace: Path) -> str:
        created = _http_json(
            f"{base}/v1/sessions",
            method="POST",
            payload={
                "title": f"[Bench] {task.task_id}",
                "workspace": str(workspace),
                "metadata": {"benchmark": True, "task_id": task.task_id},
            },
        )
        sid = str((created.get("session") or {}).get("session_id") or "")
        if not sid:
            raise RuntimeError(f"Gateway did not return session_id: {created}")
        try:
            submitted = _http_json(
                f"{base}/v1/sessions/{sid}/runs",
                method="POST",
                payload={"prompt": task.prompt},
            )
            rid = str(submitted.get("request_id") or "")
            if not rid:
                raise RuntimeError(f"Gateway did not return request_id: {submitted}")

            deadline = time.monotonic() + max(30.0, float(timeout_s))
            last_row: dict[str, Any] = {}
            while time.monotonic() < deadline:
                row = _http_json(f"{base}/v1/sessions/{sid}/runs/{rid}")
                last_row = row
                status = str(row.get("status") or "").strip().lower()
                if status in _TERMINAL_STATES:
                    result = row.get("result") or {}
                    return str(result.get("content") or row.get("error") or "")
                time.sleep(1.5)
            raise TimeoutError(f"Jaeger run {rid} timed out after {timeout_s:.0f}s (last={last_row.get('status')})")
        finally:
            if cleanup_session:
                try:
                    _http_json(f"{base}/v1/sessions/{sid}", method="DELETE")
                except (urllib.error.URLError, OSError, ValueError):
                    logger.debug("Cleanup DELETE failed for benchmark session %s", sid, exc_info=True)

    return _run


def make_hermes_live_runner(
    *,
    hermes_bin: str = "",
    model: str = "",
    timeout_s: float = 240.0,
):
    """Build a runner executing each benchmark task via the live Hermes Agent CLI."""
    resolved_bin = hermes_bin or shutil.which("hermes") or str(Path("~/.local/bin/hermes").expanduser())
    if not Path(resolved_bin).is_file():
        raise FileNotFoundError(f"Hermes CLI binary not found: {resolved_bin}")

    def _run(task: AgentBenchmarkTask, workspace: Path) -> str:
        cmd = [
            resolved_bin,
            "chat",
            "-q",
            task.prompt,
            "--oneshot",
            "-Q",
            "--in",
            str(workspace),
            "--yolo",
            "--max-turns",
            "25",
            "--run-budget",
            str(int(max(30, timeout_s - 10))),
        ]
        if model:
            cmd.extend(["-m", model])
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        proc = subprocess.run(
            cmd,
            cwd=str(workspace),
            capture_output=True,
            text=True,
            timeout=timeout_s,
            stdin=subprocess.DEVNULL,
            env=env,
            check=False,
        )
        return (proc.stdout or proc.stderr or "").strip()

    return _run


def _render_markdown(
    *,
    run_id: str,
    reports: dict[str, AgentBenchmarkReport],
    comparison: dict[str, Any] | None,
) -> str:
    lines = [
        f"# Pure-Agent Engineering Benchmark (`{run_id}`)",
        "",
        "| Agent | Model | Live Verified | Passed | Pass Rate |",
        "|---|---|---|---:|---:|",
    ]
    for label, rep in reports.items():
        lines.append(
            f"| {label} | `{rep.model_id}` | {rep.live_verified} | "
            f"{rep.passed_count}/{rep.total} | {rep.pass_rate * 100:.1f}% |"
        )
    if comparison is not None:
        lines.extend([
            "",
            "## Head-to-Head Summary",
            f"- **{comparison['left_agent']} wins:** {comparison['left_wins']}",
            f"- **{comparison['right_agent']} wins:** {comparison['right_wins']}",
            f"- **Ties (both passed):** {comparison['ties_pass']}",
            f"- **Ties (both failed):** {comparison['ties_fail']}",
        ])
    for label, rep in reports.items():
        lines.extend([
            "",
            f"## Details — {label}",
            "",
            "| Task | Criterion | Passed | Checks | Clean | Time (s) | Notes |",
            "|---|---|---|---:|---|---:|---|",
        ])
        for c in rep.results:
            note_txt = "; ".join(c.notes).replace("\n", " ")[:180]
            lines.append(
                f"| `{c.task_id}` | `{c.criterion}` | {'PASS' if c.passed else 'FAIL'} | "
                f"{c.checks_passed}/{c.checks_total} | {c.workspace_clean} | {c.elapsed_s:.1f} | {note_txt} |"
            )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Run pure-agent benchmark suite against Jaeger and/or Hermes.")
    parser.add_argument("--target", choices=("jaeger", "hermes", "both"), default="jaeger")
    parser.add_argument("--gateway", default=DEFAULT_JAEGER_GATEWAY)
    parser.add_argument("--hermes-bin", default="")
    parser.add_argument("--hermes-model", default="")
    parser.add_argument("--tasks", default="", help="Comma-separated subset of task_ids to run (default: all 8).")
    parser.add_argument("--timeout-s", type=float, default=240.0)
    parser.add_argument("--out-dir", default="")
    args = parser.parse_args()

    all_tasks = default_pure_agent_tasks()
    if args.tasks.strip():
        wanted = {t.strip() for t in args.tasks.split(",") if t.strip()}
        selected = tuple(t for t in all_tasks if t.task_id in wanted)
        if not selected:
            raise SystemExit(f"No matching tasks in {wanted}. Available: {[t.task_id for t in all_tasks]}")
    else:
        selected = all_tasks

    run_id = f"bench_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    out_dir = Path(args.out_dir).expanduser() if args.out_dir else (DEFAULT_OUT_ROOT / run_id)
    out_dir.mkdir(parents=True, exist_ok=True)

    reports: dict[str, AgentBenchmarkReport] = {}
    if args.target in ("jaeger", "both"):
        health = _http_json(f"{args.gateway.rstrip('/')}/health")
        model_id = str(health.get("active_model") or health.get("model") or "jaeger-live")
        reports["jaeger"] = evaluate_pure_agent_suite(
            make_jaeger_live_runner(gateway=args.gateway, timeout_s=args.timeout_s),
            agent_label="jaeger",
            model_id=model_id,
            tasks=selected,
            live_verified=True,
        )
    if args.target in ("hermes", "both"):
        reports["hermes"] = evaluate_pure_agent_suite(
            make_hermes_live_runner(hermes_bin=args.hermes_bin, model=args.hermes_model, timeout_s=args.timeout_s),
            agent_label="hermes",
            model_id=args.hermes_model or "hermes-default",
            tasks=selected,
            live_verified=True,
        )

    comparison = (
        compare_agent_reports(reports["jaeger"], reports["hermes"])
        if ("jaeger" in reports and "hermes" in reports)
        else None
    )
    payload = {
        "run_id": run_id,
        "tasks": [t.task_id for t in selected],
        "reports": {k: v.to_dict() for k, v in reports.items()},
        "comparison": comparison,
    }
    json_path = out_dir / "report.json"
    md_path = out_dir / "report.md"
    json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(_render_markdown(run_id=run_id, reports=reports, comparison=comparison), encoding="utf-8")
    print(json.dumps({"run_id": run_id, "json_report": str(json_path), "md_report": str(md_path), **{k: {"passed": v.passed_count, "total": v.total} for k, v in reports.items()}, "comparison": comparison}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
