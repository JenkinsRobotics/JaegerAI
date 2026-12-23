"""Optional model features must be negotiated at each provider boundary."""

from __future__ import annotations

import inspect
import logging
from typing import Any

from jaeger_contracts import ModelPort

from .http_transport import check_cancelled

logger = logging.getLogger(__name__)


_NEGOTIATED_OPTIONS = ("cancel_event", "session_id", "prompt_cache_key", "reasoning_effort", "tool_choice")


def complete_model(model: ModelPort, messages: Any, **options: Any) -> Any:
    """Forward optional transport features when supported, without breaking minimal adapters.

    Routing and memory guards accept arbitrary options. Only adapters that declare
    the keyword (or ``**kwargs``) receive optional cache/session/cancellation metadata.
    """
    complete = model.complete
    event = options.get("cancel_event")
    check_cancelled(event)
    try:
        sig = inspect.signature(complete)
    except (TypeError, ValueError):
        sig = None
    for key in _NEGOTIATED_OPTIONS:
        if key not in options:
            continue
        val = options.pop(key)
        if val is None:
            continue
        if sig is None:
            logger.debug("Model adapter has no inspectable signature for %s", key)
            continue
        try:
            sig.bind_partial(**{key: val})
        except TypeError:
            logger.debug("Model adapter does not accept optional keyword %s", key)
        else:
            options[key] = val
    return complete(messages, **options)
