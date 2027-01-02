"""Tests for actionable turn error classification (local model slot busy vs provider errors)."""

from __future__ import annotations

from jaeger_gateway.model_failure import provider_failure


def test_local_model_slot_busy_produces_actionable_retryable_message() -> None:
    res = provider_failure(RuntimeError("Local chat model slot unavailable: busy_with:omlx:Qwen3-4B(tier=OWNER_WORK)."))
    assert res["ok"] is False
    assert res["error_code"] == "local_model_busy"
    assert res["retryable"] is True
    assert "local model slot" in res["content"].lower()
    assert "busy_with:" not in res["content"]


def test_grok_tool_interception_is_actionable_without_leaking_provider_output() -> None:
    error = RuntimeError("grok:example cannot run Jaeger tools via Grok CLI (private data)")
    result = provider_failure(error)
    assert result["error_code"] == "grok_tool_conflict"
    assert "Grok CLI" in result["content"]
    assert "private data" not in str(result)
    assert not result["retryable"]
    assert provider_failure(RuntimeError("unrelated"))["error_code"] == "provider_error"
