"""Tests for live token streaming (Codex, Grok, Antigravity stream-json) and warm `agy acp` routing."""

from __future__ import annotations

import io
import json
import threading
from unittest.mock import MagicMock, patch

import pytest

from jaeger_models import (
    AntigravityAcpModel,
    CliSubscriptionModel,
    bind_stream_sink,
    build_default_model,
    estimate_model_pricing,
    infer_provider_key,
    is_cloud_model_id,
)
from jaeger_models.antigravity_cli import parse_agy_stream_line


class _StreamingFakeProc:
    def __init__(self, lines: list[str], *, returncode: int = 0) -> None:
        self.stdout = io.StringIO("\n".join(lines) + "\n")
        self.stderr = io.StringIO("")
        self.returncode = returncode
        self.killed = False

    def wait(self, timeout: float | None = None) -> int:
        return self.returncode

    def kill(self) -> None:
        self.killed = True


def test_parse_agy_stream_line_handles_deltas_and_result() -> None:
    d = parse_agy_stream_line(json.dumps({
        "event": "step_update",
        "step_update": {"step_type": "agent_response", "text_delta": "Hello "},
    }))
    assert d == {"kind": "text", "text": "Hello "}

    r = parse_agy_stream_line(json.dumps({
        "event": "result",
        "result": {"status": "SUCCESS", "response": "Hello world", "usage": {"input_tokens": 50, "output_tokens": 4}},
    }))
    assert r is not None and r["kind"] == "result" and r["usage"]["completion_tokens"] == 4


def test_grok_stream_json_emits_thinking_and_text_deltas_incrementally() -> None:
    lines = [
        json.dumps({"type": "thinking", "subtype": "delta", "text": "Planning...", "timestamp_ms": 1}),
        json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "1, "}]}, "timestamp_ms": 2}),
        json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "2, 3"}]}, "timestamp_ms": 3}),
        # Final summary assistant event without timestamp_ms must not duplicate streamed text.
        json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "1, 2, 3"}]}}),
        json.dumps({"type": "result", "result": "1, 2, 3", "usage": {"input_tokens": 100, "output_tokens": 9}}),
    ]
    proc = _StreamingFakeProc(lines)
    deltas: list[tuple[str, str]] = []
    with patch("jaeger_models.cli_subscription._find_binary", return_value="/bin/grok"), \
         patch("jaeger_models.cli_subscription.subprocess.Popen", return_value=proc):
        with bind_stream_sink(lambda kind, text: deltas.append((kind, text))):
            res = CliSubscriptionModel("grok:grok-4.7").complete([{"role": "user", "content": "Count"}])
    assert res["content"] == "1, 2, 3"
    assert res["usage"]["completion_tokens"] == 9
    assert deltas == [("thinking", "Planning..."), ("text", "1, "), ("text", "2, 3")]


def test_agy_stream_json_emits_incremental_deltas() -> None:
    lines = [
        json.dumps({"event": "step_update", "step_update": {"step_type": "agent_response", "text_delta": "Hi "}}),
        json.dumps({"event": "step_update", "step_update": {"step_type": "agent_response", "text_delta": "Jaeger"}}),
        json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "Hi Jaeger", "usage": {"input_tokens": 20, "output_tokens": 5}}}),
    ]
    proc = _StreamingFakeProc(lines)
    deltas: list[tuple[str, str]] = []
    with patch("jaeger_models.cli_subscription.find_agy_binary", return_value="/bin/agy"), \
         patch("jaeger_models.cli_subscription.subprocess.Popen", return_value=proc):
        with bind_stream_sink(lambda kind, text: deltas.append((kind, text))):
            res = CliSubscriptionModel("agy-gemini:gemini-4-neon-high").complete([{"role": "user", "content": "Greet"}])
    assert res["content"] == "Hi Jaeger"
    assert deltas == [("text", "Hi "), ("text", "Jaeger")]


def test_agy_acp_model_registration_and_mid_thread_switching() -> None:
    assert is_cloud_model_id("agy-acp:gemini-4-neon-high") is True
    assert infer_provider_key("agy-acp:gemini-4-neon-high") == "agy-acp"
    pricing = estimate_model_pricing("agy-acp:gemini-4-neon-high", provider="agy-acp")
    assert pricing.pricing_source == "subscription"
    assert pricing.data_residency == "cloud_standard"
    assert pricing.input_per_mtok_usd == 0.0

    built = build_default_model(model="agy-acp:gemini-4-neon-high")
    assert isinstance(built, AntigravityAcpModel)

    fake_client = MagicMock()
    fake_client.prompt.return_value = ("ACP_OK", {"prompt_tokens": 30, "completion_tokens": 4, "cached_tokens": 0})
    model = AntigravityAcpModel("agy-acp:gemini-4-neon-high", client=fake_client)
    transcript = [
        {"role": "system", "content": "Be direct."},
        {"role": "user", "content": "Turn 1 on ChatGPT"},
        {"role": "assistant", "content": "Answer 1"},
        {"role": "user", "content": "Turn 2 switched to Antigravity ACP"},
    ]
    res = model.complete(transcript)
    assert res["content"] == "ACP_OK"
    assert res["served_model"] == "gemini-4-neon-high"
    prompt_arg = fake_client.prompt.call_args.args[0]
    assert "Turn 1 on ChatGPT" in prompt_arg
    assert "Answer 1" in prompt_arg
    assert "Turn 2 switched to Antigravity ACP" in prompt_arg


def test_agy_acp_respects_cancel_event() -> None:
    cancel = threading.Event()
    cancel.set()
    model = AntigravityAcpModel("agy-acp:gemini-4-neon-high", client=MagicMock())
    from jaeger_models.http_transport import ModelCallCancelled

    with pytest.raises(ModelCallCancelled):
        model.complete([{"role": "user", "content": "Stop immediately"}], cancel_event=cancel)


def test_grok_stream_json_raises_on_native_tool_conflict_and_max_turns() -> None:
    """Never silently return cut-off narration when Grok CLI fires an incompatible built-in tool and aborts."""
    lines = [
        json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "I'll read README.md now."}]}}),
        json.dumps({"type": "tool_call", "subtype": "started", "tool_call": {"readToolCall": {"args": {"path": "README.md"}}}}),
        "Error: max turns reached",
    ]
    proc = _StreamingFakeProc(lines)
    proc.returncode = 1
    with patch("jaeger_models.cli_subscription._find_binary", return_value="/bin/grok"), \
         patch("jaeger_models.cli_subscription.subprocess.Popen", return_value=proc):
        with pytest.raises(RuntimeError, match="cannot run Jaeger tools via Grok CLI"):
            CliSubscriptionModel("grok:grok-4.7").complete([{"role": "user", "content": "Read README.md"}])


@pytest.mark.parametrize("event", [
    {"type": "tool_call", "name": "CreatePlan"},
    {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "CreatePlan"}]}},
    {"type": "assistant", "message": {"content": [{"type": "tool-call", "toolName": "CreatePlan"}]}},
])
def test_grok_native_conflict_survives_final_error(event):
    proc = _StreamingFakeProc([
        json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "Planning"}]}}),
        json.dumps(event),
        json.dumps({"type": "result", "is_error": True, "result": "Turn failed"}),
    ])
    proc.returncode = 0
    with (
        patch("jaeger_models.cli_subscription._find_binary", return_value="/bin/grok"),
        patch("jaeger_models.cli_subscription.subprocess.Popen", return_value=proc),
        pytest.raises(RuntimeError, match="cannot run Jaeger tools via Grok CLI"),
    ):
        CliSubscriptionModel("grok:grok-4.7").complete([{"role": "user", "content": "Build plugin"}])
