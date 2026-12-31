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
        "Local model slot unavailable (omlx:Ministral-3-3B-Instruct-2512-4bit): eviction_failed:omlx:pinned"
    )
    assert classify_error(exc) == FailoverReason.TRANSIENT.value
    detailed = classify_error_detailed(exc)
    assert detailed.reason == FailoverReason.TRANSIENT
    assert detailed.should_fallback is True





@pytest.mark.parametrize(
    "message",
    [
        "File does not exist: /Users/x/notes.txt",
        "session sess_123 does not exist",
        "The requested session does not exist or has expired",
        "path does not exist",
        "tool 'foo' does not exist",
        "does not exist",
    ],
)
def test_unrelated_does_not_exist_is_not_model_not_found(message):
    assert classify_error(RuntimeError(message)) != FailoverReason.NOT_FOUND.value


def test_missing_file_exception_is_not_model_not_found():
    assert classify_error(FileNotFoundError(2, "No such file or directory", "/tmp/report.md")) != FailoverReason.NOT_FOUND.value


def test_model_does_not_exist_is_still_model_not_found():
    exc = RuntimeError("The model `gpt-x` does not exist or you do not have access to it.")
    assert classify_error(exc) == FailoverReason.NOT_FOUND.value
