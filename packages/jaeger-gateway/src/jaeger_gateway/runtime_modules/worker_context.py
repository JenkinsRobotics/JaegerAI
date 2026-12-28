"""Bounded, tiered conversation and execution context for delegated workers (F-019)."""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping, Sequence
from typing import Any

logger = logging.getLogger(__name__)

_DEFAULT_MAX_TOTAL_CHARS = 8_000
_DEFAULT_RECENT_COUNT = 16
_DEFAULT_MAX_RECENT_MSG_CHARS = 900
_DEFAULT_MAX_SUMMARY_CHARS = 2_400
_DEFAULT_SUMMARY_LINE_CHARS = 220

_SIGNAL_RE = re.compile(
    r"(?:/[\w./-]+|`[^`]+`|\b(?:must|never|always|require|constraint|decision|error|failed|fix|file|path|port|token|branch|commit|test|spec|url|http)\b)",
    re.IGNORECASE,
)


def _normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _clip_head_tail(text: str, max_chars: int) -> str:
    clean = text.strip()
    if len(clean) <= max_chars:
        return clean
    if max_chars <= 24:
        return clean[:max_chars]
    head = int(max_chars * 0.65)
    tail = max_chars - head - 9
    if tail < 20:
        return clean[: max_chars - 3] + "..."
    return f"{clean[:head].rstrip()} [...] {clean[-tail:].lstrip()}"


def _extract_summary_line(role: str, content: str, max_chars: int = _DEFAULT_SUMMARY_LINE_CHARS) -> str:
    lines = [ln.strip() for ln in content.splitlines() if ln.strip()]
    if not lines:
        return ""
    chosen = lines[0]
    if len(lines) > 1:
        signal_lines = [ln for ln in lines[1:] if _SIGNAL_RE.search(ln)]
        if signal_lines:
            chosen = f"{chosen} | {signal_lines[0]}"
    return f"- [{role}] {_clip_head_tail(_normalize_ws(chosen), max_chars)}"


def _summarize_older_messages(
    older: Sequence[tuple[str, str]],
    *,
    max_summary_chars: int = _DEFAULT_MAX_SUMMARY_CHARS,
) -> str:
    if not older or max_summary_chars <= 80:
        return ""
    header = f"[Earlier Thread Summary ({len(older)} messages)]"
    budget = max_summary_chars - len(header) - 2

    n = len(older)
    scored: list[tuple[int, int, str]] = []
    seen_lines: set[str] = set()
    for idx, (role, content) in enumerate(older):
        line = _extract_summary_line(role, content)
        if not line or line in seen_lines:
            continue
        seen_lines.add(line)
        score = 0
        if idx < 2:
            score += 30
        if idx >= n - 2:
            score += 15
        if role == "user":
            score += 20
        if _SIGNAL_RE.search(content):
            score += 15
        scored.append((score, idx, line))

    selected: list[tuple[int, str]] = []
    used = 0
    for _score, idx, line in sorted(scored, key=lambda item: (-item[0], item[1])):
        cost = len(line) + 1
        if used + cost > budget:
            continue
        selected.append((idx, line))
        used += cost

    if not selected:
        return ""
    selected.sort(key=lambda item: item[0])
    omitted = len(older) - len(selected)
    body_lines = [line for _, line in selected]
    if omitted > 0:
        note = f"- (... {omitted} additional earlier message(s) condensed)"
        if used + len(note) + 1 <= budget:
            body_lines.append(note)
    return header + "\n" + "\n".join(body_lines)


def build_bounded_history_context(
    messages: Sequence[Mapping[str, Any]],
    *,
    max_total_chars: int = _DEFAULT_MAX_TOTAL_CHARS,
    recent_count: int = _DEFAULT_RECENT_COUNT,
    max_recent_msg_chars: int = _DEFAULT_MAX_RECENT_MSG_CHARS,
    max_summary_chars: int = _DEFAULT_MAX_SUMMARY_CHARS,
    drop_last: bool = False,
    skip_trailing_duplicate: str = "",
) -> str:
    """Build a bounded, tiered conversation history (summary of older + recent verbatim)."""
    filtered: list[tuple[str, str]] = []
    for msg in messages:
        if not isinstance(msg, Mapping):
            continue
        meta = msg.get("metadata")
        if isinstance(meta, Mapping) and meta.get("status") == "running":
            continue
        role = str(msg.get("role") or "user").strip()
        if role not in ("user", "assistant", "tool", "system"):
            continue
        content = str(msg.get("content") or "").strip()
        if not content:
            continue
        filtered.append((role, content))

    if drop_last and filtered:
        filtered = filtered[:-1]
    elif skip_trailing_duplicate and filtered:
        norm_dup = _normalize_ws(skip_trailing_duplicate)
        if norm_dup and _normalize_ws(filtered[-1][1]) == norm_dup:
            filtered = filtered[:-1]

    if not filtered:
        return ""

    recent_limit = max(1, int(recent_count))
    older = filtered[:-recent_limit] if len(filtered) > recent_limit else []
    recent = filtered[-recent_limit:]

    summary_block = _summarize_older_messages(
        older,
        max_summary_chars=min(max_summary_chars, max(0, max_total_chars // 2)),
    )

    recent_budget = max_total_chars - (len(summary_block) + 2 if summary_block else 0)
    recent_lines: list[str] = []
    used = 0
    for role, content in reversed(recent):
        formatted = f"{role}: {_clip_head_tail(content, max_recent_msg_chars)}"
        cost = len(formatted) + 1
        if used + cost > recent_budget:
            remaining = recent_budget - used - len(role) - 3
            if remaining >= 80 and not recent_lines:
                recent_lines.append(f"{role}: {_clip_head_tail(content, remaining)}")
            break
        recent_lines.append(formatted)
        used += cost
    recent_lines.reverse()

    sections: list[str] = []
    if summary_block:
        sections.append(summary_block)
    if recent_lines:
        if summary_block:
            sections.append("[Recent Messages]\n" + "\n".join(recent_lines))
        else:
            sections.append("\n".join(recent_lines))

    out = "\n\n".join(sections).strip()
    if len(out) > max_total_chars:
        out = out[:max_total_chars].rstrip()
    return out


def build_session_worker_context(
    store: Any,
    session_id: str,
    *,
    current_task: str = "",
    drop_last: bool = False,
    fetch_limit: int = 80,
    max_total_chars: int = _DEFAULT_MAX_TOTAL_CHARS,
    recent_count: int = _DEFAULT_RECENT_COUNT,
    max_recent_msg_chars: int = _DEFAULT_MAX_RECENT_MSG_CHARS,
    max_summary_chars: int = _DEFAULT_MAX_SUMMARY_CHARS,
) -> str:
    """Load bounded history from a stored session for a delegated worker."""
    if store is None or not session_id or not callable(getattr(store, "list_messages", None)):
        return ""
    try:
        rows = list(store.list_messages(session_id, limit=fetch_limit, latest=True) or [])
    except Exception:  # noqa: BLE001 - missing history must not break worker setup
        logger.debug("Could not load session %s for worker context", session_id, exc_info=True)
        return ""
    if not rows:
        return ""
    return build_bounded_history_context(
        rows,
        max_total_chars=max_total_chars,
        recent_count=recent_count,
        max_recent_msg_chars=max_recent_msg_chars,
        max_summary_chars=max_summary_chars,
        drop_last=drop_last,
        skip_trailing_duplicate=current_task,
    )


def build_prior_execution_trace(
    messages: Sequence[Mapping[str, Any]],
    *,
    max_entries: int = 16,
    max_entry_chars: int = 900,
    max_summary_chars: int = 1_800,
    max_total_chars: int = 6_000,
) -> list[str]:
    """Build a bounded, tiered execution trace for completed/resumed subagents."""
    filtered: list[tuple[str, str]] = []
    for m in messages:
        if not isinstance(m, Mapping):
            continue
        role = str(m.get("role") or "").strip()
        if role not in ("user", "assistant", "tool"):
            continue
        txt = str(m.get("content") or "").strip()
        if txt:
            filtered.append((role, txt))
    if not filtered:
        return []

    older = filtered[:-max_entries] if len(filtered) > max_entries else []
    recent = filtered[-max_entries:]

    trace: list[str] = []
    used = 0
    if older:
        summary = _summarize_older_messages(
            older,
            max_summary_chars=min(max_summary_chars, max_total_chars // 2),
        )
        if summary:
            trace.append(summary)
            used += len(summary) + 1

    recent_entries: list[str] = []
    for role, txt in reversed(recent):
        entry = f"[{role}] {_clip_head_tail(txt, max_entry_chars)}"
        cost = len(entry) + 1
        if used + cost > max_total_chars:
            break
        recent_entries.append(entry)
        used += cost
    recent_entries.reverse()
    trace.extend(recent_entries)
    return trace
