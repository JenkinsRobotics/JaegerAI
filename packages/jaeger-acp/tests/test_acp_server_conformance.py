"""ACP v1 spec conformance tests validated against the official Apache-2.0 JSON Schema.

The vendored schema fixture (tests/fixtures/acp_v1_schema.json) is from
https://github.com/agentclientprotocol/agent-client-protocol (Apache-2.0).
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Self

import jaeger_acp
import jsonschema
from jaeger_acp import (
    ACP_PROTOCOL_VERSION,
    AcpSessionStore,
    GatewayAcpBackend,
    JaegerAcpServer,
    PromptContext,
)
from jaeger_acp.server_types import (
    AUTH_REQUIRED,
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    RESOURCE_NOT_FOUND,
    agent_message_chunk,
    agent_thought_chunk,
    diff_tool_content,
    plan_event,
    tool_call_event,
    tool_call_update_event,
    tool_location,
)

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
SCHEMA_PATH = FIXTURES_DIR / "acp_v1_schema.json"
ACP_SCHEMA: dict[str, Any] = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def validate_def(def_name: str, payload: dict[str, Any]) -> None:
    """Validate a payload against a named definition in the official ACP v1 JSON Schema."""
    wrapper = {
        "$schema": ACP_SCHEMA.get("$schema", "http://json-schema.org/draft-07/schema#"),
        "$defs": ACP_SCHEMA["$defs"],
        "$ref": f"#/$defs/{def_name}",
    }
    validator_cls = jsonschema.validators.validator_for(wrapper)
    validator = validator_cls(wrapper)
    errors = sorted(validator.iter_errors(payload), key=lambda e: list(e.path))
    if errors:
        msgs = "; ".join(f"{list(e.path)}: {e.message}" for e in errors[:5])
        raise AssertionError(f"ACP schema validation failed for {def_name}: {msgs}")


class _MemoryWriter:
    """Minimal asyncio.StreamWriter-compatible sink writing into a peer StreamReader."""

    def __init__(self, peer_reader: asyncio.StreamReader) -> None:
        self._peer = peer_reader
        self._closed = False

    def write(self, data: bytes) -> None:
        if not self._closed:
            self._peer.feed_data(data)

    async def drain(self) -> None:
        await asyncio.sleep(0)

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._peer.feed_eof()


class _AcpTestHarness:
    """Drives JaegerAcpServer over real in-process NDJSON asyncio streams."""

    def __init__(self, server: JaegerAcpServer) -> None:
        self.server = server
        self.c2s = asyncio.StreamReader()
        self.s2c = asyncio.StreamReader()
        self._server_writer = _MemoryWriter(self.s2c)
        self._client_writer = _MemoryWriter(self.c2s)
        self._next_id = 1
        self._task: asyncio.Task[None] | None = None

    async def __aenter__(self) -> Self:
        self._task = asyncio.create_task(
            self.server.serve_streams(self.c2s, self._server_writer)  # type: ignore[arg-type]
        )
        return self

    async def __aexit__(self, *_: object) -> None:
        self._client_writer.close()
        if self._task is not None:
            await asyncio.wait_for(self._task, timeout=5.0)

    async def send_raw(self, raw_line: str) -> None:
        self._client_writer.write((raw_line + "\n").encode("utf-8"))
        await self._client_writer.drain()

    async def send_json(self, payload: dict[str, Any]) -> None:
        await self.send_raw(json.dumps(payload, separators=(",", ":")))

    async def send_request(self, method: str, params: dict[str, Any]) -> int:
        req_id = self._next_id
        self._next_id += 1
        await self.send_json({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
        return req_id

    async def send_notification(self, method: str, params: dict[str, Any]) -> None:
        await self.send_json({"jsonrpc": "2.0", "method": method, "params": params})

    async def recv_json(self, timeout: float = 5.0) -> dict[str, Any]:
        line = await asyncio.wait_for(self.s2c.readline(), timeout=timeout)
        assert line, "Unexpected EOF from ACP server"
        return json.loads(line.decode("utf-8"))

    async def call(
        self,
        method: str,
        params: dict[str, Any],
        *,
        on_agent_request: Any = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        req_id = await self.send_request(method, params)
        notifications: list[dict[str, Any]] = []
        while True:
            msg = await self.recv_json()
            if "method" in msg and "id" not in msg:
                notifications.append(msg)
                continue
            if "method" in msg and "id" in msg:
                assert on_agent_request is not None, f"Unexpected agent request: {msg['method']}"
                result = await on_agent_request(msg["method"], msg.get("params", {}))
                await self.send_json({"jsonrpc": "2.0", "id": msg["id"], "result": result})
                continue
            if msg.get("id") == req_id:
                return msg, notifications


class _FakeStreamingBackend:
    """Deterministic backend exercising streaming chunks, plan, diffs, permissions, fs, cancel."""

    def __init__(self, mode: str = "full") -> None:
        self.mode = mode
        self.permission_decisions: list[Any] = []
        self.fs_read_result: str | None = None

    async def run_prompt(self, ctx: PromptContext) -> str:
        if self.mode == "cancel_wait":
            await ctx.emit_update(agent_thought_chunk("Starting long task..."))
            try:
                await asyncio.wait_for(ctx.cancel_event.wait(), timeout=5.0)
            except TimeoutError:
                return "end_turn"
            return "cancelled"

        if self.mode == "permission_flow":
            tc = {
                "toolCallId": "tc_perm_1",
                "title": "Run pytest",
                "kind": "execute",
                "status": "pending",
            }
            decision = await ctx.request_permission(tc, None)
            self.permission_decisions.append(decision)
            if decision.cancelled:
                return "cancelled"
            if decision.allowed:
                await ctx.emit_update(agent_message_chunk("Permission granted."))
                return "end_turn"
            await ctx.emit_update(agent_message_chunk("Permission rejected."))
            return "refusal"

        if self.mode == "fs_flow":
            self.fs_read_result = await ctx.read_client_file("/tmp/demo.py", 1, 20)
            await ctx.write_client_file("/tmp/demo.py", self.fs_read_result + "\n# edited\n")
            await ctx.emit_update(agent_message_chunk("Updated file via client fs."))
            return "end_turn"

        await ctx.emit_update(agent_thought_chunk("Inspecting workspace..."))
        await ctx.emit_update(
            plan_event([
                {"content": "Inspect module", "priority": "high", "status": "completed"},
                {"content": "Apply diff", "priority": "medium", "status": "in_progress"},
            ])
        )
        await ctx.emit_update(
            tool_call_event(
                "tc_edit_1",
                "Edit app.py",
                kind="edit",
                status="in_progress",
                locations=[tool_location("/tmp/workspace/app.py", 12)],
                raw_input={"path": "/tmp/workspace/app.py"},
            )
        )
        await ctx.emit_update(
            tool_call_update_event(
                "tc_edit_1",
                status="completed",
                content=[
                    diff_tool_content(
                        "/tmp/workspace/app.py",
                        "print('hello jaeger')\n",
                        "print('hello')\n",
                    )
                ],
            )
        )
        await ctx.emit_update(agent_message_chunk("Applied edit to app.py."))
        return "end_turn"


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


def test_initialize_negotiation_and_schema() -> None:
    async def _scenario() -> None:
        server = JaegerAcpServer(backend=_FakeStreamingBackend())
        async with _AcpTestHarness(server) as h:
            init_params = {
                "protocolVersion": 2,
                "clientCapabilities": {"fs": {"readTextFile": True, "writeTextFile": True}},
                "clientInfo": {"name": "zed-test", "version": "1.0.0"},
            }
            validate_def("InitializeRequest", init_params)
            resp, _ = await h.call("initialize", init_params)
            assert "result" in resp
            validate_def("InitializeResponse", resp["result"])
            assert resp["result"]["protocolVersion"] == ACP_PROTOCOL_VERSION
            assert resp["result"]["agentCapabilities"]["loadSession"] is True
            assert resp["result"]["agentInfo"]["name"] == "jaeger-acp"

            bad_resp, _ = await h.call("initialize", {"protocolVersion": "1"})
            assert bad_resp["error"]["code"] == INVALID_PARAMS
            validate_def("Error", bad_resp["error"])

    _run(_scenario())


def test_authenticate_gate_and_schema() -> None:
    async def _scenario() -> None:
        auth_methods = [
            {
                "type": "agent",
                "id": "local_token",
                "name": "Local Gateway Token",
                "description": "Authenticate with local Jaeger gateway.",
            }
        ]
        server = JaegerAcpServer(
            backend=_FakeStreamingBackend(),
            auth_methods=auth_methods,
            require_auth=True,
        )
        async with _AcpTestHarness(server) as h:
            init_resp, _ = await h.call("initialize", {"protocolVersion": 1})
            validate_def("InitializeResponse", init_resp["result"])
            assert init_resp["result"]["authMethods"][0]["id"] == "local_token"

            blocked, _ = await h.call("session/new", {"cwd": "/tmp", "mcpServers": []})
            assert blocked["error"]["code"] == AUTH_REQUIRED

            bad_auth, _ = await h.call("authenticate", {"methodId": "nope"})
            assert bad_auth["error"]["code"] == INVALID_PARAMS

            auth_params = {"methodId": "local_token"}
            validate_def("AuthenticateRequest", auth_params)
            auth_resp, _ = await h.call("authenticate", auth_params)
            validate_def("AuthenticateResponse", auth_resp["result"])

            ok_session, _ = await h.call("session/new", {"cwd": "/tmp", "mcpServers": []})
            validate_def("NewSessionResponse", ok_session["result"])

    _run(_scenario())


def test_prompt_streaming_tool_diff_plan_and_mode() -> None:
    async def _scenario() -> None:
        server = JaegerAcpServer(backend=_FakeStreamingBackend("full"))
        async with _AcpTestHarness(server) as h:
            await h.call("initialize", {"protocolVersion": 1})
            new_params = {"cwd": "/tmp/workspace", "mcpServers": []}
            validate_def("NewSessionRequest", new_params)
            new_resp, _ = await h.call("session/new", new_params)
            validate_def("NewSessionResponse", new_resp["result"])
            sid = new_resp["result"]["sessionId"]

            mode_params = {"sessionId": sid, "modeId": "code"}
            validate_def("SetSessionModeRequest", mode_params)
            mode_resp, mode_notes = await h.call("session/set_mode", mode_params)
            validate_def("SetSessionModeResponse", mode_resp["result"])
            for note in mode_notes:
                validate_def("SessionNotification", note["params"])
            assert any(
                n["params"]["update"]["sessionUpdate"] == "current_mode_update"
                and n["params"]["update"]["currentModeId"] == "code"
                for n in mode_notes
            )

            prompt_params = {
                "sessionId": sid,
                "prompt": [{"type": "text", "text": "Update app.py"}],
            }
            validate_def("PromptRequest", prompt_params)
            prompt_resp, notes = await h.call("session/prompt", prompt_params)
            validate_def("PromptResponse", prompt_resp["result"])
            assert prompt_resp["result"]["stopReason"] == "end_turn"

            update_kinds: list[str] = []
            saw_diff = False
            for note in notes:
                assert note["method"] == "session/update"
                validate_def("SessionNotification", note["params"])
                upd = note["params"]["update"]
                update_kinds.append(upd["sessionUpdate"])
                if upd["sessionUpdate"] == "tool_call_update":
                    for item in upd.get("content", []):
                        if item.get("type") == "diff" and item.get("path") == "/tmp/workspace/app.py":
                            saw_diff = True
            assert "agent_thought_chunk" in update_kinds
            assert "plan" in update_kinds
            assert "tool_call" in update_kinds
            assert "tool_call_update" in update_kinds
            assert "agent_message_chunk" in update_kinds
            assert saw_diff is True

    _run(_scenario())


def test_permission_roundtrip_allow_always_reject_and_cancelled() -> None:
    async def _scenario() -> None:
        backend = _FakeStreamingBackend("permission_flow")
        server = JaegerAcpServer(backend=backend)
        async with _AcpTestHarness(server) as h:
            await h.call("initialize", {"protocolVersion": 1})
            new_resp, _ = await h.call("session/new", {"cwd": "/tmp", "mcpServers": []})
            sid = new_resp["result"]["sessionId"]

            perm_calls = 0

            async def _allow_always(method: str, params: dict[str, Any]) -> dict[str, Any]:
                nonlocal perm_calls
                perm_calls += 1
                assert method == "session/request_permission"
                validate_def("RequestPermissionRequest", params)
                out = {"outcome": {"outcome": "selected", "optionId": "allow_always"}}
                validate_def("RequestPermissionResponse", out)
                return out

            r1, _ = await h.call(
                "session/prompt",
                {"sessionId": sid, "prompt": [{"type": "text", "text": "run 1"}]},
                on_agent_request=_allow_always,
            )
            assert r1["result"]["stopReason"] == "end_turn"
            assert perm_calls == 1

            # Second prompt should hit allow_always cache without prompting client again
            r2, _ = await h.call(
                "session/prompt",
                {"sessionId": sid, "prompt": [{"type": "text", "text": "run 2"}]},
            )
            assert r2["result"]["stopReason"] == "end_turn"
            assert perm_calls == 1

            # New session for reject_once and cancelled outcomes
            s2_resp, _ = await h.call("session/new", {"cwd": "/tmp", "mcpServers": []})
            sid2 = s2_resp["result"]["sessionId"]

            async def _reject_once(method: str, params: dict[str, Any]) -> dict[str, Any]:
                validate_def("RequestPermissionRequest", params)
                out = {"outcome": {"outcome": "selected", "optionId": "reject_once"}}
                validate_def("RequestPermissionResponse", out)
                return out

            r3, _ = await h.call(
                "session/prompt",
                {"sessionId": sid2, "prompt": [{"type": "text", "text": "run 3"}]},
                on_agent_request=_reject_once,
            )
            assert r3["result"]["stopReason"] == "refusal"

            async def _cancelled(method: str, params: dict[str, Any]) -> dict[str, Any]:
                validate_def("RequestPermissionRequest", params)
                out = {"outcome": {"outcome": "cancelled"}}
                validate_def("RequestPermissionResponse", out)
                return out

            r4, _ = await h.call(
                "session/prompt",
                {"sessionId": sid2, "prompt": [{"type": "text", "text": "run 4"}]},
                on_agent_request=_cancelled,
            )
            assert r4["result"]["stopReason"] == "cancelled"

    _run(_scenario())


def test_cancel_mid_prompt_returns_cancelled() -> None:
    async def _scenario() -> None:
        server = JaegerAcpServer(backend=_FakeStreamingBackend("cancel_wait"))
        async with _AcpTestHarness(server) as h:
            await h.call("initialize", {"protocolVersion": 1})
            new_resp, _ = await h.call("session/new", {"cwd": "/tmp", "mcpServers": []})
            sid = new_resp["result"]["sessionId"]

            req_id = await h.send_request(
                "session/prompt",
                {"sessionId": sid, "prompt": [{"type": "text", "text": "wait forever"}]},
            )
            first_msg = await h.recv_json()
            while first_msg.get("params", {}).get("update", {}).get("sessionUpdate") != "agent_thought_chunk":
                first_msg = await h.recv_json()

            cancel_params = {"sessionId": sid}
            validate_def("CancelNotification", cancel_params)
            await h.send_notification("session/cancel", cancel_params)

            while True:
                msg = await h.recv_json()
                if msg.get("id") == req_id:
                    validate_def("PromptResponse", msg["result"])
                    assert msg["result"]["stopReason"] == "cancelled"
                    break

    _run(_scenario())


def test_session_load_persists_and_replays_history(tmp_path: Path) -> None:
    async def _scenario() -> None:
        store1 = AcpSessionStore(state_dir=tmp_path)
        server1 = JaegerAcpServer(backend=_FakeStreamingBackend("full"), store=store1)
        async with _AcpTestHarness(server1) as h1:
            await h1.call("initialize", {"protocolVersion": 1})
            new_resp, _ = await h1.call("session/new", {"cwd": "/tmp/workspace", "mcpServers": []})
            sid = new_resp["result"]["sessionId"]
            await h1.call(
                "session/prompt",
                {"sessionId": sid, "prompt": [{"type": "text", "text": "Remember this edit"}]},
            )

        # Fresh server instance loading persisted session from disk
        store2 = AcpSessionStore(state_dir=tmp_path)
        server2 = JaegerAcpServer(backend=_FakeStreamingBackend("full"), store=store2)
        async with _AcpTestHarness(server2) as h2:
            await h2.call("initialize", {"protocolVersion": 1})
            load_params = {"sessionId": sid, "cwd": "/tmp/workspace", "mcpServers": []}
            validate_def("LoadSessionRequest", load_params)
            load_resp, replay_notes = await h2.call("session/load", load_params)
            validate_def("LoadSessionResponse", load_resp["result"])

            replayed_types = [n["params"]["update"]["sessionUpdate"] for n in replay_notes]
            for note in replay_notes:
                validate_def("SessionNotification", note["params"])
            assert "user_message_chunk" in replayed_types
            assert "tool_call" in replayed_types
            assert "tool_call_update" in replayed_types
            assert "agent_message_chunk" in replayed_types

            missing, _ = await h2.call(
                "session/load",
                {"sessionId": "does-not-exist", "cwd": "/tmp/workspace", "mcpServers": []},
            )
            assert missing["error"]["code"] == RESOURCE_NOT_FOUND

    _run(_scenario())


def test_client_fs_capabilities_roundtrip_and_gating() -> None:
    async def _scenario() -> None:
        backend = _FakeStreamingBackend("fs_flow")
        server = JaegerAcpServer(backend=backend)
        written: list[tuple[str, str]] = []

        async def _fs_handler(method: str, params: dict[str, Any]) -> dict[str, Any]:
            if method == "fs/read_text_file":
                validate_def("ReadTextFileRequest", params)
                return {"content": "x = 1"}
            if method == "fs/write_text_file":
                validate_def("WriteTextFileRequest", params)
                written.append((params["path"], params["content"]))
                return {}
            raise AssertionError(f"Unexpected method {method}")

        async with _AcpTestHarness(server) as h:
            await h.call(
                "initialize",
                {
                    "protocolVersion": 1,
                    "clientCapabilities": {"fs": {"readTextFile": True, "writeTextFile": True}},
                },
            )
            s_resp, _ = await h.call("session/new", {"cwd": "/tmp", "mcpServers": []})
            sid = s_resp["result"]["sessionId"]
            resp, _ = await h.call(
                "session/prompt",
                {"sessionId": sid, "prompt": [{"type": "text", "text": "edit file"}]},
                on_agent_request=_fs_handler,
            )
            assert resp["result"]["stopReason"] == "end_turn"
            assert backend.fs_read_result == "x = 1"
            assert written == [("/tmp/demo.py", "x = 1\n# edited\n")]

        # Without fs capabilities advertised, fs calls fail cleanly with INVALID_REQUEST
        server_no_fs = JaegerAcpServer(backend=_FakeStreamingBackend("fs_flow"))
        async with _AcpTestHarness(server_no_fs) as h2:
            await h2.call("initialize", {"protocolVersion": 1, "clientCapabilities": {}})
            s_resp2, _ = await h2.call("session/new", {"cwd": "/tmp", "mcpServers": []})
            err_resp, _ = await h2.call(
                "session/prompt",
                {"sessionId": s_resp2["result"]["sessionId"], "prompt": [{"type": "text", "text": "edit"}]},
            )
            assert err_resp["error"]["code"] == INVALID_REQUEST

    _run(_scenario())


def test_error_codes_and_malformed_input_resilience() -> None:
    async def _scenario() -> None:
        server = JaegerAcpServer(backend=_FakeStreamingBackend())
        async with _AcpTestHarness(server) as h:
            # Malformed JSON -> -32700 Parse Error, no crash
            await h.send_raw("{not valid json")
            parse_err = await h.recv_json()
            assert parse_err["error"]["code"] == PARSE_ERROR
            validate_def("Error", parse_err["error"])

            # Non-object JSON -> -32600 Invalid Request
            await h.send_raw("[1, 2, 3]")
            inv_err = await h.recv_json()
            assert inv_err["error"]["code"] == INVALID_REQUEST

            # Session call before initialize -> -32600
            pre_init, _ = await h.call("session/new", {"cwd": "/tmp", "mcpServers": []})
            assert pre_init["error"]["code"] == INVALID_REQUEST

            # Initialize still works after errors
            init_resp, _ = await h.call("initialize", {"protocolVersion": 1})
            validate_def("InitializeResponse", init_resp["result"])

            # Unknown method -> -32601
            unk, _ = await h.call("jaeger/does_not_exist", {})
            assert unk["error"]["code"] == METHOD_NOT_FOUND
            validate_def("Error", unk["error"])

            # Relative cwd -> -32602
            rel_cwd, _ = await h.call("session/new", {"cwd": "relative/path", "mcpServers": []})
            assert rel_cwd["error"]["code"] == INVALID_PARAMS

    _run(_scenario())


def test_gateway_backend_sse_and_approval_bridge() -> None:
    resolved_approvals: list[dict[str, Any]] = []
    submitted_runs: list[dict[str, Any]] = []
    created_sessions: list[dict[str, Any]] = []

    class _MockGatewayHandler(BaseHTTPRequestHandler):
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

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            if path != "/v1/sessions/gw_sess_1/events":
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if "once=1" in self.path:
                frame = b'id: 4\nevent: run.completed\ndata: {"request_id": "old"}\n\n'
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(frame)))
                self.end_headers()
                self.wfile.write(frame)
                return
            assert "after_seq=4" in self.path
            frames = [
                'id: 5\nevent: text.delta\ndata: {"delta": "stale", "request_id": "old"}\n\n',
                'id: 6\nevent: tool.started\ndata: {"call_id": "t1", "tool": "edit_file", "arguments": {"path": "/tmp/main.py"}, "request_id": "req_1"}\n\n',
                'id: 7\nevent: approval.requested\ndata: {"approval_id": "appr_1", "tool_name": "edit_file", "prompt": "Edit main.py", "request_id": "req_1"}\n\n',
                'id: 8\nevent: tool.completed\ndata: {"call_id": "t1", "tool": "edit_file", "ok": true, "output": "edited", "request_id": "req_1"}\n\n',
                'id: 9\nevent: text.delta\ndata: {"delta": "Done editing.", "request_id": "req_1"}\n\n',
                'id: 10\nevent: run.completed\ndata: {"request_id": "req_1", "verdict": "complete", "content": "Done editing."}\n\n',
            ]
            body = "".join(frames).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            if self.path == "/v1/sessions":
                created_sessions.append(body)
                self._json(201, {"ok": True, "session": {"session_id": "gw_sess_1", "workspace": body.get("workspace")}})
                return
            if self.path == "/v1/approvals/appr_1/resolve":
                resolved_approvals.append(body)
                self._json(200, {"ok": True})
                return
            if self.path == "/v1/sessions/gw_sess_1/runs":
                submitted_runs.append(body)
                if not body.get("prompt"):
                    self._json(400, {"ok": False, "error": "prompt is required"})
                    return
                self._json(202, {"ok": True, "request_id": "req_1", "status": "queued"})
                return
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _MockGatewayHandler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        async def _scenario() -> None:
            backend = GatewayAcpBackend(gateway_url=f"http://127.0.0.1:{port}")
            server = JaegerAcpServer(backend=backend)

            async def _approve(method: str, params: dict[str, Any]) -> dict[str, Any]:
                assert method == "session/request_permission"
                validate_def("RequestPermissionRequest", params)
                return {"outcome": {"outcome": "selected", "optionId": "allow_once"}}

            async with _AcpTestHarness(server) as h:
                await h.call("initialize", {"protocolVersion": 1})
                s_resp, _ = await h.call("session/new", {"cwd": "/tmp", "mcpServers": []})
                sid = s_resp["result"]["sessionId"]
                p_resp, notes = await h.call(
                    "session/prompt",
                    {"sessionId": sid, "prompt": [{"type": "text", "text": "fix main.py"}]},
                    on_agent_request=_approve,
                )
                validate_def("PromptResponse", p_resp["result"])
                assert p_resp["result"]["stopReason"] == "end_turn"
                for note in notes:
                    validate_def("SessionNotification", note["params"])
                texts = [
                    n["params"]["update"]["content"]["text"]
                    for n in notes
                    if n["params"]["update"]["sessionUpdate"] == "agent_message_chunk"
                ]
                assert "stale" not in texts
                assert "Done editing." in texts
                assert submitted_runs == [{"prompt": "fix main.py"}]
                assert created_sessions and created_sessions[0].get("workspace") == "/tmp"
                assert resolved_approvals == [{"decision": "allow"}]

        _run(_scenario())
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_subprocess_stdio_entrypoint_smoke() -> None:
    pkg_src = str(Path(jaeger_acp.__file__).resolve().parents[1])
    env = dict(os.environ)
    env["PYTHONPATH"] = pkg_src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    proc = subprocess.Popen(
        [sys.executable, "-m", "jaeger_acp"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    assert proc.stdin is not None and proc.stdout is not None
    try:
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1}}) + "\n")
        proc.stdin.write("{broken\n")
        proc.stdin.flush()
        proc.stdin.close()
        out_lines = [line.strip() for line in proc.stdout.readlines() if line.strip()]
        proc.wait(timeout=5)
        assert proc.returncode == 0
        assert len(out_lines) == 2
        msgs = [json.loads(line) for line in out_lines]
        init_msg = next(m for m in msgs if m.get("id") == 1)
        validate_def("InitializeResponse", init_msg["result"])
        err_msg = next(m for m in msgs if m.get("id") is None)
        assert err_msg["error"]["code"] == PARSE_ERROR
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
