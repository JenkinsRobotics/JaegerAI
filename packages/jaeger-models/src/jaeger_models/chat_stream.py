"""Validate Chat Completions envelopes before accepting an answer or tools."""

from __future__ import annotations

import json
from collections.abc import Callable, Generator, Iterable, Iterator
from contextlib import closing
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


def validate_chat_frame(frame: Any, *, has_tool_call: bool = False) -> None:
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
        if reason in ("length", "max_tokens") and has_tool_call:
            raise RuntimeError("The model reached its output limit before completing the response.")
        if reason in ("abort", "aborted", "cancelled", "canceled", "error", "failed", "content_filter"):
            raise RuntimeError("The model provider stopped the response with an error.")


class RejectedToolGeneration(RuntimeError):
    """Explicit model-side rejection before any answer or tool was returned."""


def chat_frames(lines: Iterable[str]) -> Iterator[dict[str, Any]]:
    """Keep live deltas but never return an accumulated tool call from a broken stream."""
    choices_seen = False
    saw_tool_call = False
    saw_answer = False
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
        for ch in frame.get("choices") or ():
            if isinstance(ch, dict):
                delta = ch.get("delta")
                msg = ch.get("message")
                if any(isinstance(part, dict) and part.get("content") for part in (delta, msg)):
                    saw_answer = True
                if (isinstance(delta, dict) and delta.get("tool_calls")) or (
                    isinstance(msg, dict) and msg.get("tool_calls")
                ):
                    saw_tool_call = True
        error = frame.get("error")
        if (not saw_tool_call and not saw_answer and isinstance(error, dict)
                and error.get("code") in ("invalid_tool_call", "incomplete_tool_call")):
            raise RejectedToolGeneration("The provider reported a tool generation error.")
        validate_chat_frame(frame, has_tool_call=saw_tool_call)
        choices_seen = choices_seen or bool(frame.get("choices"))
        yield frame
    raise RuntimeError("The model stream ended before the completion marker.")


def read_chat_deltas(
    lines: Generator[str, None, None],
    emit: Callable[[str, str], None],
) -> tuple[list[str], list[str], dict[int, dict[str, Any]], dict[str, Any]]:
    """Release the connection before a router can retain a failed attempt's traceback."""
    content_parts: list[str] = []
    thinking_parts: list[str] = []
    tc_acc: dict[int, dict[str, Any]] = {}
    usage: dict[str, Any] = {}
    with closing(lines):
        for chunk in chat_frames(lines):
            if chunk.get("usage"):
                usage = chunk["usage"]
            choices = chunk.get("choices") or []
            if not choices:
                continue
            delta = choices[0].get("delta") or {}
            th = str(delta.get("reasoning_content") or "")
            if th:
                thinking_parts.append(th)
                emit("thinking", th)
            tx = str(delta.get("content") or "")
            if tx:
                content_parts.append(tx)
                emit("text", tx)
            for tc in delta.get("tool_calls") or []:
                idx = int(tc.get("index", 0))
                slot = tc_acc.setdefault(idx, {"id": "", "name": "", "arguments": []})
                if tc.get("id"):
                    slot["id"] = str(tc["id"])
                fn = tc.get("function") or {}
                if fn.get("name"):
                    slot["name"] += str(fn["name"])
                if "arguments" in fn:
                    fragment = fn["arguments"]
                    if not isinstance(fragment, str):
                        raise RuntimeError("The provider returned invalid streamed tool arguments.")
                    slot["arguments"].append(fragment)
    return content_parts, thinking_parts, tc_acc, usage
