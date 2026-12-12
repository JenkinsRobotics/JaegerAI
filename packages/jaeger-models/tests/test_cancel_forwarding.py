"""A wrapper with **kwargs cannot promise cancellation on behalf of its provider."""

from threading import Event

import pytest
from jaeger_models.router import ModelRouter, StickyFallbackModel


class Legacy:
    name = "local"

    def complete(self, messages, *, tools):
        return {"content": "one", "tools": tools}


class Cancellable:
    name = "local"

    def complete(self, messages, *, tools, cancel_event):
        return {"content": "one", "tools": tools, "event": cancel_event}


@pytest.mark.parametrize("adapter", [ModelRouter, StickyFallbackModel])
@pytest.mark.parametrize("provider", [Legacy, Cancellable])
def test_forward_only_supported_cancellation(adapter, provider):
    token = Event()
    model = adapter(primary=provider())
    result = model.complete([], cancel_event=token, tools=["read_file"])
    assert result["content"] == "one" and result["tools"] == ["read_file"]
    assert result.get("event") is (token if provider is Cancellable else None)
