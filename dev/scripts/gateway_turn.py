#!/usr/bin/env python3
"""Drive one real turn through a Jaeger Gateway exactly as the IDE does, and report it.

    "$HOME/.jaeger/venv/bin/python" -B dev/scripts/gateway_turn.py --gateway http://127.0.0.1:18810 --workspace /tmp/work "fix the tests"

Use the installed Python environment for this driver and benchmarks importing
it, as they use the Gateway's aiohttp dependency. The elapsed turn deadline
covers admission through saved reply verification. Only an unfinished request
can enter a separate bounded stop check.

Creates a session, admits the turn, follows the SSE stream to a terminal event and
prints the ordered tool activity, plans, and final answer. ``--auto-approve`` answers
tool approvals — use it only against a scratch Gateway, never a live one.
"""
from __future__ import annotations

import argparse
import asyncio
import io
import json
import math
import os
import sys
import time
import urllib.error
import uuid
from contextlib import contextmanager, suppress
from contextvars import ContextVar

import aiohttp

if __package__:
    from .gateway_turn_timeout import stop_timed_out
else:
    from gateway_turn_timeout import stop_timed_out

STOP_GRACE = 3.0
_DEADLINE_ERRORS = (TimeoutError, asyncio.TimeoutError)  # CLI may use pre-3.11 Python.


_LOCAL_AUTH: ContextVar[tuple[str, dict[str, str]] | None] = ContextVar("gateway_local_auth", default=None)


@contextmanager
def local_gateway(state, port: int):
    """Keep the isolated client credential out of subprocess environments and other origins."""
    from jaeger_gateway.web_login import local_client_headers

    headers = local_client_headers(state, port)
    if not headers:
        raise RuntimeError("The temporary Gateway did not issue a matching local client credential.")
    token = _LOCAL_AUTH.set((f"http://127.0.0.1:{port}", headers))
    try:
        yield
    finally:
        _LOCAL_AUTH.reset(token)


def _auth(base):
    bound = _LOCAL_AUTH.get()
    if bound is not None:
        if base != bound[0]:
            raise ValueError("Unexpected Gateway origin")
        return dict(bound[1])
    token = (os.environ.get("JAEGER_GATEWAY_TOKEN") or os.environ.get("JAEGER_CALLER_TOKEN") or "").strip()
    return {"Authorization": f"Bearer {token}"} if token else {}


def call(base, method, path, body=None, timeout=30):
    """Apply one elapsed timeout across connection, headers and the entire JSON body."""
    async def request():
        headers = {"Content-Type": "application/json", "Accept": "application/json", **_auth(base)}
        async with aiohttp.ClientSession(headers=headers, timeout=aiohttp.ClientTimeout(total=None)) as client, client.request(
            method, base + path, json=body, allow_redirects=False,
        ) as response:
            payload = await response.read()
            if not 200 <= response.status < 300:
                raise urllib.error.HTTPError(base + path, response.status, response.reason,
                                             response.headers, io.BytesIO(payload))
            return json.loads(payload or b"null")

    try:
        return asyncio.run(asyncio.wait_for(request(), timeout))
    except aiohttp.ClientError as exc:
        raise urllib.error.URLError(exc) from exc


async def _events(base, session_id):
    url = f"{base}/v1/sessions/{session_id}/stream?last_event_id=0"
    headers = {"Accept": "text/event-stream", **_auth(base)}
    options = {"headers": headers, "timeout": aiohttp.ClientTimeout(total=None), "read_bufsize": 1024 * 1024}
    async with aiohttp.ClientSession(**options) as client, client.get(url, allow_redirects=False) as resp:
        resp.raise_for_status()
        name, data = "message", []
        async for raw in resp.content:
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            if not line:
                if data:
                    yield name, json.loads("\n".join(data))
                name, data = "message", []
            elif line.startswith("event:"):
                name = line[6:].strip()
            elif line.startswith("data:"):
                data.append(line[5:].lstrip())


def stream(base, session_id, deadline):
    # A socket inactivity timeout alone never fires on trickled partial lines.
    events = _events(base, session_id)
    loop = asyncio.new_event_loop()
    try:
        with suppress(StopAsyncIteration):
            while True:
                remaining = deadline - time.monotonic()
                yield loop.run_until_complete(asyncio.wait_for(events.__anext__(), remaining))
    finally:
        loop.run_until_complete(events.aclose())
        loop.close()


def _confirmed_python_suite(arguments, data, workspace):
    """Only report direct, successful suite executions. Keep command output private."""
    import re
    from pathlib import Path

    from jaeger_contracts import ToolResult
    from jaeger_loop.verification_commands import test_command_key, unittest_ran

    if not isinstance(arguments, dict) or data.get("ok") is not True or data.get("unconfirmed"):
        return False
    key = test_command_key("shell", arguments, Path(workspace))
    if not key:
        return False
    output = str(data.get("output") or "")
    if "unittest" in key:
        return unittest_ran(ToolResult("shell", True, output=output))
    if "pytest" in key or Path(key[1]).name == "pytest":
        return bool(re.search(r"\b[1-9]\d* passed\b", output))
    return False


def run_turn(gateway, prompt, workspace, *, session="", model="", provider="", timeout=600,
             auto_approve=False, offline_only=False):
    """One admitted turn, followed to its terminal event. Returns the summary dict."""
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Expected a positive, finite turn timeout")
    if session:
        sid = session
        try:
            call(gateway, "GET", f"/v1/sessions/{sid}/messages")
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
            created = call(gateway, "POST", "/v1/sessions",
                           {"title": "gateway_turn", "workspace": workspace, "metadata": {"source": "ide"}})
            sid = str(created["session"]["session_id"])
    else:
        created = call(gateway, "POST", "/v1/sessions",
                       {"title": "gateway_turn", "workspace": workspace, "metadata": {"source": "ide"}})
        sid = str(created["session"]["session_id"])
    if model:
        call(gateway, "POST", "/v1/models/select", {"model": model})
    rid = uuid.uuid4().hex
    body = {"prompt": prompt, "request_id": rid}
    if offline_only:
        body["client_controls"] = {"offline_only": True}
    started = time.monotonic()
    deadline = started + timeout
    tools, plans, terminal, approvals, answer = [], [], None, 0, ""
    shell_calls = {}
    test_run_confirmed = False

    def within_turn(method, path, payload=None):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        response = call(gateway, method, path, payload, timeout=remaining)
        if time.monotonic() >= deadline:
            raise TimeoutError
        return response

    try:
        receipt = within_turn("POST", f"/v1/sessions/{sid}/runs", body)
        if receipt.get("request_id") != rid or receipt.get("ok") is not True:
            raise RuntimeError("Gateway did not acknowledge this request")
        for name, frame in stream(gateway, sid, deadline):
            if time.monotonic() >= deadline:
                raise TimeoutError
            # An SSE frame is an envelope: {event_id, event, data: {...payload...}}.
            data = frame.get("data") if isinstance(frame.get("data"), dict) else frame
            name = frame.get("event") or name
            if data.get("request_id") != rid:
                continue
            call_id = data.get("call_id")
            if name == "tool.started":
                tools.append(data.get("tool"))
                if data.get("tool") == "shell" and isinstance(call_id, str) and call_id:
                    shell_calls[call_id] = data.get("arguments")
            elif name in ("tool.completed", "tool.failed") and isinstance(call_id, str):
                args = shell_calls.pop(call_id, None)
                if name == "tool.completed" and data.get("tool") == "shell" and args:
                    test_run_confirmed |= _confirmed_python_suite(args, data, workspace)
            elif name == "turn.plan":
                plans.append([(s["status"][0], s["step"]) for s in data["plan"]])
            elif name in ("approval.request", "approval.requested"):
                approvals += 1
                if auto_approve:
                    within_turn("POST", f"/v1/approvals/{data['approval_id']}/resolve",
                                {"decision": "approve"})
            elif name in ("run.completed", "run.failed", "run.cancelled", "turn.finish", "turn.failed", "turn.cancelled"):
                terminal = name
                answer = str(data.get("text") or data.get("error") or "")
                break
        status = "failed"
        if terminal in ("run.completed", "turn.finish"):
            # Another queued turn may have finished before this GET.
            messages = within_turn("GET", f"/v1/sessions/{sid}/messages?page=latest").get("messages", [])
            matches = [m for m in messages if m.get("role") == "assistant"
                       and (m.get("metadata") or {}).get("request_id") == rid]
            answer = (matches[0].get("content") or "") if len(matches) == 1 else ""
            status = "completed" if isinstance(answer, str) and answer.strip() else "unconfirmed"
            if status != "completed":
                answer = ""
    except _DEADLINE_ERRORS:
        # Once a terminal event arrived, only the saved reply is unconfirmed.
        confirmed = terminal is None and stop_timed_out(gateway, sid, rid, _auth(gateway), STOP_GRACE)
        status = "timeout_cancelled" if confirmed else "timeout_unconfirmed"
        answer = ""
    return {"session": sid, "request": rid, "terminal": terminal, "status": status,
            "seconds": round(time.monotonic() - started, 1), "tools": tools, "plans": plans,
            "approvals": approvals, "answer": answer[:1500], "test_run_confirmed": test_run_confirmed}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("prompt")
    ap.add_argument("--gateway", default="http://127.0.0.1:18810")
    ap.add_argument("--workspace", required=True)
    ap.add_argument("--session", default="", help="reuse an existing session id for multi-turn")
    ap.add_argument("--model", default="")
    ap.add_argument("--provider", default="")
    ap.add_argument("--timeout", type=float, default=600, help="Turn deadline in seconds, plus up to 3 seconds to verify request-specific cancellation")
    ap.add_argument("--auto-approve", action="store_true")
    ap.add_argument("--offline-only", action="store_true", help="Require local inference and offline sandboxed tools")
    ap.add_argument("--json", action="store_true", help="print one JSON summary line")
    args = ap.parse_args()
    summary = run_turn(args.gateway, args.prompt, args.workspace, session=args.session,
                       model=args.model, provider=args.provider, timeout=args.timeout,
                       auto_approve=args.auto_approve, offline_only=args.offline_only)
    print(json.dumps(summary) if args.json else json.dumps(summary, indent=2))
    return 0 if summary["status"] == "completed" else 1


if __name__ == "__main__":
    sys.exit(main())
