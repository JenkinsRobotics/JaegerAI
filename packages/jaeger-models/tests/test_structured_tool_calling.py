"""Tests for unified structured tool-calling across all cloud subscription backends."""

from __future__ import annotations

import io
from unittest.mock import MagicMock, patch

from jaeger_models.antigravity_acp import AntigravityAcpModel
from jaeger_models.cli_subscription import CliSubscriptionModel, _render_transcript_prompt
from jaeger_models.structured_tools import (
    extract_structured_tool_calls,
    render_tools_protocol_block,
    tool_schema_names,
)

_SAMPLE_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a file from the workspace",
            "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "Edit an existing file",
            "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
        },
    },
]


def test_structured_tool_extraction_and_filtering() -> None:
    raw = (
        "Inspecting README first.\n"
        "<jaeger_tool_calls>\n"
        '[{"name": "read_file", "arguments": {"path": "README.md"}}, '
        '{"name": "undeclared_tool", "arguments": {}}]\n'
        "</jaeger_tool_calls>"
    )
    allowed = tool_schema_names(_SAMPLE_TOOLS)
    cleaned, calls = extract_structured_tool_calls(raw, allowed_names=allowed)
    assert cleaned == "Inspecting README first."
    assert len(calls) == 1
    assert calls[0]["name"] == "read_file"
    assert calls[0]["arguments"] == {"path": "README.md"}
    assert calls[0]["id"].startswith("call_")


def test_render_transcript_preserves_assistant_tool_calls_and_tool_results() -> None:
    msgs = [
        {"role": "user", "content": "Check README.md"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "name": "read_file", "arguments": {"path": "README.md"}}]},
        {"role": "tool", "name": "read_file", "tool_call_id": "c1", "content": "# JaegerAI"},
    ]
    rendered = _render_transcript_prompt(msgs, tools=_SAMPLE_TOOLS)
    assert "JAEGER TOOL PROTOCOL:" in rendered
    assert "read_file(path*:string)" in rendered
    assert "<jaeger_tool_calls>" in rendered
    assert "Tool (read_file [c1]) result:" in rendered
    assert "# JaegerAI" in rendered
    assert render_tools_protocol_block([]) == ""


def test_cli_subscription_grok_returns_structured_tool_calls() -> None:
    fake_stdout = (
        '{"type": "assistant", "message": {"content": [{"type": "text", "text": '
        '"<jaeger_tool_calls>[{\\"name\\": \\"read_file\\", \\"arguments\\": {\\"path\\": \\"app.py\\"}}]</jaeger_tool_calls>"}]}}\n'
    )
    fake_proc = MagicMock()
    fake_proc.stdout = io.StringIO(fake_stdout)
    fake_proc.stderr = io.StringIO("")
    fake_proc.returncode = 0
    fake_proc.wait = MagicMock(return_value=0)

    mdl = CliSubscriptionModel("grok:grok-4.7")
    with (
        patch("jaeger_models.cli_subscription._find_binary", return_value="/usr/local/bin/grok"),
        patch("subprocess.Popen", return_value=fake_proc),
    ):
        res = mdl.complete([{"role": "user", "content": "read app.py"}], tools=_SAMPLE_TOOLS)

    assert res["finish_reason"] == "tool_calls"
    assert len(res["tool_calls"]) == 1
    assert res["tool_calls"][0]["name"] == "read_file"
    assert res["tool_calls"][0]["arguments"] == {"path": "app.py"}


def test_antigravity_acp_returns_structured_tool_calls() -> None:
    fake_client = MagicMock()
    fake_client.prompt.return_value = (
        '<jaeger_tool_calls>[{"name": "edit_file", "arguments": {"path": "x.py"}}]</jaeger_tool_calls>',
        {"prompt_tokens": 10, "completion_tokens": 5, "cached_tokens": 0},
    )
    mdl = AntigravityAcpModel("agy-acp:gemini-4-neon-high", client=fake_client)
    res = mdl.complete([{"role": "user", "content": "fix x.py"}], tools=_SAMPLE_TOOLS)
    assert res["finish_reason"] == "tool_calls"
    assert res["tool_calls"][0]["name"] == "edit_file"
    assert res["tool_calls"][0]["arguments"] == {"path": "x.py"}
    assert "JAEGER TOOL PROTOCOL:" in fake_client.prompt.call_args[0][0]
