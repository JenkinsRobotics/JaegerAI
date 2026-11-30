#!/usr/bin/env python3
"""Run the Gateway coding battery through the installed Codex CLI.

This is a behavioral reference, not a Codex compatibility layer.  It reuses the
same fixtures and independent artifact/scope/answer verifier as
``gateway_battery.py`` while retaining Codex's native event names in results.
"""
from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import time
from pathlib import Path

from gateway_battery import RESULTS, TASKS, Task, grade, prepare


def run_one(codex: str, task: Task, *, repetition: int = 1, model: str = "") -> dict:
    workspace = prepare("codex-direct", task)
    answer_file = workspace / ".codex-last-message.txt"
    command = [
        codex, "exec", "-C", str(workspace), "--sandbox", "workspace-write",
        "--skip-git-repo-check", "--ephemeral", "--ignore-user-config", "--json",
        "--output-last-message", str(answer_file),
    ]
    if model:
        command.extend(("--model", model))
    command.append(task.prompt)
    started = time.time()
    try:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=task.timeout)
        error = completed.stderr.strip()[-1000:] if completed.returncode else ""
        events = []
        for line in completed.stdout.splitlines():
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                events.append(value)
        answer = answer_file.read_text(encoding="utf-8") if answer_file.exists() else ""
        tool_items = [
            event.get("item", {}) for event in events
            if event.get("type") in ("item.started", "item.completed")
            and (event.get("item") or {}).get("type") in ("command_execution", "mcp_tool_call", "file_change")
        ]
        # A started/completed pair is one call.  Item IDs are stable in Codex JSONL.
        native_calls = list({str(item.get("id")): item for item in tool_items}.values())
        tools = [str(item.get("type")) for item in native_calls]
        terminal = any(event.get("type") == "turn.completed" for event in events)
    except Exception as exc:  # noqa: BLE001 - benchmark records crashes as outcomes
        answer, tools, native_calls, terminal, error = "", [], [], False, repr(exc)
    elapsed = round(time.time() - started, 1)
    dimensions, detail = grade(task, workspace, answer=answer, tools=[], elapsed_s=elapsed)
    # Tool *names* are framework-specific. Preserve common time/count limits here;
    # artifact/scope verification proves whether the native method actually worked.
    dimensions["efficiency"] = len(tools) <= task.max_tool_calls and elapsed <= task.max_seconds
    functional = dimensions["artifact"] and dimensions["scope"] and dimensions["response"] and terminal
    return {
        "model": model or "codex-default", "task": task.id, "category": task.category,
        "repetition": repetition, "passed": functional and dimensions["efficiency"],
        "functional_passed": functional, "dimensions": dimensions, "verifier": detail,
        "terminal": "turn.completed" if terminal else None, "status": "completed" if terminal else "failed",
        "seconds": elapsed, "tools": tools, "error": error, "answer": answer[:300],
        "native_calls": [
            {key: item.get(key) for key in ("type", "command", "server", "tool", "status") if item.get(key) is not None}
            for item in native_calls
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--codex", default="/opt/homebrew/bin/codex")
    parser.add_argument("--model", default="")
    parser.add_argument("--tasks", default="", help="comma-separated task IDs; default is all")
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    wanted = {value for value in args.tasks.split(",") if value}
    tasks = [task for task in TASKS if not wanted or task.id in wanted]
    rows = []
    for repetition in range(1, max(1, min(args.repeat, 10)) + 1):
        for task in tasks:
            row = run_one(args.codex, task, repetition=repetition, model=args.model)
            rows.append(row)
            print(f"{'PASS' if row['passed'] else 'FAIL'} {task.id} "
                  f"{row['seconds']}s {len(row['tools'])} native calls", flush=True)
    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    output = RESULTS / f"codex-battery-{stamp}.json"
    passed = sum(bool(row["passed"]) for row in rows)
    summary = {
        "driver": "codex-cli", "model": args.model or "codex-default", "passed": passed,
        "total": len(rows), "median_seconds": statistics.median(row["seconds"] for row in rows) if rows else 0,
        "rows": rows,
    }
    output.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps({**{k: v for k, v in summary.items() if k != "rows"}, "result": str(output)}, indent=2))
    return 0 if passed == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
