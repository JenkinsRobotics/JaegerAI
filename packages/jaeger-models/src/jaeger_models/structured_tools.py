"""Provider-neutral structured tool-calling protocol for CLI & ACP subscription models.

Ensures every Jaeger subscription backend (`grok:`, `agy-gemini:`, `agy-claude:`,
`agy-acp:`, `claude:`, `gemini-cli:`, and `codex:` CLI fallback) participates in
Jaeger's `AgentLoop`, `TurnDiffTracker`, and `TaskConvergenceController` rather
than returning `tool_calls: []` and bypassing Jaeger's safety/verification harness.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from typing import Any, Mapping, Sequence

logger = logging.getLogger(__name__)

_TOOL_CALLS_BLOCK_RE = re.compile(
    r"<jaeger_tool_calls>\s*(.*?)\s*</jaeger_tool_calls>",
    re.DOTALL | re.IGNORECASE,
)
_FENCE_RE = re.compile(r"^```(?:json)?\s*\n?(.*?)\n?```$", re.DOTALL | re.IGNORECASE)


def tool_schema_names(tools: Sequence[Mapping[str, Any]] | None) -> set[str]:
    """Return normalized tool names declared in OpenAI- or flat-format tool schemas."""
    names: set[str] = set()
    for item in tools or ():
        if not isinstance(item, Mapping):
            continue
        fn = item.get("function") if isinstance(item.get("function"), Mapping) else item
        name = str(fn.get("name") or "").strip()
        if name:
            names.add(name)
    return names


def render_tools_protocol_block(tools: Sequence[Mapping[str, Any]] | None) -> str:
    """Render a compact, deterministic tool catalog + `<jaeger_tool_calls>` wire protocol."""
    if not tools:
        return ""
    lines = [
        "JAEGER TOOL PROTOCOL:",
        "You have direct access to Jaeger's workspace tools below.",
        "When you need to inspect files, edit code, or run verification commands, respond with ONE block:",
        "<jaeger_tool_calls>",
        '[{"name": "<tool_name>", "arguments": {<json_args>}}]',
        "</jaeger_tool_calls>",
        "Rules:",
        "- CRITICAL: Do NOT invoke any native/built-in CLI tools (shell, edit_file, read_file, etc. from your host CLI). ONLY request tools by emitting a <jaeger_tool_calls> JSON block.",
        "- Emit ONLY valid JSON inside <jaeger_tool_calls>...</jaeger_tool_calls> using exact declared tool names.",
        "- You may batch multiple read-only tool calls in one array.",
        "- Do NOT fabricate tool outputs. Wait for [Tool result] messages before continuing.",
        "- When finished (no more tool calls needed), reply normally in plain text without <jaeger_tool_calls>.",
        "",
        "Declared tools:",
    ]
    for item in tools:
        if not isinstance(item, Mapping):
            continue
        fn = item.get("function") if isinstance(item.get("function"), Mapping) else item
        name = str(fn.get("name") or "").strip()
        if not name:
            continue
        desc = " ".join(str(fn.get("description") or "").split())[:140]
        params = fn.get("parameters") if isinstance(fn.get("parameters"), Mapping) else {}
        props = params.get("properties") if isinstance(params.get("properties"), Mapping) else {}
        required = set(params.get("required") or []) if isinstance(params.get("required"), list) else set()
        arg_specs: list[str] = []
        for pname, pinfo in list(props.items())[:10]:
            ptype = str(pinfo.get("type") or "any") if isinstance(pinfo, Mapping) else "any"
            mark = "*" if pname in required else ""
            arg_specs.append(f"{pname}{mark}:{ptype}")
        sig = f"({', '.join(arg_specs)})" if arg_specs else "()"
        lines.append(f"- {name}{sig}: {desc}" if desc else f"- {name}{sig}")
    return "\n".join(lines)


def format_assistant_tool_calls(tool_calls: Sequence[Mapping[str, Any]]) -> str:
    """Serialize prior assistant tool calls so multi-step CLI transcripts retain causality."""
    compact: list[dict[str, Any]] = []
    for tc in tool_calls:
        if not isinstance(tc, Mapping):
            continue
        fn = tc.get("function") if isinstance(tc.get("function"), Mapping) else tc
        name = str(fn.get("name") or "").strip()
        if not name:
            continue
        raw_args = fn.get("arguments")
        if isinstance(raw_args, str):
            try:
                args = json.loads(raw_args)
            except ValueError:
                args = {"raw": raw_args}
        elif isinstance(raw_args, Mapping):
            args = dict(raw_args)
        else:
            args = {}
        entry: dict[str, Any] = {"name": name, "arguments": args}
        if tc.get("id"):
            entry["id"] = str(tc["id"])
        compact.append(entry)
    if not compact:
        return ""
    return "<jaeger_tool_calls>\n" + json.dumps(compact, ensure_ascii=False) + "\n</jaeger_tool_calls>"


def proposal_fields(entry: Mapping[str, Any], *, allow_omitted: bool = False) -> tuple[Any, Any, Any]:
    """Read a single structured proposal, never infer a call from conversational text.

    Native call arrays and the explicit CLI envelope share this boundary. The
    Responses item ID is distinct from the call ID used for the tool result.
    """
    nested = [key for key in ("function", "functionCall", "function_call") if key in entry]
    if len(nested) > 1 or (nested and any(k in entry for k in ("name", "arguments", "args", "input"))):
        raise ValueError("Ambiguous tool envelope")
    body = entry[nested[0]] if nested else entry
    if not isinstance(body, Mapping):
        raise ValueError("Expected a function object")
    keys = [key for key in ("arguments", "args", "input") if key in body]
    if len(keys) > 1:
        raise ValueError("Conflicting tool arguments")
    if "input" in keys and entry.get("type") != "tool_use":
        raise ValueError("Expected a tool_use block")
    cid = entry.get("call_id") or entry.get("id") or body.get("id")
    if cid is not None and not isinstance(cid, str):
        raise ValueError("Invalid tool call identifier")
    args = body[keys[0]] if keys else ({} if allow_omitted else None)
    return cid, body.get("name"), args


def _normalize_call_entry(entry: Any, allowed_names: set[str] | None) -> dict[str, Any] | None:
    if not isinstance(entry, Mapping):
        return None
    cid, raw_name, raw_args = proposal_fields(entry)
    name = raw_name.strip() if isinstance(raw_name, str) else ""
    if not name:
        return None
    if allowed_names is not None and name not in allowed_names:
        logger.debug("Ignoring undeclared structured tool call %r", name)
        return None
    if isinstance(raw_args, str):
        raw_args = _decode_json(raw_args)
    if not isinstance(raw_args, Mapping):
        return None
    args = dict(raw_args)
    call_id = str(cid or "").strip() or f"call_{uuid.uuid4().hex[:12]}"
    return {"id": call_id, "name": name, "arguments": args}


def extract_structured_tool_calls_with_error(
    content: str,
    *,
    allowed_names: set[str] | None = None,
) -> tuple[str, list[dict[str, Any]], str | None]:
    """Validate the entire response before releasing any call or showing prose.

    Returns ``(cleaned_text, tool_calls, parse_error)``. ``parse_error`` is ``None``
    when the response had no tool block or parsed cleanly.
    """
    low = (content or "").lower()
    if _OPEN_TAG not in low and _CLOSE_TAG not in low:
        return content, [], None
    # One envelope per turn. Never repair ambiguous commands or keep a valid subset.
    match = _TOOL_CALLS_BLOCK_RE.search(content)
    if not match or low.count(_OPEN_TAG) != 1 or low.count(_CLOSE_TAG) != 1:
        return _INVALID_BATCH, [], "Expected exactly one <jaeger_tool_calls>...</jaeger_tool_calls> block."
    # Allow surrounding progress prose but reject Markdown code examples.
    before, after = content[:match.start()], content[match.end():]
    if before.rstrip().endswith("`") or after.lstrip().startswith("`"):
        return _INVALID_BATCH, [], "Do not wrap <jaeger_tool_calls> inside backticks or Markdown code fences."
    if before.count("```") % 2 or before.count("~~~") % 2:
        return _INVALID_BATCH, [], "Do not place <jaeger_tool_calls> inside an open Markdown code fence."
    inner = match.group(1).strip()
    fence = _FENCE_RE.fullmatch(inner)
    calls: list[dict[str, Any]] = []
    ids: set[str] = set()
    try:
        payload = _decode_json(fence.group(1) if fence else inner)
        items = payload if isinstance(payload, list) else [payload]
        if not items:
            return _INVALID_BATCH, [], "The <jaeger_tool_calls> JSON array was empty."
        for item in items:
            call = _normalize_call_entry(item, allowed_names)
            if call is None:
                return _INVALID_BATCH, [], "Tool call entry was missing a declared tool name or valid arguments object."
            if call["id"] in ids:
                return _INVALID_BATCH, [], f"Duplicate tool call id {call['id']!r}."
            ids.add(call["id"])
            calls.append(call)
    except (ValueError, RecursionError) as exc:
        return _INVALID_BATCH, [], f"Invalid JSON inside <jaeger_tool_calls>: {exc}"
    parts = (before, after)
    return "\n".join(part.strip() for part in parts if part.strip()), calls, None


def extract_structured_tool_calls(
    content: str,
    *,
    allowed_names: set[str] | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Validate the entire response before releasing any call or showing prose."""
    cleaned, calls, _err = extract_structured_tool_calls_with_error(content, allowed_names=allowed_names)
    return cleaned, calls


_OPEN_TAG = "<jaeger_tool_calls>"
_CLOSE_TAG = "</jaeger_tool_calls>"
_INVALID_BATCH = "I couldn't read the tool request. I didn't run any of those actions. Please retry."


def _decode_json(text: str) -> Any:
    def unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("Duplicate JSON key")
        return obj

    def reject_constant(value: str) -> None:
        raise ValueError("Invalid JSON constant")

    return json.loads(text, object_pairs_hook=unique_keys, parse_constant=reject_constant)


class ToolTagStreamFilter:
    """Streaming prose filter that suppresses `<jaeger_tool_calls>...</jaeger_tool_calls>` from live UI deltas.

    Normal prose chunks emit immediately with zero added latency; only a trailing prefix that could
    begin `<jaeger_tool_calls>` (case-insensitive) is buffered until resolved, and everything inside
    a tool-call block is held silently so raw XML/JSON never flashes in chat.
    """

    def __init__(self, *, enabled: bool = True) -> None:
        self._enabled = bool(enabled)
        self._in_tag = False
        self._buf = ""

    @staticmethod
    def _partial_tag_suffix_len(text: str, tag: str) -> int:
        low = text.lower()
        max_check = min(len(low), len(tag) - 1)
        for length in range(max_check, 0, -1):
            if low.endswith(tag[:length]):
                return length
        return 0

    def feed(self, chunk: str) -> str:
        """Consume a streamed text delta and return only safe user-visible prose."""
        if not chunk:
            return ""
        if not self._enabled:
            return chunk
        data = self._buf + chunk
        self._buf = ""
        out: list[str] = []
        while data:
            low = data.lower()
            if not self._in_tag:
                idx = low.find(_OPEN_TAG)
                if idx != -1:
                    if idx > 0:
                        out.append(data[:idx])
                    self._in_tag = True
                    data = data[idx + len(_OPEN_TAG) :]
                    continue
                hold = self._partial_tag_suffix_len(data, _OPEN_TAG)
                if hold:
                    if hold < len(data):
                        out.append(data[:-hold])
                    self._buf = data[-hold:]
                else:
                    out.append(data)
                break
            close_idx = low.find(_CLOSE_TAG)
            if close_idx != -1:
                self._in_tag = False
                data = data[close_idx + len(_CLOSE_TAG) :]
                continue
            hold = self._partial_tag_suffix_len(data, _CLOSE_TAG)
            self._buf = data[-hold:] if hold else ""
            break
        return "".join(out)

    def flush(self) -> str:
        """Flush any non-tag trailing prose at stream end."""
        if not self._enabled or not self._buf:
            self._buf = ""
            return ""
        if self._in_tag:
            self._buf = ""
            return ""
        rem = self._buf
        self._buf = ""
        return rem


__all__ = [
    "ToolTagStreamFilter",
    "extract_structured_tool_calls",
    "extract_structured_tool_calls_with_error",
    "format_assistant_tool_calls",
    "render_tools_protocol_block",
    "tool_schema_names",
]