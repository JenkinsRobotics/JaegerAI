"""Voice target session resolution and spoken Teammate addressing."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

_LEAD_PREFIX_RE = re.compile(
    r"^(?:(?:hey|hi|ok|okay),?\s+)?(?:jaeger|jager|yeager)\s*[,:\-]?\s*",
    re.IGNORECASE,
)

_TEAMMATE_DIRECTIVE_RE = re.compile(
    r"^(?:ask|bring\s+in|loop\s+in|have)\s+([a-z][a-z0-9_\-]{1,31})\b(?:\s+(?:to|about|for))?\s*[,:\-]?\s*(.*)$",
    re.IGNORECASE,
)

_NON_TEAMMATE_WORDS = frozenset({
    "me",
    "us",
    "you",
    "him",
    "her",
    "them",
    "it",
    "this",
    "that",
    "the",
    "a",
    "an",
    "my",
    "our",
    "something",
    "anything",
    "someone",
})


def parse_spoken_teammate_directive(
    transcript: str,
    *,
    known_teammates: Iterable[str] | None = None,
) -> tuple[str | None, str]:
    """Parse spoken directives like 'ask Ares to check the logs' or 'bring in Ares'.

    Returns (teammate_id, cleaned_transcript). If no directive matches,
    returns (None, original_trimmed_transcript).
    """
    raw = (transcript or "").strip()
    if not raw:
        return None, ""
    stripped = _LEAD_PREFIX_RE.sub("", raw).strip()
    match = _TEAMMATE_DIRECTIVE_RE.match(stripped)
    if not match:
        return None, raw
    candidate = match.group(1).strip().lower()
    if candidate in _NON_TEAMMATE_WORDS:
        return None, raw
    if known_teammates is not None:
        allowed = {str(t).strip().lower() for t in known_teammates if str(t).strip()}
        if allowed and candidate not in allowed:
            return None, raw
    rest = match.group(2).strip()
    return candidate, rest or raw


def resolve_voice_target_session(
    *,
    store: Any | None = None,
    requested_session_id: str | None = None,
    default_agent_id: str = "jaeger",
) -> tuple[str, int]:
    """Resolve the active conversation (session_id, generation) for the Lead dispatcher."""
    req = (requested_session_id or "").strip()
    if req:
        gen = _read_session_generation(store, req)
        return req, gen

    if store is not None:
        active_fn = getattr(store, "get_active_session_for_agent", None)
        if callable(active_fn):
            rec = active_fn(default_agent_id)
            if isinstance(rec, dict) and rec.get("id"):
                sid = str(rec["id"])
                return sid, int(rec.get("generation", 0) or 0)
        list_fn = getattr(store, "list_sessions", None)
        if callable(list_fn):
            try:
                rows = list_fn(limit=20)
            except TypeError:
                rows = list_fn()
            if isinstance(rows, list):
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    state = str(row.get("lifecycle_state") or row.get("state") or "active").lower()
                    if state in ("retired", "archived", "deleted"):
                        continue
                    sid = str(row.get("id") or row.get("session_id") or "").strip()
                    if sid:
                        return sid, int(row.get("generation", 0) or 0)
    return "default", 0


def _read_session_generation(store: Any | None, session_id: str) -> int:
    if store is None:
        return 0
    getter = getattr(store, "get_session", None)
    if callable(getter):
        rec = getter(session_id)
        if isinstance(rec, dict):
            return int(rec.get("generation", 0) or 0)
    return 0


__all__ = [
    "parse_spoken_teammate_directive",
    "resolve_voice_target_session",
]
