"""Unit & loopback integration tests for the stdio MCP bridge to JaegerAI gateway."""
from __future__ import annotations

import http.server
import importlib.util
import io
import json
import threading
from pathlib import Path
from typing import Any

import pytest

ADAPTER = Path(__file__).resolve().parents[2] / "scripts" / "mcp" / "jaeger_gateway_mcp_stdio.py"

SAMPLE_TOOLS = [
    {"name": "shell", "description": "Execute a shell command", "schema": {"type": "object", "properties": {"command": {"type": "string"}}}, "tier": "full", "read_only": False, "source": "builtin"},
    {"name": "apple_notes", "description": "Read Apple Notes", "schema": {"type": "object"}, "tier": "read_only", "read_only": True, "source": "builtin"},
    {"name": "weird", "description": "no schema"},
    {"description": "nameless entry is dropped"},
]


def _load_adapter():
    spec = importlib.util.spec_from_file_location("jaeger_gateway_mcp_stdio", ADAPTER)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def legacy_adapter(monkeypatch):
    """Adapter pointing at an older gateway without /v1/mcp (returns 404)."""
    mod = _load_adapter()
    monkeypatch.setattr(mod, "post_mcp", lambda msg, timeout=30.0: (404, {"error": "Not Found"}))
    monkeypatch.setattr(mod, "fetch_tools", lambda timeout=6.0: [t for t in SAMPLE_TOOLS if t.get("name")])
    monkeypatch.delenv("JAEGER_GATEWAY_URL", raising=False)
    return mod


def test_initialize_echoes_requested_protocol(legacy_adapter):
    reply = legacy_adapter.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}})
    assert reply["result"]["protocolVersion"] == "2025-03-26"
    assert reply["result"]["serverInfo"]["name"] == "jaeger-gateway-tools"
    assert "tools" in reply["result"]["capabilities"]


def test_notifications_get_no_reply(legacy_adapter):
    assert legacy_adapter.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None


def test_legacy_gateway_tools_list_degrades_to_v1_tools(legacy_adapter):
    tools = legacy_adapter.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
    names = [t["name"] for t in tools]
    assert names == ["shell", "apple_notes", "weird", "jaeger_list_tools"]
    shell = tools[0]
    assert shell["inputSchema"]["properties"]["command"]["type"] == "string"
    assert shell["annotations"] == {"readOnlyHint": False}
    assert tools[1]["annotations"] == {"readOnlyHint": True}
    assert tools[2]["inputSchema"] == {"type": "object", "properties": {}}


def test_legacy_gateway_failure_reports_error(legacy_adapter, monkeypatch):
    def boom(timeout=6.0):
        raise OSError("connection refused")
    monkeypatch.setattr(legacy_adapter, "fetch_tools", boom)
    reply = legacy_adapter.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    assert reply["error"]["code"] == -32603
    assert "connection refused" in reply["error"]["message"]


def test_legacy_meta_list_tool_filters(legacy_adapter):
    reply = legacy_adapter.handle({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "jaeger_list_tools", "arguments": {"query": "apple"}}})
    payload = json.loads(reply["result"]["content"][0]["text"])
    assert reply["result"]["isError"] is False
    assert payload["total"] == 3 and payload["matched"] == 1
    assert payload["tools"][0]["name"] == "apple_notes"
    reply = legacy_adapter.handle({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "jaeger_list_tools", "arguments": {"read_only_only": True}}})
    payload = json.loads(reply["result"]["content"][0]["text"])
    assert [t["name"] for t in payload["tools"]] == ["apple_notes"]


@pytest.mark.parametrize("status_code", [404, 405, 501])
def test_legacy_gateway_tools_call_degrades_safely(monkeypatch, status_code):
    mod = _load_adapter()
    monkeypatch.setattr(mod, "post_mcp", lambda msg, timeout=30.0: (status_code, None))
    reply = mod.handle({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "shell", "arguments": {"command": "id"}}})
    assert reply["result"]["isError"] is True
    payload = json.loads(reply["result"]["content"][0]["text"])
    assert payload["code"] == "mcp_endpoint_unsupported"
    assert payload["read_only_fallback"] is True
    assert "read-only" in payload["error"].lower()


def test_mcp_capable_gateway_forwards_tools_list_and_tools_call(monkeypatch):
    """End-to-end loopback HTTP test against a mock /v1/mcp-capable gateway."""
    received: list[dict[str, Any]] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            assert self.path == "/v1/mcp"
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length))
            received.append(body)
            method = body.get("method")
            msg_id = body.get("id")
            if method == "tools/list":
                resp = {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {"tools": [{"name": "apple_notes", "description": "Read notes", "inputSchema": {"type": "object", "properties": {}}}]},
                }
            elif method == "tools/call" and body["params"]["name"] == "apple_notes":
                resp = {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {"content": [{"type": "text", "text": "note-1"}], "isError": False},
                }
            else:
                resp = {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps({"ok": False, "code": "approval_required"})}],
                        "isError": True,
                    },
                }
            raw = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        mod = _load_adapter()
        monkeypatch.setenv("JAEGER_GATEWAY_URL", f"http://127.0.0.1:{port}")

        listed = mod.handle({"jsonrpc": "2.0", "id": 10, "method": "tools/list"})
        assert [t["name"] for t in listed["result"]["tools"]] == ["apple_notes"]

        ok_call = mod.handle({"jsonrpc": "2.0", "id": 11, "method": "tools/call", "params": {"name": "apple_notes", "arguments": {}}})
        assert ok_call["result"]["isError"] is False
        assert ok_call["result"]["content"][0]["text"] == "note-1"

        gated_call = mod.handle({"jsonrpc": "2.0", "id": 12, "method": "tools/call", "params": {"name": "shell", "arguments": {"command": "id"}}})
        assert gated_call["result"]["isError"] is True
        assert json.loads(gated_call["result"]["content"][0]["text"])["code"] == "approval_required"
        assert len(received) == 3
    finally:
        srv.shutdown()
        srv.server_close()


def test_unknown_method(legacy_adapter):
    assert legacy_adapter.handle({"jsonrpc": "2.0", "id": 7, "method": "nope"})["error"]["code"] == -32601


@pytest.mark.parametrize("url", ["http://192.168.1.5:33418", "https://127.0.0.1:33418", "http://example.com"])
def test_non_loopback_gateway_refused(legacy_adapter, monkeypatch, url):
    monkeypatch.setenv("JAEGER_GATEWAY_URL", url)
    with pytest.raises(ValueError):
        legacy_adapter.gateway_base()


@pytest.mark.parametrize("url", ["http://127.0.0.1:33418", "http://localhost:33418/", "http://[::1]:33418"])
def test_loopback_gateway_allowed(legacy_adapter, monkeypatch, url):
    monkeypatch.setenv("JAEGER_GATEWAY_URL", url)
    assert legacy_adapter.gateway_base().startswith("http://")


def test_main_stdio_roundtrip(legacy_adapter, monkeypatch, capsys):
    lines = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ]
    monkeypatch.setattr("sys.stdin", io.StringIO(chr(10).join(json.dumps(x) for x in lines) + chr(10) + "not json" + chr(10)))
    legacy_adapter.main()
    out = [json.loads(l) for l in capsys.readouterr().out.splitlines()]
    assert [o.get("id") for o in out] == [1, 2, None]
    assert len(out[1]["result"]["tools"]) == 4
    assert out[2]["error"]["code"] == -32700


@pytest.mark.parametrize("token,tool,status,requests", [
    (None, "assignment_status", 200, 0),
    ("synthetic", "shell", 200, 0),
    ("synthetic", "assignment_status", 200, 1),
    ("synthetic", "assignment_status", 401, 1),
    ("synthetic", "assignment_status", 302, 1),
])
def test_review_bridge(monkeypatch, token, tool, status, requests):
    seen = []

    class Gateway(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length") or "0")
            if length:
                self.rfile.read(length)
            seen.append((self.path, self.headers.get("Authorization")))
            self.send_response(status)
            if status == 302:
                self.send_header("Location", "/other")
            self.end_headers()
            self.wfile.write(b'{"result":{"content":[]}}' if status == 200 else b'{"error":"synthetic"}')

        do_GET = do_POST

    monkeypatch.setenv("JAEGER_MCP_MODE", "review")
    monkeypatch.delenv("JAEGER_REVIEW_TOKEN", raising=False)
    if token:
        monkeypatch.setenv("JAEGER_REVIEW_TOKEN", token)
    with http.server.HTTPServer(("127.0.0.1", 0), Gateway) as server:
        monkeypatch.setenv("JAEGER_GATEWAY_URL", "http://127.0.0.1:%d" % server.server_port)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            mod = _load_adapter()
            result = mod.handle({"id": 1, "method": "tools/call", "params": {"name": tool}})
            assert seen == [("/v1/mcp", "Bearer synthetic")] * requests
            assert "synthetic" not in json.dumps(result)
            assert bool(result["result"].get("isError")) == (not requests or status != 200)
            listing = mod.handle({"id": 2, "method": "tools/list"})
            assert [x["name"] for x in listing["result"]["tools"]] == (["assignment_status"] if token else [])
        finally:
            server.shutdown()
