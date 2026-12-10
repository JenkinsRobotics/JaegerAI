"""Regression tests for unwrapping double-wrapped tool arguments (e.g. Mistral {'arguments': {...}})."""

from __future__ import annotations

from jaeger_reliability.engine import repair_arguments


def test_repair_arguments_unwraps_nested_arguments_container() -> None:
    schema = {
        "type": "object",
        "properties": {"command": {"type": "string"}, "timeout_s": {"type": "integer"}},
        "required": ["command"],
    }
    # Case 1: dict wrapped in {"arguments": {...}}
    repaired = repair_arguments("shell", {"arguments": {"command": "df -h", "timeout_s": "30"}}, schema)
    assert repaired == {"command": "df -h", "timeout_s": 30}

    # Case 2: JSON string inside {"parameters": "..."}
    repaired_str = repair_arguments("shell", {"parameters": '{"command": "ls -la"}'}, schema)
    assert repaired_str == {"command": "ls -la"}

    # Case 3: Preserve genuine "arguments" field when schema actually declares it (e.g. tool_call)
    tool_call_schema = {
        "type": "object",
        "properties": {"name": {"type": "string"}, "arguments": {"type": "object"}},
        "required": ["name"],
    }
    preserved = repair_arguments("tool_call", {"arguments": {"command": "echo hi"}}, tool_call_schema)
    assert preserved == {"arguments": {"command": "echo hi"}}
