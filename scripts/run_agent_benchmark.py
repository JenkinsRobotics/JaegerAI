#!/usr/bin/env python3
"""Head-to-head pure-agent engineering benchmark runner (`Jaeger` vs `Hermes` vs `OpenClaw`).

Runs identical isolated clones of either the built-in 8 pure-agent tasks or an
external unseen holdout suite (`--suite-file <path>`) against:
  - ``--target jaeger``: Live Jaeger Gateway (`POST /v1/sessions` + `/runs` with optional model pin)
  - ``--target hermes``: Live Hermes Agent CLI (`hermes chat -q ... --oneshot -Q --in <ws> --yolo`)
  - ``--target openclaw``: Live OpenClaw CLI (`openclaw agent exec --cwd <ws> --json`)
  - ``--target both``: Jaeger vs Hermes
  - ``--target all``: Genuine 3-way comparison (Jaeger vs Hermes vs OpenClaw)

Reports are written outside the repo under ``~/.jaeger/benchmarks/<run_id>/``.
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
    compare_multi_agent_reports,
    default_pure_agent_tasks,
    evaluate_pure_agent_suite,
    load_benchmark_tasks_from_file,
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
    model: str = "",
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
            run_body: dict[str, Any] = {"prompt": task.prompt}
            if model:
                run_body["client_controls"] = {"model": model}
            submitted = _http_json(f"{base}/v1/sessions/{sid}/runs", method="POST", payload=run_body)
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
    provider: str = "",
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
            "30",
            "--run-budget",
            str(int(max(30, timeout_s - 10))),
        ]
        if provider:
            cmd.extend(["--provider", provider])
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


def make_openclaw_live_runner(
    *,
    openclaw_bin: str = "",
    model: str = "",
    timeout_s: float = 240.0,
):
    """Build a runner executing each benchmark task via OpenClaw isolated headless ``agent exec``."""
    resolved_bin = openclaw_bin or shutil.which("openclaw") or "/opt/homebrew/bin/openclaw"
    if not Path(resolved_bin).is_file():
        raise FileNotFoundError(f"OpenClaw CLI binary not found: {resolved_bin}")

    def _run(task: AgentBenchmarkTask, workspace: Path) -> str:
        cmd = [
            resolved_bin,
            "agent",
            "exec",
            "--cwd",
            str(workspace),
            "--timeout",
            str(int(max(30, timeout_s - 10))),
            "--json",
        ]
        if model:
            cmd.extend(["--model", model])
        cmd.append(task.prompt)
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
        raw = (proc.stdout or "").strip()
        if raw:
            for line in reversed(raw.splitlines()):
                text = line.strip()
                if text.startswith("{"):
                    try:
                        parsed = json.loads(text)
                        for key in ("text", "reply", "output", "message", "summary", "content"):
                            val = parsed.get(key)
                            if isinstance(val, str) and val.strip():
                                return val.strip()
                        payloads = parsed.get("payloads")
                        if isinstance(payloads, list):
                            joined = "\n".join(str(p.get("text") or "") for p in payloads if isinstance(p, dict)).strip()
                            if joined:
                                return joined
                        return text
                    except ValueError:
                        logger.debug("Ignoring non-JSON line from OpenClaw exec output")
        return (raw or proc.stderr or "").strip()

    return _run


def _render_markdown(
    *,
    run_id: str,
    suite_name: str,
    reports: dict[str, AgentBenchmarkReport],
    multi_cmp: dict[str, Any],
) -> str:
    lines = [
        f"# Pure-Agent Engineering Benchmark (`{run_id}` · suite=`{suite_name}`)",
        "",
        "| Agent | Model | Live Verified | Passed | Pass Rate | Unique Solves |",
        "|---|---|---|---:|---:|---:|",
    ]
    unique_map = multi_cmp.get("unique_solves") or {}
    for label, rep in reports.items():
        lines.append(
            f"| {label} | `{rep.model_id}` | {rep.live_verified} | "
            f"{rep.passed_count}/{rep.total} | {rep.pass_rate * 100:.1f}% | {int(unique_map.get(label) or 0)} |"
        )
    if len(reports) >= 2:
        labels = list(reports.keys())
        lines.extend([
            "",
            "## Side-by-Side Task Matrix",
            "",
            "| Task | Criterion | " + " | ".join(labels) + " |",
            "|---|---|" + "|".join(["---"] * len(labels)) + "|",
        ])
        for row in multi_cmp.get("tasks") or []:
            cells = []
            for lbl in labels:
                info = (row.get("agents") or {}).get(lbl)
                if info is None:
                    cells.append("—")
                else:
                    cells.append(f"{'PASS' if info['passed'] else 'FAIL'} ({info['elapsed_s']:.1f}s)")
            lines.append(f"| `{row['task_id']}` | `{row['criterion']}` | " + " | ".join(cells) + " |")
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


def _resolve_targets(target: str) -> tuple[str, ...]:
    if target == "both":
        return ("jaeger", "hermes")
    if target == "all":
        return ("jaeger", "hermes", "openclaw")
    return (target,)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run pure-agent benchmark suite against Jaeger, Hermes, and/or OpenClaw.")
    parser.add_argument("--target", choices=("jaeger", "hermes", "openclaw", "both", "all"), default="jaeger")
    parser.add_argument("--suite-file", default="", help="Optional external unseen holdout JSON suite path.")
    parser.add_argument("--gateway", default=DEFAULT_JAEGER_GATEWAY)
    parser.add_argument("--jaeger-model", default="", help="Optional per-run Jaeger model override (e.g. codex:gpt-5.6-sol).")
    parser.add_argument("--hermes-bin", default="")
    parser.add_argument("--hermes-model", default="", help="Optional Hermes model override (e.g. gpt-5.6-sol).")
    parser.add_argument("--hermes-provider", default="", help="Optional Hermes provider override (e.g. openai-codex).")
    parser.add_argument("--openclaw-bin", default="")
    parser.add_argument("--openclaw-model", default="", help="Optional OpenClaw model override (e.g. openai/gpt-5.6-sol).")
    parser.add_argument("--tasks", default="", help="Comma-separated subset of task_ids to run.")
    parser.add_argument("--timeout-s", type=float, default=240.0)
    parser.add_argument("--out-dir", default="")
    args = parser.parse_args()

    if args.suite_file.strip():
        suite_path = Path(args.suite_file).expanduser().resolve()
        all_tasks = load_benchmark_tasks_from_file(suite_path)
        suite_name = suite_path.stem
    else:
        all_tasks = default_pure_agent_tasks()
        suite_name = "builtin_v1"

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

    targets = _resolve_targets(args.target)
    reports: dict[str, AgentBenchmarkReport] = {}
    if "jaeger" in targets:
        health = _http_json(f"{args.gateway.rstrip('/')}/health")
        model_id = args.jaeger_model or str(health.get("active_model") or health.get("model") or "jaeger-live")
        reports["jaeger"] = evaluate_pure_agent_suite(
            make_jaeger_live_runner(gateway=args.gateway, model=args.jaeger_model, timeout_s=args.timeout_s),
            agent_label="jaeger",
            model_id=model_id,
            tasks=selected,
            live_verified=True,
        )
    if "hermes" in targets:
        reports["hermes"] = evaluate_pure_agent_suite(
            make_hermes_live_runner(
                hermes_bin=args.hermes_bin,
                model=args.hermes_model,
                provider=args.hermes_provider,
                timeout_s=args.timeout_s,
            ),
            agent_label="hermes",
            model_id=args.hermes_model or "hermes-default",
            tasks=selected,
            live_verified=True,
        )
    if "openclaw" in targets:
        reports["openclaw"] = evaluate_pure_agent_suite(
            make_openclaw_live_runner(
                openclaw_bin=args.openclaw_bin,
                model=args.openclaw_model,
                timeout_s=args.timeout_s,
            ),
            agent_label="openclaw",
            model_id=args.openclaw_model or "openclaw-default",
            tasks=selected,
            live_verified=True,
        )

    multi_cmp = compare_multi_agent_reports(reports)
    pair_cmp = (
        compare_agent_reports(reports["jaeger"], reports["hermes"])
        if ("jaeger" in reports and "hermes" in reports)
        else None
    )
    payload = {
        "run_id": run_id,
        "suite_name": suite_name,
        "tasks": [t.task_id for t in selected],
        "reports": {k: v.to_dict() for k, v in reports.items()},
        "comparison": pair_cmp,
        "multi_comparison": multi_cmp,
    }
    json_path = out_dir / "report.json"
    md_path = out_dir / "report.md"
    json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(
        _render_markdown(run_id=run_id, suite_name=suite_name, reports=reports, multi_cmp=multi_cmp),
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "run_id": run_id,
                "suite_name": suite_name,
                "json_report": str(json_path),
                "md_report": str(md_path),
                **{k: {"model": v.model_id, "passed": v.passed_count, "total": v.total} for k, v in reports.items()},
                "multi_comparison": multi_cmp,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
