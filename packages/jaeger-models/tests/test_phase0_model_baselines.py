"""Phase 0 red-baseline regressions for JaegerAI model providers, cancellation, and cache stability."""

from __future__ import annotations

from typing import Any

import pytest
from jaeger_models.chat_stream import validate_chat_frame
from jaeger_models.codex_oauth import (
    _parse_completed_response,
    build_codex_responses_body,
)
from jaeger_models.http_transport import ModelCallCancelled
from jaeger_models.omlx import OmlxLocalModel
from jaeger_models.preflight import (
    PreflightGate,
    PreflightGuardedModel,
    ProviderCircuitBreaker,
)
from jaeger_models.providers import AnthropicModel


def test_preflight_circuit_breaker_ignores_user_cancellation() -> None:
    """User Stops (ModelCallCancelled) must never count as provider outages or open the circuit."""
    breaker = ProviderCircuitBreaker(failure_threshold=2, cooldown_s=900.0)
    gate = PreflightGate(circuit_breaker=breaker)

    class _CancellingModel:
        model_id = "codex:gpt-6-sol"

        def complete(self, messages: Any, **_kw: Any) -> dict[str, Any]:
            raise ModelCallCancelled("Owner clicked Stop")

    guarded = PreflightGuardedModel(
        _CancellingModel(),
        gate=gate,
        allow_local_fallback=True,
        local_fallback_model="omlx:Qwen3-4B-Instruct-2507-4bit",
    )

    for _ in range(3):
        with pytest.raises(ModelCallCancelled):
            guarded.complete([{"role": "user", "content": "hi"}])

    assert gate.circuit_breaker.is_open("codex") is None


def test_omlx_local_model_context_window_not_hardcoded_8192(monkeypatch: pytest.MonkeyPatch) -> None:
    """Local oMLX models should default to at least 32K on 32 GB hosts (and >=16K on 16 GB), never 8192."""
    import jaeger_models.local_budget as lb

    monkeypatch.setattr(lb, "host_total_memory_gb", lambda: 32.0)
    model_32 = OmlxLocalModel("omlx:Qwen4-35B-A3B-oQ3e-mtp")
    assert model_32._context_window >= 32768

    monkeypatch.setattr(lb, "host_total_memory_gb", lambda: 16.0)
    model_16 = OmlxLocalModel("omlx:Qwen4-35B-A3B-oQ3e-mtp")
    assert model_16._context_window >= 16384
    assert model_16._context_window > 8192


def test_anthropic_model_merges_parallel_tool_results_and_raises_max_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    """Parallel tool results must merge into a single user message to avoid Anthropic HTTP 400."""
    captured: dict[str, Any] = {}

    def _fake_post_json(url: str, payload: dict[str, Any], **_kw: Any) -> dict[str, Any]:
        captured["payload"] = payload
        return {
            "content": [{"type": "text", "text": "Merged cleanly"}],
            "usage": {"input_tokens": 10, "output_tokens": 5},
        }

    monkeypatch.setattr("jaeger_models.providers._post_json", _fake_post_json)
    model = AnthropicModel("claude-sonnet-4-6", api_key="sk-test")
    model.complete([
        {"role": "user", "content": "Read both files"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "call_1", "name": "read_file", "arguments": {"path": "a.py"}},
                {"id": "call_2", "name": "read_file", "arguments": {"path": "b.py"}},
            ],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": "file a"},
        {"role": "tool", "tool_call_id": "call_2", "content": "file b"},
    ])

    msgs = captured["payload"]["messages"]
    assert len(msgs) == 3, f"Expected 3 alternating turns (user, assistant, merged user); got {len(msgs)}"
    assert msgs[2]["role"] == "user"
    assert isinstance(msgs[2]["content"], list) and len(msgs[2]["content"]) == 2
    assert captured["payload"]["max_tokens"] >= 8192


def test_codex_oauth_emits_prompt_cache_key_and_uses_underscore_raw_key() -> None:
    """Codex OAuth body should support prompt_cache_key and mark malformed args with _raw for repair."""
    body = build_codex_responses_body(
        "gpt-6-sol",
        [{"role": "system", "content": "You are Jaeger."}, {"role": "user", "content": "Hi"}],
        prompt_cache_key="sess_cache_123",
    )
    assert body.get("prompt_cache_key") == "sess_cache_123"

    parsed = _parse_completed_response(
        {
            "model": "gpt-6-sol",
            "output": [{"type": "function_call", "call_id": "c1", "name": "read_file", "arguments": "{bad json"}],
        },
        model_id="codex:gpt-6-sol",
        streamed_text=[],
        streamed_thinking=[],
    )
    assert "_raw" in parsed["tool_calls"][0]["arguments"]


def test_chat_stream_allows_finish_reason_length_without_crashing() -> None:
    """finish_reason='length' should be treated as a truncated completion, not a hard crash."""
    validate_chat_frame({"choices": [{"finish_reason": "length", "delta": {"content": "partial"}}]})
