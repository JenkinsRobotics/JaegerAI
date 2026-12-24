"""Pure telemetry & skill-context helpers for Jaeger Creative Engineering Benchmark.

Owns:
- Explicit execution status classification (`completed`, `incomplete`, `timed_out`, `failed`).
- Partial tool-call extraction across run rows, results, progress/usage payloads,
  and session message logs so timed-out runs never report bogus `0` tool calls.
- Skill catalog verification (`jaeger-ui-craft` presence/enabled check on `/v1/skills`).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any


def classify_execution_status(status: str, *, timed_out: bool = False) -> str:
    """Map raw Gateway run status + timeout flag into the 4 explicit benchmark states."""
    if timed_out:
        return "timed_out"
    norm = str(status or "").strip().lower()
    if norm in {"completed", "complete", "done"}:
        return "completed"
    if norm in {"incomplete", "loop_halted", "partial", "cancelled", "canceled"}:
        return "incomplete"
    if norm in {"timed_out", "timeout"}:
        return "timed_out"
    return "failed"


def _count_tool_calls_in_mapping(obj: Mapping[str, Any]) -> int:
    best = 0
    for key in ("tool_calls", "tool_events"):
        val = obj.get(key)
        if isinstance(val, list):
            best = max(best, len(val))
        elif isinstance(val, (int, float)) and not isinstance(val, bool):
            best = max(best, int(val))
    for nested_key in ("metrics", "usage", "progress"):
        nested = obj.get(nested_key)
        if not isinstance(nested, Mapping):
            continue
        raw = nested.get("tool_calls")
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            best = max(best, int(raw))
        elif isinstance(raw, list):
            best = max(best, len(raw))
    return best


def extract_tool_call_count(
    row: Mapping[str, Any] | None,
    session_messages: Sequence[Mapping[str, Any]] | None = None,
) -> int:
    """Extract tool call count from run row/result and optional session messages without zeroing on timeout."""
    from_row = 0
    if isinstance(row, Mapping):
        from_row = max(from_row, _count_tool_calls_in_mapping(row))
        result = row.get("result")
        if isinstance(result, Mapping):
            from_row = max(from_row, _count_tool_calls_in_mapping(result))
    from_msgs = 0
    if session_messages:
        tool_role_count = 0
        assistant_tc_count = 0
        for msg in session_messages:
            if not isinstance(msg, Mapping):
                continue
            role = str(msg.get("role") or "").strip().lower()
            mtype = str(msg.get("type") or msg.get("event_type") or "").strip().lower()
            if role == "tool" or mtype in {"tool_call", "tool_result", "tool.start", "tool.complete"}:
                tool_role_count += 1
            tc = msg.get("tool_calls")
            if isinstance(tc, list):
                assistant_tc_count += len(tc)
            elif isinstance(tc, (int, float)) and not isinstance(tc, bool):
                assistant_tc_count += int(tc)
        from_msgs = max(tool_role_count, assistant_tc_count)
    return max(from_row, from_msgs)


def check_skill_in_catalog(skills_payload: Mapping[str, Any], skill_name: str = "jaeger-ui-craft") -> dict[str, Any]:
    """Check whether `skill_name` appears enabled in a Gateway `/v1/skills` payload."""
    items = skills_payload.get("skills") or skills_payload.get("data") or []
    target = skill_name.strip().lower()
    matched: Mapping[str, Any] | None = None
    for item in items:
        if not isinstance(item, Mapping):
            continue
        candidates = (
            str(item.get("name") or ""),
            str(item.get("id") or ""),
            str(item.get("slug") or ""),
            Path(str(item.get("path") or "")).parent.name if item.get("path") else "",
        )
        if any(c.strip().lower() == target for c in candidates if c):
            matched = item
            break
    enabled = bool(matched.get("enabled", True)) if matched is not None else False
    return {
        "verified": bool(matched is not None and enabled),
        "skill_name": skill_name,
        "found": matched is not None,
        "enabled": enabled,
        "version": str(matched.get("version") or "") if matched is not None else "",
        "total_skills": len(items) if isinstance(items, Sequence) else 0,
    }
