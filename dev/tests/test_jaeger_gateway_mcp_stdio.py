"""Unit tests for the read-only stdio MCP adapter that lists live Jaeger gateway tools."""
from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path

import pytest

ADAPTER = Path(__file__).resolve().parents[2] / "scripts" / "mcp" / "jaeger_gateway_mcp_stdio.py"


@pytest.fixture()
def adapter(monkeypatch):
    spec = importlib.util.spec_from_file_location("jaeger_gateway_mcp_stdio", ADAPTER)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    sample = [
        {"name": "shell", "description": "Execute a shell command", "schema": {"type": "object", "properties": {"command": {"type": "string"}}}, "tier": "full", "read_only": False, "source": "builtin"},
        {"name": "apple_notes", "description": "Read and write Apple Notes", "schema": {"type": "object"}, "tier": "read_only", "read_only": True, "source": "builtin"},
        {"name": "weird", "description": "no schema"},
        {"description": "nameless entry is dropped"},
    ]
    monkeypatch.setattr(mod, "fetch_tools", lambda timeout=6.0: [t for t in sample if t.get("name")])
    monkeypatch.delenv("JAEGER_GATEWAY_URL", raising=False)
    return mod


def test_initialize_echoes_requested_protocol(adapter):
    reply = adapter.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}})
    assert reply["result"]["protocolVersion"] == "2025-03-26"
    assert reply["result"]["serverInfo"]["name"] == "jaeger-gateway-tools"
    assert "tools" in reply["result"]["capabilities"]


def test_notifications_get_no_reply(adapter):
    assert adapter.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None


def test_tools_list_maps_gateway_tools_and_adds_meta_tool(adapter):
    tools = adapter.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
    names = [t["name"] for t in tools]
    assert names == ["shell", "apple_notes", "weird", "jaeger_list_tools"]
    shell = tools[0]
    assert shell["inputSchema"]["properties"]["command"]["type"] == "string"
    assert shell["annotations"] == {"readOnlyHint": False}
    assert tools[1]["annotations"] == {"readOnlyHint": True}
    assert tools[2]["inputSchema"] == {"type": "object", "properties": {}}


def test_tools_list_reports_gateway_failure(adapter, monkeypatch):
    def boom(timeout=6.0):
        raise OSError("connection refused")
    monkeypatch.setattr(adapter, "fetch_tools", boom)
    reply = adapter.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    assert reply["error"]["code"] == -32603
    assert "connection refused" in reply["error"]["message"]


def test_meta_list_tool_filters(adapter):
    reply = adapter.handle({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "jaeger_list_tools", "arguments": {"query": "apple"}}})
    payload = json.loads(reply["result"]["content"][0]["text"])
    assert reply["result"]["isError"] is False
    assert payload["total"] == 3 and payload["matched"] == 1
    assert payload["tools"][0]["name"] == "apple_notes"
    reply = adapter.handle({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "jaeger_list_tools", "arguments": {"read_only_only": True}}})
    payload = json.loads(reply["result"]["content"][0]["text"])
    assert [t["name"] for t in payload["tools"]] == ["apple_notes"]


def test_executing_jaeger_tools_is_refused(adapter):
    reply = adapter.handle({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "shell", "arguments": {"command": "id"}}})
    assert reply["result"]["isError"] is True
    assert "read-only" in reply["result"]["content"][0]["text"]


def test_unknown_method(adapter):
    assert adapter.handle({"jsonrpc": "2.0", "id": 7, "method": "nope"})["error"]["code"] == -32601


@pytest.mark.parametrize("url", ["http://192.168.1.5:33418", "https://127.0.0.1:33418", "http://example.com"])
def test_non_loopback_gateway_refused(adapter, monkeypatch, url):
    monkeypatch.setenv("JAEGER_GATEWAY_URL", url)
    with pytest.raises(ValueError):
        adapter.gateway_base()


@pytest.mark.parametrize("url", ["http://127.0.0.1:33418", "http://localhost:33418/", "http://[::1]:33418"])
def test_loopback_gateway_allowed(adapter, monkeypatch, url):
    monkeypatch.setenv("JAEGER_GATEWAY_URL", url)
    assert adapter.gateway_base().startswith("http://")


def test_main_stdio_roundtrip(adapter, monkeypatch, capsys):
    lines = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ]
    monkeypatch.setattr("sys.stdin", io.StringIO(chr(10).join(json.dumps(x) for x in lines) + chr(10) + "not json" + chr(10)))
    adapter.main()
    out = [json.loads(l) for l in capsys.readouterr().out.splitlines()]
    assert [o.get("id") for o in out] == [1, 2, None]
    assert len(out[1]["result"]["tools"]) == 4
    assert out[2]["error"]["code"] == -32700
