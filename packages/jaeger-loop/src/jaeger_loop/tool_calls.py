"""Normalize model tool proposals before putting them into the transcript."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from jaeger_models.structured_tools import proposal_fields
from jaeger_reliability.engine import repair_arguments
from jaeger_tools.arg_coercion import extract_tool_call


def normalize_tool_calls(
    raw: object, *, step: int, used_ids: set[str], issued_ids: set[str], allow_repair: bool,
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return [], {}

    calls: list[dict[str, Any]] = []
    errors: dict[str, str] = {}
    batch_ids: dict[str, dict[str, Any]] = {}
    for index, item in enumerate(raw):
        item = item if isinstance(item, Mapping) else {}
        try:
            provider_id, name, args = proposal_fields(item, allow_omitted=True)
        except ValueError:
            provider_id, name, args = None, None, None
        provider_id = provider_id.strip() if isinstance(provider_id, str) else ""
        if isinstance(args, Mapping) and set(args) == {"_raw"}:
            args = args["_raw"]
        if isinstance(args, str):
            try:
                args = repair_arguments(str(name or ""), args) if allow_repair else json.loads(args)
            except ValueError:
                args = None

        error = ""
        if not isinstance(name, str) or not name.strip():
            name = "invalid_tool_call"
            error = "Tool call omitted its name."
        try:
            if not isinstance(args, Mapping) or "_raw" in args:
                raise ValueError("Invalid argument object")
            args = dict(args)
            json.dumps(args, allow_nan=False)
        except (TypeError, ValueError):
            args = {}
            error = "Tool arguments must be a valid JSON object."
        payload = {"name": name.strip(), "arguments": args}

        previous = batch_ids.get(provider_id)
        if previous is not None:
            if error or any(previous[key] != value for key, value in payload.items()):
                errors[previous["id"]] = "Provider reused one call ID for conflicting tool proposals."
            continue
        if provider_id in issued_ids:
            error = "Provider replayed a tool call ID already received in this turn."

        call_id = provider_id
        if not call_id or call_id in used_ids:
            call_id = f"call_{step}_{index}"
            while call_id in used_ids:
                call_id += "_"
        used_ids.add(call_id)
        call = {"id": call_id, **payload}
        calls.append(call)
        if provider_id:
            issued_ids.add(provider_id)
            batch_ids[provider_id] = call
        if error:
            errors[call_id] = error
    return calls, errors


_BRIDGE = frozenset({"tool_call", "tool_search", "tool_describe"})


def unwrap_bridge_calls(
    calls: list[dict[str, Any]], visible: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Turn a tool_call bridge proposal into a direct call when its target is already visible.

    Some local models (Qwen templates wrap every call in <tool_call> tags) route even
    direct tools through the bridge. Recording the real tool keeps evidence checks
    ("did a test run succeed after the last edit?") and the transcript accurate. Only
    targets the model could already call directly are unwrapped, so nothing gains
    reach: execution still goes through the same tool port, middlewares and policy.
    """
    schemas = {
        str(t["name"]): (t.get("schema") or t.get("parameters") or {})
        for t in visible
        if isinstance(t, Mapping) and t.get("name") and str(t["name"]) not in _BRIDGE
    }
    if not schemas:
        return calls
    out: list[dict[str, Any]] = []
    for call in calls:
        if call.get("name") == "tool_call" and isinstance(call.get("arguments"), Mapping):
            target, args, err = extract_tool_call(call["arguments"], schemas)
            if not err and target in schemas:
                call = {**call, "name": target, "arguments": args}
        out.append(call)
    return out


def maybe_retry_tool_parse_error(
    loop: Any,
    ctx: Any,
    resp: Mapping[str, Any],
    *,
    step: int,
    total_steps: int,
    parse_retries: int,
) -> int | None:
    """Queue an in-turn correction prompt when `<jaeger_tool_calls>` JSON fails to parse."""
    parse_err = str(resp.get("tool_call_parse_error") or "").strip()
    if not parse_err or parse_retries >= 2 or step >= total_steps:
        return None
    attempt = parse_retries + 1
    loop._emit("turn.tool_parse_retry", {"step": step, "attempt": attempt, "error": parse_err})
    ctx.messages.pop()
    ctx.messages.append({
        "role": "user",
        "content": (
            f"TOOL CALL FORMAT ERROR ({parse_err}). No tools were executed. "
            "Re-emit a single valid <jaeger_tool_calls> JSON array now. "
            "For large file writes, split into smaller write_file/edit_file calls or ensure all quotes, "
            "backslashes, and newlines are properly JSON-escaped."
        ),
    })
    return attempt


def unique_adjacent_reads(calls: list[dict[str, Any]], errors: Mapping[str, str]) -> list[dict[str, Any]]:
    """Coalesce consecutive identical file reads in one proposal before charging the budget."""
    result = []
    previous = None
    for call in calls:
        args = call["arguments"]
        key = None
        if call["name"] == "read_file" and call["id"] not in errors and args.get("path"):
            key = json.dumps(args, sort_keys=True)
        if key is None or key != previous:
            result.append(call)
        previous = key
    return result
