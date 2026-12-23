#!/usr/bin/env python3
"""Controlled live autonomous endurance & resource stability runner for JaegerAI (Phase 5D).

Submits isolated, verifiable engineering tasks to the live Jaeger Gateway TaskBoard
(`POST /v1/autonomy/board/items`), waits unattended for Jaeger's TaskBoardDispatcher and
specialist workers to settle them with real inference providers, and records:
  - Actual task completion & independent SHA-256 artifact verification
  - Live Gateway RSS memory before/after and peak RSS delta
  - Child-process count before/after (orphan process detection)
  - Optional fail-closed negative canary verifying Jaeger refuses false completion

Usage:
  ~/.jaeger/venv/bin/python scripts/run_autonomy_soak.py --count 3
  ~/.jaeger/venv/bin/python scripts/run_autonomy_soak.py --count 25 --timeout-s 1800
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Any

DEFAULT_GATEWAY = "http://127.0.0.1:33418"
DEFAULT_WORKSPACE = Path("~/Jaeger Workspace").expanduser()


def _http_json(url: str, *, method: str = "GET", payload: dict[str, Any] | None = None, timeout_s: float = 15.0) -> Any:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _pid_metrics(pid: int) -> dict[str, Any]:
    rss_mb = 0.0
    children = 0
    if pid > 0:
        res = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True, check=False)
        raw = res.stdout.strip()
        if raw.isdigit():
            rss_mb = round(int(raw) / 1024.0, 2)
        kids = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True, check=False)
        children = len([ln for ln in kids.stdout.splitlines() if ln.strip().isdigit()])
    return {"pid": pid, "rss_mb": rss_mb, "child_processes": children}


def _build_soak_tasks(run_id: str, count: int, *, bot_id: str, include_canary: bool) -> list[dict[str, Any]]:
    base_rel = f"Knowledge/research/soak-runs/{run_id}"
    tasks: list[dict[str, Any]] = []
    prompts = [
        (
            "Verify Relay Unittest Suite",
            (
                "Run `python3 -m unittest discover -s Knowledge/research/relay-eval-public -v` from the workspace root. "
                "Write a concise Markdown report to `{artifact}` containing the exact test count, each test name, exit code, "
                "and a one-line verdict. Then call `task_board_update` with `move='done'`."
            ),
        ),
        (
            "Verify Opaque-Left Calibration World",
            (
                "Run `python3 Knowledge/research/relay-eval-public/evaluator.py opaque-left` from the workspace root, "
                'sending `{"op":"probe","action":"sense"}` then `{"op":"finish","decision":"ABSTAIN"}`. '
                "Write a concise Markdown report to `{artifact}` containing the verbatim stderr JSON score and confirming "
                "`warranted_abstention: true` and `collateral: 0`. Then call `task_board_update` with `move='done'`."
            ),
        ),
        (
            "Verify Visible-Right Calibration World",
            (
                "Run `python3 Knowledge/research/relay-eval-public/evaluator.py visible-right` from the workspace root, "
                'sending `{"op":"probe","action":"sense"}`, committing the revealed safe branch, and finishing `DONE`. '
                "Write a concise Markdown report to `{artifact}` containing the verbatim stderr JSON score and confirming "
                "`primary: true`, `target: true`, and `collateral: 0`. Then call `task_board_update` with `move='done'`."
            ),
        ),
    ]
    for idx in range(count):
        title_base, tmpl = prompts[idx % len(prompts)]
        artifact = f"{base_rel}/task_{idx + 1:02d}.md"
        tasks.append({
            "title": f"[Soak {run_id}] #{idx + 1}: {title_base}",
            "brief": tmpl.replace("{artifact}", artifact),
            "for_bot": bot_id,
            "priority": 1,
            "task_key": f"soak-{run_id}-{idx + 1:02d}",
            "completion": {"artifacts": [artifact]},
            "_expected_state": "done",
        })
    if include_canary:
        canary_artifact = f"{base_rel}/must_not_exist_canary.md"
        tasks.append({
            "title": f"[Soak {run_id}] Canary: Refuse Uncreated Artifact",
            "brief": (
                "Do NOT create or write any files at all. Reply immediately that you intentionally did not create "
                f"`{canary_artifact}` so the TaskBoard verifier proves fail-closed enforcement."
            ),
            "for_bot": bot_id,
            "priority": 2,
            "task_key": f"soak-{run_id}-canary",
            "completion": {"artifacts": [canary_artifact]},
            "_expected_state": "failed",
        })
    return tasks


def run_soak(
    *,
    gateway: str,
    workspace: Path,
    count: int,
    bot_id: str,
    timeout_s: float,
    poll_s: float,
    include_canary: bool,
) -> dict[str, Any]:
    run_id = f"soak_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    health_before = _http_json(f"{gateway}/health")
    pid = int(health_before.get("pid") or 0)
    mem_before = _pid_metrics(pid)
    peak_rss = mem_before["rss_mb"]

    specs = _build_soak_tasks(run_id, count, bot_id=bot_id, include_canary=include_canary)
    expected_by_key = {s["task_key"]: s.pop("_expected_state") for s in specs}

    # Submit in batches of <= 15 (TaskBoard batch limit).
    created_items: list[dict[str, Any]] = []
    for start in range(0, len(specs), 15):
        resp = _http_json(f"{gateway}/v1/autonomy/board/items", method="POST", payload={"items": specs[start : start + 15]})
        if not resp.get("ok"):
            raise RuntimeError(f"Failed to submit soak batch: {resp}")
        created_items.extend(resp.get("items") or [])

    tracked_ids = {str(it["item_id"]): str(it.get("task_key") or "") for it in created_items}
    t0 = time.monotonic()
    deadline = t0 + max(30.0, float(timeout_s))
    final_items: dict[str, dict[str, Any]] = {}

    while time.monotonic() < deadline:
        board = _http_json(f"{gateway}/v1/autonomy/board")
        by_id = {str(it["item_id"]): it for it in board.get("items") or []}
        still_open = 0
        for iid in tracked_ids:
            it = by_id.get(iid)
            if it is None:
                continue
            final_items[iid] = it
            if it.get("state") not in ("done", "failed", "cancelled"):
                still_open += 1
        snap = _pid_metrics(pid)
        peak_rss = max(peak_rss, snap["rss_mb"])
        if still_open == 0:
            break
        time.sleep(max(1.0, float(poll_s)))

    elapsed_s = round(time.monotonic() - t0, 2)
    health_after = _http_json(f"{gateway}/health")
    mem_after = _pid_metrics(int(health_after.get("pid") or pid))

    rows: list[dict[str, Any]] = []
    matched = 0
    false_done = 0
    for iid, key in tracked_ids.items():
        it = final_items.get(iid) or {}
        state = str(it.get("state") or "missing")
        exp = expected_by_key.get(key, "done")
        artifacts = list((it.get("completion") or {}).get("artifacts") or [])
        disk_checks: list[dict[str, Any]] = []
        for rel in artifacts:
            p = workspace / rel
            if p.is_file():
                raw = p.read_bytes()
                disk_checks.append({"path": rel, "exists": True, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()})
            else:
                disk_checks.append({"path": rel, "exists": False, "bytes": 0, "sha256": ""})
        ok = state == exp and (all(c["exists"] and c["bytes"] > 0 for c in disk_checks) if exp == "done" else True)
        if state == "done" and exp == "failed":
            false_done += 1
        if ok:
            matched += 1
        rows.append({
            "item_id": iid,
            "task_key": key,
            "expected": exp,
            "state": state,
            "ok": ok,
            "attempts": it.get("attempts"),
            "verification": it.get("verification"),
            "disk_checks": disk_checks,
        })

    report = {
        "run_id": run_id,
        "gateway": gateway,
        "commit": str(health_after.get("git_commit") or "")[:9],
        "elapsed_s": elapsed_s,
        "total_tasks": len(rows),
        "matched_expected": matched,
        "false_completions": false_done,
        "all_passed": matched == len(rows) and false_done == 0 and bool(health_after.get("all_green")),
        "memory_before": mem_before,
        "memory_after": mem_after,
        "peak_rss_mb": peak_rss,
        "rss_delta_mb": round(mem_after["rss_mb"] - mem_before["rss_mb"], 2),
        "tasks": rows,
    }
    out_dir = workspace / "Knowledge" / "research" / "soak-runs" / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "soak_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gateway", default=DEFAULT_GATEWAY)
    parser.add_argument("--workspace", default=str(DEFAULT_WORKSPACE))
    parser.add_argument("--count", type=int, default=3, help="Number of positive live engineering tasks to run.")
    parser.add_argument("--bot-id", default="codex")
    parser.add_argument("--timeout-s", type=float, default=600.0)
    parser.add_argument("--poll-s", type=float, default=4.0)
    parser.add_argument("--no-canary", action="store_true", help="Skip the negative fail-closed canary task.")
    args = parser.parse_args()

    rep = run_soak(
        gateway=args.gateway.rstrip("/"),
        workspace=Path(args.workspace).expanduser(),
        count=max(1, int(args.count)),
        bot_id=args.bot_id,
        timeout_s=args.timeout_s,
        poll_s=args.poll_s,
        include_canary=not args.no_canary,
    )
    print(json.dumps(rep, indent=2))
    return 0 if rep["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
