"""Translate provider failures into actionable receipts without exposing response bodies."""

from __future__ import annotations

import re
from typing import Any
from urllib.error import URLError

from jaeger_loop import RecoveryInterruptedError
from jaeger_models import FallbackReason, classify_provider_error

from jaeger_models.http_transport import ModelCallCancelled

from .stream import StaleWriterError

_MESSAGES = {
    "local_model_required": "This offline request needs a local model. Select an on-device model and retry.",
    "offline_vision": "Image analysis is unavailable for offline tasks. Send the request as text.",

    "model_unavailable": "The selected model is unavailable. Install it or choose an available model in Settings.",
    "credentials": "The provider rejected access. Check your credentials and model permissions in Settings.",
    "rate_limit": "The provider rate limit was reached. Wait before retrying.",
    "provider_offline": "The model provider is offline. Check the connection or start the local service, then retry.",
    "provider_timeout": "The model provider timed out. Check the service and retry.",
    "provider_busy": "The model provider is temporarily unavailable. Retry later.",
    "local_model_busy": "The local model slot is currently busy with another heavy model turn. Wait a moment and retry, or switch to a cloud model.",
    "quota": "The provider quota is exhausted. Check your account limits before retrying.",
    "provider_error": "The model request failed. Check the selected model and provider settings.",
    "setup_required": "Choose a model in setup before starting a chat.",
}


def failure(code: str) -> dict[str, Any]:
    message = _MESSAGES[code]
    return {
        "ok": False,
        "verdict": "error",
        "error": message,
        "content": message,
        "error_code": code,
        "retryable": code
        in {"rate_limit", "provider_offline", "provider_timeout", "provider_busy", "local_model_busy"},
    }


def provider_failure(exc: Exception) -> dict[str, Any]:
    cause = exc.__cause__ or exc
    text = str(exc)
    status = getattr(cause, "code", None) or getattr(exc, "status_code", None)
    reason = classify_provider_error(
        text, status_code=status if isinstance(status, int) else None
    )
    if re.search(r"local (?:chat )?model slot unavailable|busy_with:", text, re.IGNORECASE):
        return failure("local_model_busy")
    if status in (401, 403) or re.search(
        r"\b403\b|invalid_api_key|missing.credentials", text, re.IGNORECASE
    ):
        return failure("credentials")
    if (
        isinstance(cause, (FileNotFoundError, ImportError))
        or status in (404, 410)
        or re.search(
            r"\b(404|410)\b|no longer available|model .*not found", text, re.IGNORECASE
        )
    ):
        return failure("model_unavailable")
    if isinstance(cause, URLError):
        cause = cause.reason
    if (
        isinstance(cause, TimeoutError)
        or status in (408, 504)
        or re.search(r"timed?\s*out", text, re.IGNORECASE)
    ):
        return failure("provider_timeout")
    if (
        isinstance(cause, OSError)
        and not status
        or re.search(
            r"connection (refused|reset|dropped)|provider offline|network is unreachable",
            text,
            re.IGNORECASE,
        )
    ):
        return failure("provider_offline")
    code = {
        FallbackReason.SIGNED_OUT: "credentials",
        FallbackReason.MODEL_MISSING: "model_unavailable",
        FallbackReason.NOT_STARTING: "model_unavailable",
        FallbackReason.USAGE_LIMIT: "quota",
        FallbackReason.OUT_OF_CREDITS: "quota",
        FallbackReason.RATE_LIMITED: "rate_limit",
        FallbackReason.OVERLOADED: "provider_busy",
    }.get(reason, "provider_error")
    return failure(code)


class ProviderFailed(RuntimeError):
    def __init__(self, exc: Exception):
        self.result = provider_failure(exc)
        super().__init__(self.result["error"])


class ProviderBoundary:
    """Innermost middleware. Allow existing provider recovery, cancellation and fencing."""

    def on_model_call(self, ctx, call_next):
        try:
            return call_next(ctx)
        except (RecoveryInterruptedError, StaleWriterError, ModelCallCancelled):
            raise
        except (RuntimeError, OSError, ValueError, ImportError) as exc:
            raise ProviderFailed(exc) from exc

    def on_tool_call(self, ctx, tool_name, arguments, call_next):
        return call_next(tool_name, arguments)
