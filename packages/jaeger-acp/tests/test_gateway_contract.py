"""Gateway HTTP contract tests for GatewayAcpBackend.

Covers the real Jaeger Gateway shapes: 201 nested session id, 202 run submit with
{"prompt": ...}, SSE from GET /v1/sessions/{id}/events with an after_seq cursor,
approval resolve via {"decision": ...}, and prompt cancel on an idle SSE stream.
The real-gateway test drives create_gateway_app in-process on an ephemeral port.
"""

from __future__ import annotations

import asyncio
import http.client
import json
import queue
import socket
import sys
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar

import pytest
from jaeger_acp import GatewayAcpBackend, JaegerAcpServer
from jaeger_acp.server_types import PermissionDecision
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
from test_acp_server_conformance import _AcpTestHarness

REPO_PACKAGES = Path(__file__).resolve().parents[2]


class _IdleGatewayHandler(BaseHTTPRequestHandler):
    """Real-shaped gateway whose event stream stays idle after the run is queued."""

    protocol_version = "HTTP/1.1"
    cancels: ClassVar[list[str]] = []

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _json(self, status: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        if "once=1" in self.path:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        # Stay idle (no events, no keepalive) until the client disconnects.
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            time.sleep(0.1)
            try:
                self.wfile.write(b"")
                self.wfile.flush()
            except OSError:
                # The ACP client closed the idle stream; stop holding it open.
                return
        self.close_connection = True

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        if self.path == "/v1/sessions":
            self._json(201, {"ok": True, "session": {"session_id": "gw_idle"}})
            return
        if self.path == "/v1/sessions/gw_idle/runs":
            if not body.get("prompt"):
                self._json(400, {"ok": False, "error": "prompt is required"})
                return
            self._json(202, {"ok": True, "request_id": "req_idle", "status": "queued"})
            return
        if self.path == "/v1/sessions/gw_idle/cancel":
            type(self).cancels.append(self.path)
            self._json(200, {"ok": True})
            return
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()


def test_cancel_on_idle_gateway_stream_returns_promptly() -> None:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _IdleGatewayHandler)
    httpd.daemon_threads = True
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        async def _scenario() -> float:
            backend = GatewayAcpBackend(gateway_url=f"http://127.0.0.1:{port}")
            server = JaegerAcpServer(backend=backend)
            async with _AcpTestHarness(server) as h:
                await h.call("initialize", {"protocolVersion": 1})
                s_resp, _ = await h.call("session/new", {"cwd": "/tmp", "mcpServers": []})
                sid = s_resp["result"]["sessionId"]
                req_id = await h.send_request(
                    "session/prompt",
                    {"sessionId": sid, "prompt": [{"type": "text", "text": "wait"}]},
                )
                await asyncio.sleep(0.6)
                started = time.monotonic()
                await h.send_notification("session/cancel", {"sessionId": sid})
                while True:
                    msg = await h.recv_json(timeout=5.0)
                    if msg.get("id") == req_id:
                        assert msg["result"]["stopReason"] == "cancelled"
                        return time.monotonic() - started

        elapsed = asyncio.run(_scenario())
        print(f"idle-stream cancel latency: {elapsed:.3f}s")
        assert elapsed < 2.0, f"cancel took {elapsed:.3f}s"
        assert _IdleGatewayHandler.cancels == ["/v1/sessions/gw_idle/cancel"]
    finally:
        httpd.shutdown()
        httpd.server_close()


def _approval_body(decision: PermissionDecision) -> dict[str, Any]:
    captured: list[dict[str, Any]] = []
    backend = GatewayAcpBackend(gateway_url="http://127.0.0.1:9")

    def _fake_post(path: str, body: dict[str, Any]) -> dict[str, Any]:
        captured.append(body)
        return {"ok": True}

    backend._post_json_sync = _fake_post  # type: ignore[method-assign]
    asyncio.run(backend._resolve_approval("apr_x", decision))
    return captured[0]


def test_approval_decision_payload_mapping() -> None:
    assert _approval_body(PermissionDecision(allowed=True, kind="allow_once")) == {"decision": "allow"}
    assert _approval_body(PermissionDecision(allowed=True, kind="allow_always")) == {
        "decision": "allow_always",
        "always": True,
    }
    assert _approval_body(PermissionDecision(allowed=False, kind="reject_once")) == {"decision": "deny"}
    assert _approval_body(PermissionDecision(allowed=False, cancelled=True)) == {"decision": "deny"}


def _clone_gateway_modules() -> Any:
    for src in sorted(REPO_PACKAGES.glob("*/src")):
        if str(src) not in sys.path:
            sys.path.insert(0, str(src))
    gw = pytest.importorskip("jaeger_gateway")
    gw_file = Path(gw.__file__).resolve()
    assert REPO_PACKAGES in gw_file.parents, f"jaeger_gateway loaded outside clone: {gw_file}"
    return gw


def test_real_gateway_app_contract(tmp_path: Path) -> None:
    gw = _clone_gateway_modules()
    from aiohttp import web

    store = gw.GatewayStore(tmp_path / "gateway.sqlite3")
    hub = gw.SessionEventHub()
    executed: list[str] = []
    release = threading.Event()

    def execute(sid: str, prompt: str, _generation: Any, event_hub: Any) -> dict[str, Any]:
        executed.append(prompt)
        if prompt == "hold":
            release.wait(10)
            return {"ok": True, "content": "held"}
        approval = store.create_approval(
            sid,
            "shell",
            "Run tests?",
            execution_generation=int(_generation or 1),
        )
        event_hub.publish(sid, "approval.requested", {
            "approval_id": approval["approval_id"],
            "session_id": sid,
            "execution_generation": approval["execution_generation"],
            "tool_name": "shell",
            "prompt": "Run tests?",
        })
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            row = store.get_approval(approval["approval_id"])
            if row is not None and row["status"] != "pending":
                break
            time.sleep(0.05)
        row = store.get_approval(approval["approval_id"]) or {}
        event_hub.publish(sid, "text.delta", {"delta": f"approval={row.get('status')}"})
        return {"ok": True, "content": "done"}

    coordinator = gw.RunCoordinator(store=store, hub=hub, executor=execute)
    app = gw.create_gateway_app(store=store, coordinator=coordinator, hub=hub)

    async def _serve() -> tuple[web.AppRunner, int]:
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
        return runner, int(port)

    loop = asyncio.new_event_loop()
    loop_thread = threading.Thread(target=loop.run_forever, daemon=True)
    loop_thread.start()
    runner, port = asyncio.run_coroutine_threadsafe(_serve(), loop).result(timeout=20)
    print(f"real gateway app: {Path(gw.__file__).resolve()} on 127.0.0.1:{port}")
    try:
        async def _scenario() -> None:
            backend = GatewayAcpBackend(gateway_url=f"http://127.0.0.1:{port}")
            server = JaegerAcpServer(backend=backend)

            async def _approve(method: str, params: dict[str, Any]) -> dict[str, Any]:
                assert method == "session/request_permission"
                return {"outcome": {"outcome": "selected", "optionId": "allow_once"}}

            async with _AcpTestHarness(server) as h:
                await h.call("initialize", {"protocolVersion": 1})
                s_resp, _ = await h.call("session/new", {"cwd": str(tmp_path), "mcpServers": []})
                sid = s_resp["result"]["sessionId"]
                p_resp, notes = await h.call(
                    "session/prompt",
                    {"sessionId": sid, "prompt": [{"type": "text", "text": "please run tests"}]},
                    on_agent_request=_approve,
                )
                assert "error" not in p_resp, p_resp
                assert p_resp["result"]["stopReason"] == "end_turn"
                texts = [
                    n["params"]["update"]["content"]["text"]
                    for n in notes
                    if n["params"]["update"]["sessionUpdate"] == "agent_message_chunk"
                ]
                assert "approval=approved" in texts, texts
                assert executed == ["please run tests"]

                # Idle run: cancel must return promptly even though no events arrive.
                req_id = await h.send_request(
                    "session/prompt",
                    {"sessionId": sid, "prompt": [{"type": "text", "text": "hold"}]},
                )
                await asyncio.sleep(0.6)
                started = time.monotonic()
                await h.send_notification("session/cancel", {"sessionId": sid})
                while True:
                    msg = await h.recv_json(timeout=5.0)
                    if msg.get("id") == req_id:
                        assert msg["result"]["stopReason"] == "cancelled"
                        break
                elapsed = time.monotonic() - started
                print(f"real gateway idle cancel latency: {elapsed:.3f}s")
                assert elapsed < 2.0

        asyncio.run(_scenario())
    finally:
        release.set()
        asyncio.run_coroutine_threadsafe(runner.cleanup(), loop).result(timeout=20)
        loop.call_soon_threadsafe(loop.stop)
        loop_thread.join(timeout=5)
        coordinator.close()


class _ConcurrentGateway:
    """Per-session SSE gateway for checking that concurrent prompts are isolated."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.queues: dict[str, queue.Queue[tuple[str, dict[str, Any]] | None]] = {}
        self.stops: dict[str, threading.Event] = {}
        self.cancelled: list[str] = []


def _make_concurrent_handler(state: _ConcurrentGateway) -> type[BaseHTTPRequestHandler]:
    class _Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _json(self, status: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _chunk(self, sid: str, seq: int, event: str, payload: dict[str, Any]) -> None:
            data = json.dumps({**payload, "request_id": f"req_{sid}"})
            frame = f"id: {seq}\nevent: {event}\ndata: {data}\n\n".encode()
            self.wfile.write(f"{len(frame):X}\r\n".encode() + frame + b"\r\n")
            self.wfile.flush()

        def do_GET(self) -> None:
            sid = self.path.split("/")[3]
            if "once=1" in self.path:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            events = state.queues[sid]
            seq = 0
            try:
                while not state.stops[sid].is_set():
                    try:
                        item = events.get(timeout=0.1)
                    except queue.Empty:
                        continue
                    if item is None:
                        return
                    seq += 1
                    self._chunk(sid, seq, item[0], item[1])
                    if item[0] == "run.completed":
                        return
            except OSError:
                # The ACP client interrupted this session's stream.
                return
            finally:
                self.close_connection = True

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            if self.path == "/v1/sessions":
                with state.lock:
                    sid = f"gw_{len(state.queues) + 1}"
                    state.queues[sid] = queue.Queue()
                    state.stops[sid] = threading.Event()
                self._json(201, {"ok": True, "session": {"session_id": sid}})
                return
            parts = self.path.split("/")
            sid = parts[3]
            if len(parts) == 5 and parts[4] == "runs" and body.get("prompt"):
                state.queues[sid].put(("text.delta", {"delta": f"{sid} start"}))
                self._json(202, {"ok": True, "request_id": f"req_{sid}", "status": "queued"})
                return
            if len(parts) == 5 and parts[4] == "cancel":
                with state.lock:
                    state.cancelled.append(sid)
                self._json(200, {"ok": True})
                return
            self._json(404, {"ok": False})

    return _Handler


@pytest.mark.parametrize("finish_a", ["complete", "cancel"])
def test_concurrent_sessions_have_isolated_streams(finish_a: str) -> None:
    state = _ConcurrentGateway()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _make_concurrent_handler(state))
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    port = httpd.server_address[1]

    async def _scenario() -> None:
        server = JaegerAcpServer(backend=GatewayAcpBackend(gateway_url=f"http://127.0.0.1:{port}"))
        async with _AcpTestHarness(server) as h:
            await h.call("initialize", {"protocolVersion": 1})
            sessions: list[str] = []
            for _ in range(2):
                created, _ = await h.call("session/new", {"cwd": "/tmp", "mcpServers": []})
                sessions.append(created["result"]["sessionId"])
            a, b = sessions
            sid_extra: dict[int, dict[str, Any]] = {}
            texts: dict[str, list[str]] = {a: [], b: []}

            async def _until(predicate: Callable[[], bool]) -> None:
                deadline = time.monotonic() + 5.0
                while not predicate():
                    msg = await h.recv_json(timeout=max(0.01, deadline - time.monotonic()))
                    if msg.get("method") == "session/update":
                        update = msg["params"]["update"]
                        if update["sessionUpdate"] == "agent_message_chunk":
                            texts[msg["params"]["sessionId"]].append(update["content"]["text"])
                    elif "id" in msg:
                        sid_extra[msg["id"]] = msg

            req_a = await h.send_request(
                "session/prompt", {"sessionId": a, "prompt": [{"type": "text", "text": "a"}]}
            )
            await _until(lambda: texts[a] == ["gw_1 start"])
            req_b = await h.send_request(
                "session/prompt", {"sessionId": b, "prompt": [{"type": "text", "text": "b"}]}
            )
            await _until(lambda: texts[b] == ["gw_2 start"])

            started = time.monotonic()
            if finish_a == "complete":
                state.queues["gw_1"].put(("run.completed", {}))
            else:
                await h.send_notification("session/cancel", {"sessionId": a})
            await _until(lambda: req_a in sid_extra)
            elapsed = time.monotonic() - started
            assert "error" not in sid_extra[req_a], sid_extra[req_a]
            expected_a = "end_turn" if finish_a == "complete" else "cancelled"
            assert sid_extra[req_a]["result"]["stopReason"] == expected_a
            assert elapsed < 2.0

            # B must still be streaming after A's cleanup, and receive all later events.
            await asyncio.sleep(0.2)
            assert req_b not in sid_extra
            state.queues["gw_2"].put(("text.delta", {"delta": "gw_2 middle"}))
            state.queues["gw_2"].put(("text.delta", {"delta": "gw_2 end"}))
            state.queues["gw_2"].put(("run.completed", {}))
            await _until(lambda: req_b in sid_extra)
            assert "error" not in sid_extra[req_b], sid_extra[req_b]
            assert sid_extra[req_b]["result"]["stopReason"] == "end_turn"
            assert texts[a] == ["gw_1 start"]
            assert texts[b] == ["gw_2 start", "gw_2 middle", "gw_2 end"]
            assert state.cancelled == ([] if finish_a == "complete" else ["gw_1"])

    try:
        asyncio.run(_scenario())
    finally:
        for stop in state.stops.values():
            stop.set()
        httpd.shutdown()
        httpd.server_close()


def test_prompt_stream_interrupt_is_idempotent() -> None:
    from jaeger_acp.server_backend import _PromptStream

    left, right = socket.socketpair()
    other_left, other_right = socket.socketpair()
    try:
        first = _PromptStream()
        second = _PromptStream()
        first_conn = http.client.HTTPConnection("127.0.0.1")
        second_conn = http.client.HTTPConnection("127.0.0.1")
        first_conn.sock = left
        second_conn.sock = other_left
        assert first.attach(first_conn)
        assert second.attach(second_conn)
        first.remember_socket()
        second.remember_socket()
        first.interrupt()
        first.interrupt()
        first.release(first_conn)
        first.interrupt()
        assert not first.attach(first_conn)
        other_right.sendall(b"still open")
        assert other_left.recv(32) == b"still open"
        second.release(second_conn)
    finally:
        for sock in (left, right, other_left, other_right):
            sock.close()
