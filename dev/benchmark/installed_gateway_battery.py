"""Run the coding battery against a clean, local, installed Gateway per task.

The verifier runs project code. Use a disposable development account. No automatic
approvals, live Gateway, saved credentials, non-local model, or production project.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
from dataclasses import replace
from http.server import ThreadingHTTPServer
from pathlib import Path

if __package__:
    from . import gateway_battery as battery
    from . import installed_agent_comparison as comparison
else:
    import gateway_battery as battery
    import installed_agent_comparison as comparison

HOST = "127.0.0.1"


# Audit visible tool names independently of model claims. This is a necessary
# check, not proof of what a nested tool or shell command actually accessed.
LOCAL_TOOLS = frozenset(
    {
        "read_file",
        "write_file",
        "edit_file",
        "apply_patch",
        "search_files",
        "glob",
        "shell",
        "execute_code",
        "pty_start",
        "pty_send",
        "pty_read",
        "pty_stop",
        "ask_user",
        "tool_search",
        "tool_describe",
        "tool_call",
    }
)


def review_trace(task, row):
    tools = row.get("tools", [])
    missing = [t for t in task.required_tools if t not in tools]
    outside = sorted(set(tools) - LOCAL_TOOLS)
    within_time = row.get("seconds", float("inf")) <= task.max_seconds
    within_calls = len(tools) <= task.max_tool_calls
    return {
        "missing_tools": missing,
        "outside_local_tools": outside,
        "within_time": within_time,
        "within_call_count": within_calls,
        "accepted": bool(
            row.get("passed")
            and row.get("functional_passed")
            and row.get("model_confirmed")
            and within_time
            and within_calls
            and not missing
            and not outside
        ),
    }


def run_case(root, venv, folder, task, relay_url, deadline):
    folder.mkdir()
    projects = folder / "work"
    projects.mkdir()
    battery.BENCH_ROOT = projects
    if task.id == "background_server" and not battery._port_closed(8931):
        return {
            "task": task.id,
            "passed": False,
            "blocked": "fixture port already in use",
        }
    with socket.socket() as reserve:
        reserve.bind((HOST, 0))
        port = reserve.getsockname()[1]
    origin = f"http://{HOST}:{port}"
    env = comparison.clean_env(
        folder,
        PYTHONPATH="",
        OLLAMA_HOST=relay_url,
        JAEGER_VENV=str(venv),
        JAEGER_GATEWAY_HOST=HOST,
        JAEGER_GATEWAY_PORT=str(port),
        JAEGER_STATE_DIR=str(folder / "state"),
        JAEGER_WORKSPACE=str(projects),
        JAEGER_UI_CACHE=str(folder / "web"),
        JAEGER_MODEL=comparison.MODEL,
        JAEGER_DISABLE_ALL_OPTIONAL_WORKERS="1",
        JAEGER_DISABLE_EMBODIMENT="1",
        JAEGER_OLLAMA_TIMEOUT_S="96",
        JAEGER_APPROVAL_TIMEOUT_S="10",
        JAEGER_UNATTENDED_APPROVAL_TIMEOUT_S="10",
    )
    log_path = folder / "gateway.log"
    with log_path.open("w") as log:
        process = subprocess.Popen(
            [str(root / "jaeger"), "start"],
            cwd=root,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    try:
        comparison.wait_for_gateway(origin, process, log_path)
        start = comparison.trace_position()
        case = replace(
            task,
            timeout=min(task.timeout, deadline),
            prompt=comparison.TOOL_PREAMBLE + task.prompt,
        )
        # Strict mode denies localhost. Only the HTTP fixture needs loopback.
        result = battery.run_one(
            origin,
            comparison.MODEL,
            "",
            case,
            False,
            offline_only=task.id != "background_server",
        )
        with comparison.LOCK:
            confirmed = comparison.confirmed_turn("jaeger", comparison.TRACE[start:])
        result["model_confirmed"] = confirmed
        result["passed"] &= confirmed
        result["functional_passed"] &= confirmed
        return result
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--venv", type=Path, required=True)
    parser.add_argument("--cases", nargs="+", choices=[t.id for t in battery.TASKS])
    parser.add_argument("--timeout", type=int, default=180)
    args = parser.parse_args()
    root = args.root.resolve()
    venv = args.venv.resolve()
    if (
        not (root / "jaeger").is_file()
        or not (venv / "bin/python").is_file()
        or args.timeout < 1
    ):
        parser.error("Expected an installed checkout, a venv and a positive timeout")
    tasks = [task for task in battery.TASKS if not args.cases or task.id in args.cases]
    batch = Path(tempfile.mkdtemp(prefix="jaeger-local-battery-")).resolve()
    print("Private trial directory", batch, flush=True)
    # Also isolate shell verifier children from the invoking user's environment.
    original = os.environ.copy()
    verifier = comparison.clean_env(batch, TMPDIR=str(batch))
    comparison.require_offline_controls(
        root,
        {**verifier, "JAEGER_VENV": str(venv), "PYTHONPATH": ""},
        [
            (
                comparison.TOOL_PREAMBLE + t.prompt,
                "loopback" if t.id == "background_server" else "offline",
            )
            for t in tasks
        ],
    )
    passed = 0
    try:
        os.environ.clear()
        os.environ.update(verifier)
        with ThreadingHTTPServer((HOST, 0), comparison.OllamaRelay) as relay:
            relay_url = f"http://{HOST}:{relay.server_port}"
            threading.Thread(target=relay.serve_forever, daemon=True).start()
            try:
                for task in tasks:
                    print("Starting", task.id, flush=True)
                    row = run_case(
                        root, venv, batch / task.id, task, relay_url, args.timeout
                    )
                    row["trace_review"] = review_trace(task, row)
                    with (batch / "trials.jsonl").open("a") as out:
                        out.write(json.dumps(row) + "\n")
                    passed += int(row["trace_review"]["accepted"])
                    public = {
                        key: row[key]
                        for key in row
                        if key not in {"answer", "error", "verifier"}
                    }
                    print(json.dumps(public), flush=True)
            finally:
                relay.shutdown()
    finally:
        os.environ.clear()
        os.environ.update(original)
    print(f"{passed}/{len(tasks)} passed including visible tool scope")
    return int(passed != len(tasks))


if __name__ == "__main__":
    sys.exit(main())
