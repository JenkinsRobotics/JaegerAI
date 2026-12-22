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


def _normalize_call_entry(entry: Any, allowed_names: set[str] | None) -> dict[str, Any] | None:
    if not isinstance(entry, Mapping):
        return None
    fn = entry.get("function") if isinstance(entry.get("function"), Mapping) else entry
    name = str(fn.get("name") or "").strip()
    if not name:
        return None
    if allowed_names is not None and name not in allowed_names:
        logger.debug("Ignoring undeclared structured tool call %r", name)
        return None
    raw_args = fn.get("arguments")
    if raw_args is None:
        raw_args = entry.get("args")
    if isinstance(raw_args, str):
        try:
            parsed_args = json.loads(raw_args)
        except ValueError:
            logger.debug("Could not parse string arguments for structured tool %s", name, exc_info=True)
            parsed_args = {}
        args = dict(parsed_args) if isinstance(parsed_args, Mapping) else {}
    elif isinstance(raw_args, Mapping):
        args = dict(raw_args)
    else:
        args = {}
    call_id = str(entry.get("id") or "").strip() or f"call_{uuid.uuid4().hex[:12]}"
    return {"id": call_id, "name": name, "arguments": args}


def extract_structured_tool_calls(
    content: str,
    *,
    allowed_names: set[str] | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Extract `<jaeger_tool_calls>` JSON blocks from model output into canonical ToolCalls.

    Returns ``(cleaned_text, tool_calls)``. Non-matching or malformed blocks leave text intact.
    """
    if not content or "<jaeger_tool_calls>" not in content.lower():
        return content, []

    calls: list[dict[str, Any]] = []
    consumed_spans: list[tuple[int, int]] = []
    for match in _TOOL_CALLS_BLOCK_RE.finditer(content):
        inner = match.group(1).strip()
        fence = _FENCE_RE.match(inner)
        if fence:
            inner = fence.group(1).strip()
        try:
            payload = json.loads(inner)
        except ValueError:
            logger.debug("Malformed JSON inside <jaeger_tool_calls> block", exc_info=True)
            continue
        items = payload if isinstance(payload, list) else ([payload] if isinstance(payload, Mapping) else [])
        block_calls: list[dict[str, Any]] = []
        for item in items:
            norm = _normalize_call_entry(item, allowed_names)
            if norm is not None:
                block_calls.append(norm)
        if block_calls:
            calls.extend(block_calls)
            consumed_spans.append(match.span())

    if not calls:
        return content, []

    parts: list[str] = []
    cursor = 0
    for start, end in consumed_spans:
        parts.append(content[cursor:start])
        cursor = end
    parts.append(content[cursor:])
    cleaned = "\n".join(p.strip() for p in parts if p.strip()).strip()
    return cleaned, calls


__all__ = [
    "extract_structured_tool_calls",
    "format_assistant_tool_calls",
    "render_tools_protocol_block",
    "tool_schema_names",
]
