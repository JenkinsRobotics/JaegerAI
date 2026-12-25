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
        '[{"name": "read_file", "arguments": {"path": "README.md"}}]\n'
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


_BAD_BATCH = (
    '<jaeger_tool_calls>[{"name":"write_file","arguments":{"content":"PRIVATE"}},'
    '"id":"w"},{"name":"shell","arguments":{"command":"PRIVATE"}}]</jaeger_tool_calls>'
)


def test_reject_entire_invalid_batch_without_exposing_payload():
    good = '{"name":"shell","id":"s","arguments":{"command":"PRIVATE"}}'
    block = f"<jaeger_tool_calls>[{good}]</jaeger_tool_calls>"
    for raw in (
        _BAD_BATCH, block[:-5], block + _BAD_BATCH, block + block,
        block.replace(good, good + ',{"name":"undeclared","arguments":{}}'),
        block.replace(good, good + ',{"name":"shell","arguments":"bad"}'),
        block.replace(good, good + ',null'),
        block.replace(good, good + ',' + good),
    ):
        text, calls = extract_structured_tool_calls(raw, allowed_names={"write_file", "shell"})
        assert not calls
        assert text and "PRIVATE" not in text and "jaeger_tool_calls" not in text


def test_cli_and_acp_never_return_protocol_as_chat():
    import json

    for tools in (None, [{"name": "write_file"}, {"name": "shell"}]):
        client = MagicMock()
        client.prompt.return_value = (_BAD_BATCH, {})
        acp = AntigravityAcpModel("agy-acp:gemini-4-neon-high", client=client)
        messages = [{"role": "user", "content": "test"}]
        result = acp.complete(messages, tools=tools)
        event = {"type": "assistant", "message": {"content": [{"type": "text", "text": _BAD_BATCH}]}}
        proc = MagicMock(returncode=0, stdout=io.StringIO(json.dumps(event) + "\n"), stderr=io.StringIO())
        proc.wait.return_value = 0
        with (
            patch("jaeger_models.cli_subscription._find_binary", return_value="/usr/local/bin/grok"),
            patch("subprocess.Popen", return_value=proc),
            patch("jaeger_models.cli_subscription._emit_delta") as emit,
        ):
            cli = CliSubscriptionModel("grok:grok-4.7").complete(messages, tools=tools)
        for response in (result, cli):
            assert response["tool_calls"] == []
            assert response["content"] and "PRIVATE" not in response["content"]
            assert "jaeger_tool_calls" not in response["content"]
        assert client.prompt.call_args.kwargs["suppress_tool_tags"]
        assert "PRIVATE" not in str(emit.call_args_list)


def test_only_unquoted_declared_calls_can_dispatch():
    import json

    args = {"content": 'line one\n"quoted" — ✓' * 600}
    batch = [{"name": "write_file", "arguments": args}, {"name": "shell", "arguments": {}}]
    raw = "<jaeger_tool_calls>" + json.dumps(batch) + "</jaeger_tool_calls>"
    names = {"write_file", "shell"}
    text, calls = extract_structured_tool_calls(raw, allowed_names=names)
    assert not text and len(calls) == 2 and calls[0]["arguments"] == args
    for content, allowed in [(raw, set()), (f"```\n{raw}\n```", names), (f"`{raw}`", names)]:
        text, calls = extract_structured_tool_calls(content, allowed_names=allowed)
        assert not calls and "quoted" not in text
