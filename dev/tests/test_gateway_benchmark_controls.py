"""Use request-bound results and explicit privacy controls in installed tests."""

import json

import pytest

from dev.benchmark import installed_agent_comparison as comparison
from dev.benchmark import installed_gateway_battery as installed
from dev.scripts import gateway_turn as gateway


@pytest.mark.parametrize("offline", [True, False])
@pytest.mark.parametrize("saved", ["correct", "missing", "duplicate", "empty"])
def test_selects_only_the_completed_request(monkeypatch, tmp_path, offline, saved):
    submitted = {}

    def fake_call(_base, method, path, body=None, **kwargs):
        if path == "/v1/sessions":
            return {"session": {"session_id": "sid"}}
        if method == "POST" and path.endswith("/runs"):
            submitted.update(body)
            return {"ok": True, "request_id": submitted["request_id"]}
        assert method == "GET" and path.endswith("/messages?page=latest")
        rows = [
            {
                "role": "assistant",
                "metadata": {"request_id": submitted["request_id"]},
                "content": "  " if saved == "empty" else "correct",
            }
        ] * {"correct": 1, "empty": 1, "missing": 0, "duplicate": 2}[saved]
        rows.append(
            {
                "role": "assistant",
                "metadata": {"request_id": "other"},
                "content": "wrong",
            }
        )
        return {"messages": rows}

    def events(*_):
        yield "run.completed", {"request_id": submitted["request_id"]}

    monkeypatch.setattr(gateway, "call", fake_call)
    monkeypatch.setattr(gateway, "stream", events)
    result = gateway.run_turn("loopback", "read", str(tmp_path), offline_only=offline)
    if offline:
        assert submitted["client_controls"] == {"offline_only": True}
    else:
        assert "client_controls" not in submitted
    assert result["status"] == ("completed" if saved == "correct" else "unconfirmed")
    assert result["answer"] == ("correct" if saved == "correct" else "")


def test_resume_stays_restricted_even_without_offline_prompt(tmp_path, monkeypatch):
    calls = []

    def submit(*args, **kwargs):
        calls.append(kwargs)
        return {"session": "sid", "answer": "ok", "status": "completed"}

    monkeypatch.setattr(comparison, "run_turn", submit)
    monkeypatch.setattr(comparison, "call", lambda *_: {})
    comparison.run_jaeger("unused", "resume", "start", tmp_path / "project")
    assert [c.get("offline_only") for c in calls] == [True, True]


def test_only_the_managed_server_fixture_needs_loopback():
    from jaeger_gateway.client_controls import offline_scope

    tasks = installed.battery.TASKS
    scopes = {t.id: offline_scope(comparison.TOOL_PREAMBLE + t.prompt) for t in tasks}
    assert {k: v for k, v in scopes.items() if v != "offline"} == {
        "background_server": "loopback"
    }


@pytest.mark.asyncio
async def test_cleanup_recognizes_applied_steer_on_gateway_wire(tmp_path):
    """Use the actual resume serializer, request store, queue, and Stop endpoint."""
    import asyncio
    import threading

    from aiohttp.test_utils import TestServer
    from jaeger_gateway import (
        GatewayStore,
        RunCoordinator,
        SessionEventHub,
        create_gateway_app,
    )

    store = GatewayStore(tmp_path / "gateway.sqlite3")
    hub = SessionEventHub()
    ready = threading.Event()

    def execute(sid, _prompt, generation, _hub):
        mailbox = coordinator.get_active_mailbox(sid)
        assert coordinator.steer(
            sid, "narrow the task", existing_only=True, expected_generation=generation
        )["steered"]
        (correction,) = mailbox.drain()
        correction.acknowledge()
        ready.set()
        mailbox.abort_event.wait(4)
        return {"ok": True, "content": "late response"}

    sid = store.create_session(title="Cleanup")["session_id"]
    coordinator = RunCoordinator(store=store, hub=hub, executor=execute)
    try:
        app = create_gateway_app(store=store, coordinator=coordinator, hub=hub)
        async with TestServer(app) as server:
            rid, _ = coordinator.submit(sid, "inspect")
            assert await asyncio.to_thread(ready.wait, 2)
            assert await asyncio.to_thread(
                gateway.stop_timed_out,
                str(server.make_url("/")).rstrip("/"),
                sid,
                rid,
                {},
                2,
            )
            assert store.get_request(rid)["status"] == "interrupted"
    finally:
        coordinator.cancel_active(sid)
        coordinator.close()


@pytest.mark.parametrize(
    "mode",
    [
        "stalled",
        "queued",
        "promoted",
        "promoted_switched",
        "promotion_stalled",
        "dequeue_forbidden",
        "other_steer",
        "unmarked_parent",
        "conflicting_parent",
        "switched",
        "stale",
        "denied",
        "late",
        "unsettled",
        "old_snapshot",
        "wrong_receipt",
        "completed",
        "admission_slow",
        "approval_slow",
        "saved_slow",
    ],
)
def test_elapsed_deadline_fences_only_this_request(tmp_path, mode, monkeypatch):
    import asyncio
    import time

    from aiohttp import web

    promotion = mode in {"promoted", "promoted_switched", "promotion_stalled"}
    queued = promotion or mode in {"queued", "dequeue_forbidden"}
    state = {"calls": [], "status": "queued" if queued else "running"}
    base = "/v1/sessions/sid"

    async def trickle(request, body):
        response = web.StreamResponse(headers={"Content-Type": "application/json"})
        await response.prepare(request)
        try:
            for _ in range(50):
                await response.write(b" ")
                await asyncio.sleep(0.03)
            await response.write(json.dumps(body).encode())
        except ConnectionError:
            pass
        return response

    async def approve(request):
        state["calls"].append(("approve", request.match_info["approval_id"]))
        return await trickle(request, {"ok": True})

    async def submit(request):
        state["rid"] = (await request.json())["request_id"]
        if mode == "admission_slow":
            return await trickle(request, {"ok": True, "request_id": state["rid"]})
        return web.json_response({"ok": True, "request_id": state["rid"]}, status=202)

    async def stalled(request):
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        for name, data in [
            ("tool.started", {"tool": "read_file", "request_id": state["rid"]}),
            ("run.completed", {"request_id": "another"}),
            ("run.completed", {}),
            ("approval.request", {"approval_id": "another"}),
        ]:
            await response.write(
                f"event: {name}\ndata: {json.dumps(data)}\n\n".encode()
            )
        if mode == "approval_slow":
            frame = {
                "event": "approval.request",
                "data": {"approval_id": "own", "request_id": state["rid"]},
            }
            await response.write(f"data: {json.dumps(frame)}\n\n".encode())
            return response
        if mode in {"completed", "saved_slow"}:
            frame = {"event": "run.completed", "data": {"request_id": state["rid"]}}
            await response.write(f"data: {json.dumps(frame)}\r\n\r\n".encode())
            return response
        # Trickle an unterminated event past the deadline. Per-read socket
        # timeouts cannot stop a peer that keeps sending partial data.
        try:
            for _ in range(50):
                await response.write(b" ")
                await asyncio.sleep(0.03)
        except ConnectionError:
            pass
        return response

    async def get_run(request):
        assert request.match_info["rid"] == state["rid"]
        if mode == "late":
            state["status"] = "completed"
        if "reads_after_pop" in state:
            # The coordinator pops from memory before it persists "running".
            state["reads_after_pop"] += 1
            if state["reads_after_pop"] == 2 and mode != "promotion_stalled":
                state["status"] = "running"
        return web.json_response(
            {
                "ok": True,
                "request_id": "other" if mode == "wrong_receipt" else state["rid"],
                "session_id": "sid",
                "status": state["status"],
                "result": {"verdict": state["status"]},
            }
        )

    async def queue(request):
        return web.json_response(
            {
                "ok": True,
                "session_id": "sid",
                "active": True,
                "active_request_id": "another"
                if mode in {"queued", "switched", "promoted_switched"}
                else state["rid"],
                "queue": [{"request_id": state["rid"]}] if mode == "queued" else [],
            }
        )

    async def dequeue(request):
        state["calls"].append(("dequeue", request.match_info["rid"]))
        if promotion:
            state["reads_after_pop"] = 0
            raise web.HTTPNotFound()
        if mode == "dequeue_forbidden":
            state["status"] = "running"
            raise web.HTTPForbidden()
        state["status"] = "cancelled"
        return web.json_response({"ok": True, "cancelled": state["rid"]})

    async def ws(request):
        if mode == "denied":
            raise web.HTTPForbidden()
        sock = web.WebSocketResponse()
        await sock.prepare(request)
        await sock.send_json({"method": "event", "params": {"event": "gateway.ready"}})
        async for frame in sock:
            msg = frame.json()
            args = msg["params"]
            assert args["session_id"] == "sid"
            if msg["method"] == "session.resume":
                result = {
                    "handle": {
                        "session_id": "sid",
                        "execution_generation": 3,
                        "execution_state": "running",
                    },
                    "messages": [
                        {
                            "role": "user",
                            "request_id": "other"
                            if mode == "old_snapshot"
                            else state["rid"],
                        }
                    ],
                }
                if mode in {"other_steer", "unmarked_parent", "conflicting_parent"}:
                    result["messages"] = [
                        {
                            "role": "user",
                            "request_id": "other"
                            if mode == "conflicting_parent"
                            else None,
                            "metadata": {
                                "steered": mode != "unmarked_parent",
                                "parent_request_id": "other"
                                if mode == "other_steer"
                                else state["rid"],
                            },
                        }
                    ]
            else:
                state["calls"].append((msg["method"], args["execution_generation"]))
                if mode in {"stalled", "admission_slow", "approval_slow", "promoted"}:
                    state["status"] = "interrupted"
                result = {
                    "ok": mode != "stale",
                    "session_id": "sid",
                    "execution_generation": 4 if mode == "stale" else 3,
                }
            await sock.send_json({"jsonrpc": "2.0", "id": msg["id"], "result": result})
        return sock

    async def saved(request):
        if mode == "saved_slow":
            return await trickle(
                request,
                {
                    "messages": [
                        {
                            "role": "assistant",
                            "content": "late answer",
                            "metadata": {"request_id": state["rid"]},
                        }
                    ]
                },
            )
        return web.json_response(
            {
                "messages": [
                    {
                        "role": "assistant",
                        "content": "done",
                        "metadata": {"request_id": state["rid"]},
                    }
                ]
            }
        )

    async def create(request):
        return web.json_response({"session": {"session_id": "sid"}})

    async def scenario():
        app = web.Application()
        app.router.add_post("/v1/sessions", create)
        app.router.add_post(base + "/runs", submit)
        app.router.add_post("/v1/approvals/{approval_id}/resolve", approve)
        app.router.add_get(base + "/messages", saved)
        app.router.add_get(base + "/runs/{rid}", get_run)
        app.router.add_get(base + "/queue", queue)
        app.router.add_delete(base + "/queue/{rid}", dequeue)
        app.router.add_get(base + "/stream", stalled)
        app.router.add_get("/v1/rpc/ws", ws)
        runner = web.AppRunner(app)
        await runner.setup()
        try:
            await web.TCPSite(runner, "127.0.0.1", 0).start()
            url = f"http://127.0.0.1:{runner.addresses[0][1]}"
            began = time.monotonic()
            result = await asyncio.to_thread(
                gateway.run_turn,
                url,
                "inspect",
                str(tmp_path),
                timeout=0.18,
                auto_approve=True,
            )
            assert time.monotonic() - began < 1.2
            return result
        finally:
            await runner.cleanup()

    monkeypatch.setattr(gateway, "STOP_GRACE", 0.35, raising=False)
    result = asyncio.run(scenario())
    expected = {
        "queued": [("dequeue", state["rid"])],
        "promoted": [("dequeue", state["rid"]), ("prompt.stop", 3)],
        "promoted_switched": [("dequeue", state["rid"])],
        "promotion_stalled": [("dequeue", state["rid"])],
        "dequeue_forbidden": [("dequeue", state["rid"])],
        "approval_slow": [("approve", "own"), ("prompt.stop", 3)],
        "admission_slow": [("prompt.stop", 3)],
        "stalled": [("prompt.stop", 3)],
        "stale": [("prompt.stop", 3)],
        "unsettled": [("prompt.stop", 3)],
    }
    assert state["calls"] == expected.get(mode, [])
    if promotion:
        assert state["reads_after_pop"] >= 2
    assert result["approvals"] == int(mode == "approval_slow")
    if mode == "saved_slow":
        assert result["terminal"] == "run.completed"
        assert result["status"] == "timeout_unconfirmed" and not result["answer"]
        return
    if mode == "completed":
        assert result["status"] == "completed" and result["answer"] == "done"
        return
    assert result["status"] == (
        "timeout_cancelled"
        if mode in {"stalled", "queued", "promoted", "admission_slow", "approval_slow"}
        else "timeout_unconfirmed"
    )
    assert result["tools"] == ([] if mode == "admission_slow" else ["read_file"])
    assert result["terminal"] is None


@pytest.mark.parametrize("outcome", ["confirmed", "wrong_request", "wrong_call", "failed", "no_tests", "echo"])
def test_test_execution_receipt_matches_the_active_turn(tmp_path, monkeypatch, outcome):
    submitted = {}

    def request(_base, method, path, body=None, **kwargs):
        if path == "/v1/sessions":
            return {"session": {"session_id": "sid"}}
        if method == "POST":
            submitted.update(body)
            return {"ok": True, "request_id": submitted["request_id"]}
        return {"messages": [{"role": "assistant", "metadata": submitted, "content": "Tests passed."}]}

    def events(*_):
        rid = submitted["request_id"]
        cmd = "echo OK" if outcome == "echo" else "python3 -B -m unittest -q test_calc"
        yield "tool.started", {"tool": "shell", "request_id": rid, "call_id": "1", "arguments": {"command": cmd}}
        count = 0 if outcome == "no_tests" else 1
        yield "tool.completed", {
            "tool": "shell", "call_id": "2" if outcome == "wrong_call" else "1",
            "request_id": "other" if outcome == "wrong_request" else rid,
            "ok": outcome != "failed", "output": "-" * 70 + f"\nRan {count} test in 0.001s\n\nOK",
        }
        yield "run.completed", {"request_id": rid}

    monkeypatch.setattr(gateway, "call", request)
    monkeypatch.setattr(gateway, "stream", events)
    result = gateway.run_turn("fixture", "run the tests", str(tmp_path))
    assert result["test_run_confirmed"] is (outcome == "confirmed")


@pytest.mark.parametrize(("prefix", "confirmed"), [
    ("PYTHONDONTWRITEBYTECODE=1 ", True),
    ("PYTHONPATH=elsewhere ", False),
    ("PYTHONDONTWRITEBYTECODE=1 echo ok && ", False),
    ("PYTHONDONTWRITEBYTECODE=1 OTHER=value ", False),
])
def test_cache_free_environment_prefix_only(tmp_path, prefix, confirmed):
    args = {"command": prefix + "python3 -m unittest test_calc.py -v"}
    data = {"ok": True, "output": "-" * 70 + "\nRan 1 test in 0.001s\n\nOK"}
    assert gateway._confirmed_python_suite(args, data, tmp_path) is confirmed
