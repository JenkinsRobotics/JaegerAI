"""Only re-request a rejected local generation before any visible answer or tool."""
import json
import threading

import pytest
from jaeger_models import providers
from jaeger_models.omlx import OmlxLocalModel

TOOLS = [{"name": "read_file", "description": "Read one file", "parameters": {"type": "object"}}]


def frame(**delta):
    return "data: " + json.dumps({"choices": [{"delta": delta}]})


def rejected(code="invalid_tool_call"):
    return "data: " + json.dumps({"error": {"code": code, "message": "untrusted private details"}})


def generate(monkeypatch, responses, calls, *, cancel=None, tools=TOOLS):
    def post(url, payload, **kwargs):
        calls.append(payload)
        yield from responses[len(calls) - 1]

    monkeypatch.setattr(providers, "_post_stream_lines", post)
    with providers.bind_stream_sink(lambda *_: None):
        return OmlxLocalModel("test", base_url="http://127.0.0.1:8000").complete(
            [{"role": "user", "content": "Read the file"}], tools=tools, cancel_event=cancel,
        )


@pytest.mark.parametrize("code", ["invalid_tool_call", "incomplete_tool_call"])
def test_reissues_once_without_replaying_any_arguments(monkeypatch, code):
    calls = []
    read = {"index": 0, "id": "fresh", "function": {"name": "read_file", "arguments": '{"path":"one"}'}}
    result = generate(monkeypatch, [[rejected(code)], [frame(tool_calls=[read]), "data: [DONE]"]], calls)
    assert len(calls) == 2 and len(calls[0]["messages"]) == 1
    assert "JSON" in calls[1]["messages"][-1]["content"]
    assert "private details" not in str(calls[1])
    assert result["tool_calls"][0]["arguments"] == {"path": "one"}


@pytest.mark.parametrize("lines", [
    [frame(tool_calls=[{"index": 0, "function": {"name": "write_file"}}]), rejected()],
    [frame(content="already visible"), rejected()], [rejected("rate_limit")],
])
def test_no_retry_after_partial_delivery_or_other_error(monkeypatch, lines):
    calls = []
    with pytest.raises(RuntimeError):
        generate(monkeypatch, [lines], calls)
    assert len(calls) == 1


def test_retry_is_bounded_and_respects_cancellation_and_tool_policy(monkeypatch):
    stop = threading.Event()
    stop.set()
    for event, tools, count in [(None, TOOLS, 2), (stop, TOOLS, 0), (None, [], 1)]:
        calls = []
        with pytest.raises(RuntimeError):
            generate(monkeypatch, [[rejected()]] * count, calls, cancel=event, tools=tools)
        assert len(calls) == count


def test_cancel_during_rejected_generation_prevents_second_call(monkeypatch):
    stop = threading.Event()
    calls = []

    def response():
        stop.set()
        yield rejected()

    with pytest.raises(RuntimeError):
        generate(monkeypatch, [response()], calls, cancel=stop)
    assert len(calls) == 1
