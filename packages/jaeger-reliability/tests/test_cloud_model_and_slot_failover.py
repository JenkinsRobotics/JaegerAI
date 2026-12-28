import pytest
from jaeger_reliability.engine import FailoverReason, classify_error
from jaeger_reliability.errors import classify_error_detailed

def test_codex_model_not_supported_triggers_fallback():
    exc = RuntimeError(
        'codex subscription error: {"type":"error","status":400,"error":{"type":"invalid_request_error",'
        '"message":"The \'gpt-6.3-astra\' model is not supported when using Codex with a ChatGPT account.",'
        '"code":"model_not_supported"}}'
    )
    assert classify_error(exc) == FailoverReason.NOT_FOUND.value
    detailed = classify_error_detailed(exc)
    assert detailed.reason == FailoverReason.NOT_FOUND
    assert detailed.should_fallback is True

def test_local_slot_eviction_failure_triggers_fallback():
    exc = RuntimeError(
        "Local model slot unavailable (omlx:LFM3-Omni-2B-MLX-4bit): eviction_failed:omlx:pinned"
    )
    assert classify_error(exc) == FailoverReason.TRANSIENT.value
    detailed = classify_error_detailed(exc)
    assert detailed.reason == FailoverReason.TRANSIENT
    assert detailed.should_fallback is True
