"""Do not hand incomplete provider responses to the tool loop."""

import json

import pytest
from jaeger_models import providers


def event(data):
    return "data: " + json.dumps(data)


CALL = event({"choices": [{"delta": {"tool_calls": [
    {"index": 0, "function": {"name": "write_file", "arguments": '{"path":"partial"}'}},
]}}]})
MEMORY = {"error": {"message": "sensitive backend details", "omlx_code": "prefill_memory_aborted"}}


def complete(monkeypatch, lines):
    monkeypatch.setattr(providers, "_post_stream_lines", lambda *a, **kw: (line for line in lines))
    with providers.bind_stream_sink(lambda *_: None):
        return providers.OpenAICompatModel("local").complete([])


@pytest.mark.parametrize(("lines", "reason"), [
    ([CALL], "stream ended"),
    ([CALL, event(MEMORY), "data: [DONE]"], "memory"),
    ([event({"error": {"message": "sensitive backend details"}}), "data: [DONE]"], "error"),
    ([CALL, event({"choices": [{"finish_reason": "error"}]}), "data: [DONE]"], "error"),
    ([CALL, event({"choices": [{"finish_reason": "length"}]}), "data: [DONE]"], "limit"),
    ([event({"choices": []}), "data: [DONE]"], "no choices"),
])
def test_error_does_not_turn_into_empty_success_or_dispatch_a_partial_call(monkeypatch, lines, reason):
    with pytest.raises(RuntimeError, match=reason) as error:
        complete(monkeypatch, lines)
    assert "sensitive" not in str(error.value)


def test_complete_call_preserves_usage_after_keepalive(monkeypatch):
    result = complete(monkeypatch, [
        ": ping", event({"choices": []}), CALL,
        event({"choices": [], "usage": {"prompt_tokens": 42}}), "data: [DONE]",
    ])
    assert result["tool_calls"][0]["arguments"] == {"path": "partial"}
    assert result["usage"]["prompt_tokens"] == 42


def test_non_streaming_error_is_not_blank_text(monkeypatch):
    monkeypatch.setattr(providers, "_post_json", lambda *a, **kw: MEMORY)
    with pytest.raises(RuntimeError, match="memory"):
        providers.OpenAICompatModel("local").complete([])


@pytest.mark.parametrize("failure", ["error", "response.failed", "response.incomplete"])
def test_named_error_never_releases_buffered_calls(monkeypatch, failure):
    with pytest.raises(RuntimeError, match="error"):
        complete(monkeypatch, [CALL, f"event: {failure}", event({"message": "failed"}), "data: [DONE]"])


@pytest.mark.parametrize("arguments", [
    '{"path":"demo.py","content":"half"', '["bad"]', '{"_raw":"{}"}', 'null', 'false',
])
def test_corrupt_argument_payload_cannot_be_repaired_into_a_write(monkeypatch, arguments):
    function = {"name": "write_file", "arguments": arguments}
    chunk = event({"choices": [{"delta": {"tool_calls": [{"index": 1, "function": function}]}}]})
    with pytest.raises(RuntimeError, match="arguments"):
        complete(monkeypatch, [CALL, chunk, "data: [DONE]"])
    reply = {"choices": [{"message": {"tool_calls": [{"function": function}]}}]}
    monkeypatch.setattr(providers, "_post_json", lambda *a, **kw: reply)
    with pytest.raises(RuntimeError, match="arguments"):
        providers.OpenAICompatModel("local").complete([])


def test_split_valid_argument_json_is_assembled_before_validation(monkeypatch):
    parts = [
        {"name": "write_file", "arguments": '{"path":"demo.py","content":"half'},
        {"arguments": ' and half"}'},
    ]
    frames = [event({"choices": [{"delta": {"tool_calls": [{"index": 0, "function": fn}]}}]}) for fn in parts]
    out = complete(monkeypatch, ["event: message", *frames, "data: [DONE]"])
    assert out["tool_calls"][0]["arguments"]["content"] == "half and half"
