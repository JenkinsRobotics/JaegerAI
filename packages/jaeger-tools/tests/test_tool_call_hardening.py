"""Regression tests for fundamental tool-calling hardening across ToolRegistry, arg_coercion, builtins, and AgentLoop."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from jaeger_contracts import ToolResult
from jaeger_memory import SqliteStateMemory
from jaeger_tools import ToolRegistry, ToolSpec, coerce_args, register_builtin_tools, register_progressive_tool_bridge
from jaeger_tools.builtins import bind_tool_session


def _make_registry(tmp_path: Path) -> ToolRegistry:
    reg = ToolRegistry(workspace=tmp_path)
    reg.register(
        ToolSpec(
            name="mcp__monarch__GetAccounts",
            description="Fetch Monarch accounts",
            schema={
                "type": "object",
                "properties": {"intent": {"type": "string"}},
                "required": ["intent"],
            },
            handler=lambda args: ToolResult("mcp__monarch__GetAccounts", True, output=f"accounts:{args['intent']}"),
            tier="read_only",
            read_only=True,
        )
    )
    reg.register(
        ToolSpec(
            name="mcp__monarch__GetTransactions",
            description="Fetch Monarch transactions",
            schema={
                "type": "object",
                "properties": {
                    "intent": {"type": "string"},
                    "filters": {"type": "string"},
                    "limit": {"type": "integer"},
                },
                "required": ["intent"],
            },
            handler=lambda args: ToolResult(
                "mcp__monarch__GetTransactions",
                True,
                output=json.dumps({"intent": args["intent"], "filters": args.get("filters"), "limit": args.get("limit")}),
            ),
            tier="read_only",
            read_only=True,
        )
    )
    register_progressive_tool_bridge(reg, include_tool_call=True)
    return reg


def test_tool_call_unwraps_double_nested_arguments(tmp_path: Path) -> None:
    reg = _make_registry(tmp_path)
    # Exact cloud-model drift observed in production:
    res = reg.execute(
        "tool_call",
        {"arguments": {"name": "mcp__monarch__GetAccounts", "arguments": {"intent": "budgeting"}}},
    )
    assert res.ok, res.error
    assert res.output == "accounts:budgeting"


def test_tool_call_accepts_flat_args_and_aliases(tmp_path: Path) -> None:
    reg = _make_registry(tmp_path)
    res_flat = reg.execute("tool_call", {"tool_name": "mcp__monarch__GetAccounts", "intent": "spending_analysis"})
    assert res_flat.ok, res_flat.error
    assert res_flat.output == "accounts:spending_analysis"

    res_params = reg.execute(
        "tool_call",
        {"tool": "mcp__monarch__GetTransactions", "params": {"intent": "budgeting", "limit": "25"}},
    )
    assert res_params.ok, res_params.error
    data = json.loads(res_params.output)
    assert data["limit"] == 25


def test_tool_call_coerces_dict_to_json_string_for_string_schema_fields(tmp_path: Path) -> None:
    reg = _make_registry(tmp_path)
    res = reg.execute(
        "tool_call",
        {
            "name": "mcp__monarch__GetTransactions",
            "arguments": {"intent": "spending_analysis", "filters": {"search": "restaurants"}, "limit": "10"},
        },
    )
    assert res.ok, res.error
    data = json.loads(res.output)
    assert isinstance(data["filters"], str)
    assert json.loads(data["filters"]) == {"search": "restaurants"}
    assert data["limit"] == 10


def test_tool_call_missing_name_and_unknown_tool_give_actionable_hints(tmp_path: Path) -> None:
    reg = _make_registry(tmp_path)
    missing = reg.execute("tool_call", {"arguments": {}})
    assert not missing.ok
    assert 'Expected: {"name":' in (missing.error or "")

    unknown = reg.execute("tool_call", {"name": "mcp__monarch__GetSpendingSummary", "arguments": {}})
    assert not unknown.ok
    assert "mcp__monarch__Get" in (unknown.error or "")


def test_registry_execute_validates_required_args_without_raw_keyerror(tmp_path: Path) -> None:
    reg = _make_registry(tmp_path)
    res = reg.execute("mcp__monarch__GetAccounts", {})
    assert not res.ok
    assert "KeyError" not in (res.error or "")
    assert "Missing required argument(s)" in (res.error or "")
    assert "intent" in (res.error or "")


def test_search_offloaded_output_accepts_full_path_and_query_aliases(tmp_path: Path) -> None:
    class _FakeOffloader:
        def __init__(self) -> None:
            self.calls: list[tuple[str, str, int]] = []

        def grep(self, filename: str, pattern: str, max_matches: int = 25) -> list[str]:
            self.calls.append((filename, pattern, max_matches))
            return ["line 1: mail match"]

    class _FakeMemory:
        def __init__(self) -> None:
            self.offloader = _FakeOffloader()

        def remember(self, *_a: Any, **_k: Any) -> None:
            pass

        def recall(self, *_a: Any, **_k: Any) -> str:
            return ""

    mem = _FakeMemory()
    reg = ToolRegistry(workspace=tmp_path)
    register_builtin_tools(reg, workspace=tmp_path, memory=mem)  # type: ignore[arg-type]
    res = reg.execute(
        "search_offloaded_output",
        {
            "path": "/Users/test/.jaeger/offload/list_scheduled_jobs_res_abc.txt",
            "query": "mail",
            "max_results": "40",
        },
    )
    assert res.ok, res.error
    assert mem.offloader.calls == [("list_scheduled_jobs_res_abc.txt", "mail", 40)]


def test_offloaded_output_pages_exact_text_only_in_the_active_session(tmp_path: Path) -> None:
    memory = SqliteStateMemory(tmp_path)
    reg = ToolRegistry(workspace=tmp_path)
    register_builtin_tools(reg, workspace=tmp_path, memory=memory)
    original = "first\r\nβeta"
    artifact = memory.offloader.for_session("session-one").retain("shell", original)
    with bind_tool_session("session-one"):
        first = reg.execute("search_offloaded_output", {"filename": artifact.name, "length": 5})
        page = json.loads(first.output)
        second = reg.execute("search_offloaded_output", {"filename": artifact.name, "offset": page["next_offset"]})
        assert page["text"] + json.loads(second.output)["text"] == original
    with bind_tool_session("session-two"):
        result = reg.execute("search_offloaded_output", {"filename": str(artifact)})
        assert not result.ok


def test_coerce_args_aliases_and_dict_to_string() -> None:
    schema = {
        "type": "object",
        "properties": {
            "filename": {"type": "string"},
            "pattern": {"type": "string"},
            "filters": {"type": "string"},
            "max_matches": {"type": "integer"},
        },
    }
    coerced = coerce_args(
        {"path": "foo.txt", "query": "bar", "filters": {"a": 1}, "max_results": "15"},
        schema,
    )
    assert coerced["filename"] == "foo.txt"
    assert coerced["pattern"] == "bar"
    assert coerced["filters"] == '{"a": 1}'
    assert coerced["max_matches"] == 15


def test_shell_tool_handles_non_utf8_bytes_and_timeout_s(tmp_path: Path) -> None:
    reg = ToolRegistry(workspace=tmp_path)
    reg.register_shell_tool(timeout_s=10.0)
    res = reg.execute(
        "shell",
        {"command": "python3 -c \"import sys; sys.stdout.buffer.write(b'ok\\xd1\\xffdone\\n')\"", "timeout_s": "15"},
    )
    assert res.ok, res.error
    assert "ok" in res.output and "done" in res.output


def test_write_file_normalizes_plural_content_before_validation(tmp_path: Path) -> None:
    reg = ToolRegistry(workspace=tmp_path)
    register_builtin_tools(reg, workspace=tmp_path, memory=None)
    proposal = {"path": "plugin.json", "contents": '{"id":"system-diagnostics"}'}
    assert reg.execute("write_file", proposal).ok
    target = tmp_path / "plugin.json"
    assert target.read_text() == proposal["contents"]
    assert reg.execute("write_file", {**proposal, "content": "{}"}).ok
    assert not reg.execute("write_file", {**proposal, "contents": ["wrong type"]}).ok
    assert target.read_text() == "{}"
