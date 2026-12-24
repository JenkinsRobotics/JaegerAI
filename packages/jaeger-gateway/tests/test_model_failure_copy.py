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
