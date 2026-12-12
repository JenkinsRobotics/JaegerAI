"""Optional model features must be negotiated at each provider boundary."""

from __future__ import annotations

import inspect
import logging
from typing import Any

from jaeger_contracts import ModelPort

logger = logging.getLogger(__name__)


def complete_model(model: ModelPort, messages: Any, **options: Any) -> Any:
    """Forward cancellation when supported, without retrying a submitted request.

    Routing and memory guards accept arbitrary options. Only the final adapter
    knows whether its provider can consume a cancellation event.
    """
    complete = model.complete
    event = options.pop("cancel_event", None)
    if event is not None:
        try:
            inspect.signature(complete).bind_partial(cancel_event=event)
        except (TypeError, ValueError):
            logger.debug("Model adapter has no inspectable cancel_event keyword")
        else:
            options["cancel_event"] = event
    return complete(messages, **options)
