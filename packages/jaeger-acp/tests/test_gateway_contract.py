"""Gateway HTTP contract tests for GatewayAcpBackend.

Covers the real Jaeger Gateway shapes: 201 nested session id, 202 run submit with
{"prompt": ...}, SSE from GET /v1/sessions/{id}/events with an after_seq cursor,
approval resolve via {"decision": ...}, and prompt cancel on an idle SSE stream.
The real-gateway test drives create_gateway_app in-process on an ephemeral port.
"""

from __future__ import annotations

import asyncio
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar

import pytest
from jaeger_acp import GatewayAcpBackend, JaegerAcpServer
from jaeger_acp.server_types import PermissionDecision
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
        approval = store.create_approval(sid, "shell", "Run tests?")
        event_hub.publish(sid, "approval.requested", {
            "approval_id": approval["approval_id"],
            "session_id": sid,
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
