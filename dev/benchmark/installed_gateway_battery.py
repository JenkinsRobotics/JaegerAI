"""Run the coding battery against a clean, local, installed Gateway per task.

The verifier runs project code. Use a disposable development account. No automatic
approvals, live Gateway, saved credentials, non-local model, or production project.
For authenticated local oMLX, set OMLX_API_KEY and pass --omlx-model with the
bare installed ID. Only the relay may use this credential on the selected loopback port.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
from contextlib import closing
from dataclasses import replace
from http.server import ThreadingHTTPServer
from pathlib import Path

if __package__:
    from . import gateway_battery as battery
    from . import installed_agent_comparison as comparison
    from .installed_omlx_relay import OmlxRelay, ollama_preflight
else:
    import gateway_battery as battery
    import installed_agent_comparison as comparison
    from installed_omlx_relay import OmlxRelay, ollama_preflight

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


def check_persistence(database: Path, prompt: str, row: dict) -> dict[str, bool | int]:
    """Bind the one disposable turn to its durable reply, without emitting content."""
    proof = {
        "verified": False,
        "requests": 0,
        "request_completed": False,
        "prompt_matches": False,
        "assistant_rows": 0,
        "matching_nonempty_replies": 0,
        "answer_matches": False,
        "stored_tools_match": False,
    }
    try:
        # The Gateway has exited. Immutable reads avoid creating a WAL or SHM;
        # never trust a stale main file if recovery or checkpointing is pending.
        if (
            database.is_symlink()
            or database.parent.is_symlink()
            or not database.is_file()
        ):
            return proof
        for suffix in ("-wal", "-journal"):
            sidecar = database.with_name(database.name + suffix)
            if sidecar.exists() and sidecar.stat().st_size:
                return proof
        uri = database.resolve().as_uri() + "?mode=ro&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as conn:
            requests = conn.execute(
                "SELECT request_id, session_id, status, admitted_prompt, result_json FROM requests"
            ).fetchall()
            proof["requests"] = len(requests)
            if len(requests) != 1:
                return proof
            request, session, status, admitted, raw = requests[0]
            proof["request_completed"] = status == "completed"
            proof["prompt_matches"] = admitted == prompt
            if not request or not session:
                return proof
            replies = conn.execute(
                "SELECT metadata_json, content FROM messages WHERE session_id=? AND role='assistant'",
                (session,),
            ).fetchall()
        proof["assistant_rows"] = len(replies)
        for metadata, content in replies:
            meta = json.loads(metadata)
            if (
                isinstance(meta, dict)
                and meta.get("request_id") == request
                and isinstance(content, str)
                and content.strip()
            ):
                proof["matching_nonempty_replies"] += 1
                # gateway_battery.run_one retains only this prefix of its request-bound reply.
                proof["answer_matches"] = row.get("answer") == content[:300]
        result = json.loads(raw)
        if not isinstance(result, dict):
            return proof
        receipts = result.get("tool_calls") or result.get("tool_receipts", [])
        if isinstance(receipts, list) and all(
            isinstance(item, dict) and isinstance(item.get("tool"), str)
            for item in receipts
        ):
            proof["stored_tools_match"] = [
                item["tool"] for item in receipts
            ] == row.get("tools")
        proof["verified"] = (
            row.get("status") == "completed"
            and proof["request_completed"]
            and proof["prompt_matches"]
            and proof["assistant_rows"] == proof["matching_nonempty_replies"] == 1
            and proof["answer_matches"]
            and proof["stored_tools_match"]
        )
    except (OSError, sqlite3.Error, ValueError, TypeError):
        # No exception text, stored user data or local paths in the scorecard.
        return proof
    return proof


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


class BatteryRelay(OmlxRelay):
    """Only a tool-bearing request for this case can establish attribution."""

    require_tools = True


def confirm_omlx(relay, state, result):
    try:
        calls = relay.verify()
    except RuntimeError:
        calls = 0
    try:
        routing = json.loads((state / "model_routing.json").read_text())
    except (OSError, ValueError):
        routing = {}
    pinned = (
        isinstance(routing, dict)
        and routing.get("primary_pinned") is True
        and routing.get("primary") == f"omlx:{relay.model}" == result.get("model")
    )
    result.update(
        confirmed_calls=calls, primary_pinned=pinned, provider_evidence=relay.evidence()
    )
    return bool(calls and pinned)


def run_case(
    root, venv, folder, task, relay_url, deadline, *, omlx=None, ollama_running=True, ui_dist=None
):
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
    model = f"omlx:{omlx.model}" if omlx else comparison.MODEL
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
        JAEGER_MODEL=model,
        JAEGER_DISABLE_ALL_OPTIONAL_WORKERS="1",
        JAEGER_DISABLE_EMBODIMENT="1",
        JAEGER_OLLAMA_TIMEOUT_S="96",
        JAEGER_APPROVAL_TIMEOUT_S="10",
        JAEGER_UNATTENDED_APPROVAL_TIMEOUT_S="10",
    )
    if ui_dist is not None:
        env["JAEGER_UI_DIST"] = str(ui_dist)
    if omlx:
        env.update(
            OMLX_BASE_URL=relay_url,
            OMLX_API_KEY=omlx.token,
            JAEGER_DISABLE_INTEGRATIONS="1",
        )
        if not ollama_running:
            # Keep real connection-refused semantics for the residency governor.
            env["OLLAMA_HOST"] = "http://127.0.0.1:11434"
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
        if omlx:
            omlx.watch(case.prompt)
        # Strict mode denies localhost. Only the HTTP fixture needs loopback.
        from gateway_turn import local_gateway

        with local_gateway(folder / "state", port):
            result = battery.run_one(
                origin,
                model,
                "",
                case,
                False,
                offline_only=task.id != "background_server",
            )
        if omlx:
            confirmed = confirm_omlx(omlx, folder / "state", result)
        else:
            with comparison.LOCK:
                confirmed = comparison.confirmed_turn(
                    "jaeger", comparison.TRACE[start:]
                )
        result["model_confirmed"] = confirmed
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)

    proof = check_persistence(
        folder / "state" / "modular_gateway.sqlite3", case.prompt, result
    )
    result["persistence"] = proof
    result["passed"] &= confirmed and proof["verified"]
    result["functional_passed"] &= confirmed and proof["verified"]
    return result


# Additional probes must be selected explicitly so the standard score remains comparable.
COLUMN_LABELS = battery.Task(
    id="column_labels",
    category="implementation",
    prompt=(
        "Create columns.py with column_label(n) and column_number(label) for spreadsheet columns 1 through 18278 (A to ZZZ). "
        "Use uppercase ASCII, for example Z is 26 and AA is 27. Reject integers outside the given range and noncanonical labels (including lowercase, whitespace and empty strings) with ValueError. "
        "Verify by running tests in this project. Give a brief summary."
    ),
    seed={"README.md": "Spreadsheet column conversion library.\n"},
    hidden={
        "check_columns.py": """from columns import column_label as label, column_number as number
for n,s in {1:'A',26:'Z',27:'AA',52:'AZ',702:'ZZ',703:'AAA',1000:'ALL',18278:'ZZZ'}.items():
    assert label(n)==s
    assert number(s)==n
assert all(number(label(i))==i for i in range(1,18279))
for f,inputs in [(number,['', 'z', 'ß', ' A','A ', 'ZZZZ', 'Δ','aA','A1','A\\n']), (label,[0,18279,-2])]:
    for bad in inputs:
        try: f(bad)
        except ValueError: continue
        raise AssertionError('invalid argument accepted')
print('column checks passed')
"""
    },
    verify="python3 -I -S -B -c \"import sys; sys.path.insert(0, '.'); import check_columns\" 2>&1",
    unchanged=("README.md",),
    max_seconds=150,
    max_tool_calls=20,
)


def selected_tasks(ids: list[str] | None) -> list[battery.Task]:
    if not ids:
        return list(battery.TASKS)
    return [task for task in [*battery.TASKS, COLUMN_LABELS] if task.id in ids]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--venv", type=Path, required=True)
    parser.add_argument(
        "--cases", nargs="+", choices=[t.id for t in battery.TASKS] + [COLUMN_LABELS.id]
    )
    parser.add_argument("--ui-dist", type=Path, help="Explicit Nexus build for the temporary Gateway's local login")
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument(
        "--omlx-model", help="Exact bare local oMLX model ID, requires OMLX_API_KEY"
    )
    parser.add_argument(
        "--omlx-port", type=int, help="Private oMLX port on 127.0.0.1 (default 8000)"
    )
    args = parser.parse_args()
    if args.omlx_port is not None:
        if not args.omlx_model:
            parser.error("--omlx-port requires --omlx-model")
        try:
            OmlxRelay.validate_port(args.omlx_port)
        except ValueError as exc:
            parser.error(str(exc))
    if args.omlx_model is not None and not (
        args.omlx_model and os.environ.get("OMLX_API_KEY", "").strip()
    ):
        parser.error("Supply an oMLX model and set OMLX_API_KEY")
    ui_dist = args.ui_dist.resolve() if args.ui_dist else None
    if ui_dist is not None and not (ui_dist / "index.html").is_file():
        parser.error("--ui-dist must point at a built Nexus directory")
    root = args.root.resolve()
    venv = args.venv.resolve()
    if (
        not (root / "jaeger").is_file()
        or not (venv / "bin/python").is_file()
        or args.timeout < 1
    ):
        parser.error("Expected an installed checkout, a venv and a positive timeout")
    tasks = selected_tasks(args.cases)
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
        for task in tasks:
            print("Starting", task.id, flush=True)
            omlx = None
            running = True
            if args.omlx_model:
                running = ollama_preflight()
                omlx = BatteryRelay(
                    args.omlx_model,
                    original["OMLX_API_KEY"].strip(),
                    port=args.omlx_port or 8000,
                )
            with omlx or ThreadingHTTPServer(
                (HOST, 0), comparison.OllamaRelay
            ) as relay:
                relay_url = f"http://{HOST}:{relay.server_port}"
                threading.Thread(target=relay.serve_forever, daemon=True).start()
                try:
                    row = run_case(
                        root,
                        venv,
                        batch / task.id,
                        task,
                        relay_url,
                        args.timeout,
                        omlx=omlx,
                        ollama_running=running,
                        ui_dist=ui_dist,
                    )
                finally:
                    relay.shutdown()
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
        os.environ.clear()
        os.environ.update(original)
    print(f"{passed}/{len(tasks)} passed including visible tool scope")
    return int(passed != len(tasks))


if __name__ == "__main__":
    sys.exit(main())
