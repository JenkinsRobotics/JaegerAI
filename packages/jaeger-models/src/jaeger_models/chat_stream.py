"""Validate Chat Completions envelopes before accepting an answer or tools."""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from typing import Any


def chat_tool_arguments(raw: Any) -> dict[str, Any]:
    """Decode only complete objects. A partial write must never enter argument repair."""
    try:
        args = json.loads(raw) if isinstance(raw, str) else raw
        if isinstance(args, dict) and "_raw" not in args:
            json.dumps(args, allow_nan=False)
            return args
    except (TypeError, ValueError):
        raise RuntimeError("The provider returned invalid tool arguments.") from None
    raise RuntimeError("The provider returned invalid tool arguments.")


def validate_chat_frame(frame: Any) -> None:
    """An HTTP 200 can still contain an error, including after partial output."""
    if not isinstance(frame, dict):
        raise TypeError("Invalid chat response.")
    if frame.get("error") is not None or frame.get("type") == "error":
        error = frame.get("error")
        if isinstance(error, dict) and error.get("omlx_code") in (
            "prefill_memory_aborted", "prefill_memory_exceeded",
        ):
            raise RuntimeError(
                "oMLX stopped because of memory pressure. Free memory or select a smaller model before retrying."
            )
        # Provider messages may contain request fragments or internal paths.
        raise RuntimeError("The model provider returned an error before completing its response.")
    choices = frame.get("choices", [])
    if not isinstance(choices, list) or not all(isinstance(item, dict) for item in choices):
        raise RuntimeError("Invalid chat response choices.")
    for choice in choices:
        reason = choice.get("finish_reason")
        if reason in ("length", "max_tokens"):
            raise RuntimeError("The model reached its output limit before completing the response.")
        if reason in ("abort", "aborted", "cancelled", "canceled", "error", "failed", "content_filter"):
            raise RuntimeError("The model provider stopped the response with an error.")


def chat_frames(lines: Iterable[str]) -> Iterator[dict[str, Any]]:
    """Keep live deltas but never return an accumulated tool call from a broken stream."""
    choices_seen = False
    for line in lines:
        if line.startswith("event:") and line[6:].strip().lower() in (
            "error", "failed", "response.error", "response.failed", "response.incomplete",
        ):
            raise RuntimeError("The model stream reported an error.")
        if not line.startswith("data:"):
            continue
        body = line[5:].strip()
        if not body:
            continue
        if body == "[DONE]":
            if not choices_seen:
                raise RuntimeError("The model stream contained no choices.")
            return
        frame = json.loads(body)
        validate_chat_frame(frame)
        choices_seen = choices_seen or bool(frame.get("choices"))
        yield frame
    raise RuntimeError("The model stream ended before the completion marker.")
