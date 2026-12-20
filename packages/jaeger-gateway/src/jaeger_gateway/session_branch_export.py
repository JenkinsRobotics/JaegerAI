"""Session branch lineage and multi-session export for the Gateway (parity row H49).

Adapted from Hermes Agent (NousResearch/hermes-agent, MIT) by way of ~/GitHub/jaeger-0.0.9:
``modules/hermes_cli/session_export.py`` (JSONL / Markdown renderers and the user-prompts filter)
and the lineage naming used by ``tui_gateway/methods_session_branch.py`` (``next_title_in_lineage``).
Rewritten against Jaeger's session store rows; nothing here imports or launches Hermes.
See THIRD_PARTY_NOTICES.md and licenses/Hermes-Agent-MIT.txt.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import json
import re
import threading
import time
from datetime import datetime, timezone
from typing import Any, Iterable, Iterator, Literal, Mapping

ExportFormat = Literal["jsonl", "markdown"]

_EXPORT_FORMATS: dict[str, ExportFormat] = {"jsonl": "jsonl", "markdown": "markdown", "md": "markdown"}
_ONLY_ALIASES = {"user", "prompts", "user-prompts", "user_prompts"}
_NUMBERED_TITLE_RE = re.compile(r"^(.*?) #(\d+)$")
MAX_EXPORT_SESSIONS = 100
LINEAGE_SCAN_LIMIT = 2000


def normalize_export_format(fmt: str | None) -> ExportFormat:
    value = _EXPORT_FORMATS.get((fmt or "jsonl").strip().lower())
    if value is None:
        raise ValueError(f"Unsupported session export format: {fmt}")
    return value


def normalize_export_only(only: str | None) -> str | None:
    if only is None or not only.strip():
        return None
    if only.strip().lower() in _ONLY_ALIASES:
        return "user-prompts"
    raise ValueError(f"Unsupported session export filter: {only}")


def _iso(value: Any) -> str | None:
    try:
        ts = float(value)
    except (TypeError, ValueError):
        logger.debug("handled exception in session_branch_export", exc_info=True)
        return None
    if ts <= 0:
        return None
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _title(session: Mapping[str, Any]) -> str:
    return str(session.get("title") or session.get("session_id") or "Untitled")


def _heading(value: str) -> str:
    return " ".join(str(value).split()) or "Untitled"


def _fenced(text: str) -> str:
    fence = "```"
    while fence in text:
        fence += "`"
    return f"{fence}text\n{text}\n{fence}"


def iter_user_prompt_records(sessions: Iterable[Mapping[str, Any]]) -> Iterator[dict[str, Any]]:
    """One record per user prompt, for review, memory ingestion or a prompt library."""
    for session in sessions:
        sid = str(session.get("session_id") or "")
        for message in session.get("messages") or []:
            if str(message.get("role") or "") != "user":
                continue
            content = str(message.get("content") or "")
            if not content.strip():
                continue
            yield {
                "session_id": sid,
                "session_title": _title(session),
                "message_id": message.get("id"),
                "created_at": _iso(message.get("created_at")),
                "content": content,
            }


def render_sessions_export(sessions: Iterable[Mapping[str, Any]], *, fmt: str = "jsonl", only: str | None = None) -> str:
    """Render sessions (each a store row plus a ``messages`` list) as JSONL or Markdown.

    JSONL with no filter writes one full session object per line; ``only=user-prompts`` switches the
    unit to one prompt record per line.
    """
    session_list = [dict(s) for s in sessions]
    export_format = normalize_export_format(fmt)
    prompts_only = normalize_export_only(only) == "user-prompts"
    if export_format == "jsonl":
        rows: Iterable[Mapping[str, Any]] = iter_user_prompt_records(session_list) if prompts_only else session_list
        lines = [json.dumps(row, ensure_ascii=False, default=str) for row in rows]
        return ("\n".join(lines) + "\n") if lines else ""
    single = len(session_list) == 1
    out: list[str] = []
    if not single:
        out += ["# " + ("User prompts export" if prompts_only else "Jaeger sessions export"), ""]
    level = 1 if single else 2
    for session in session_list:
        head = "#" * level
        if prompts_only:
            out.append(f"{head} User prompts for {_heading(_title(session))}")
        else:
            out.append(f"{head} Session: {_heading(_title(session))}")
        out.append(f"- Session ID: {session.get('session_id', '')}")
        if started := _iso(session.get("created_at")):
            out.append(f"- Started: {started}")
        meta = session.get("metadata") if isinstance(session.get("metadata"), Mapping) else {}
        if meta.get("forked_from"):
            out.append(f"- Branched from: {meta.get('forked_from')}")
        out.append("")
        sub = "#" * (level + 1)
        if prompts_only:
            for record in iter_user_prompt_records([session]):
                stamp = f" ({record['created_at']})" if record.get("created_at") else ""
                out += [f"{sub} Prompt{stamp}", _fenced(record["content"]), ""]
        else:
            for message in session.get("messages") or []:
                role = str(message.get("role") or "unknown").capitalize()
                stamp = _iso(message.get("created_at"))
                out += [f"{sub} {role}" + (f" ({stamp})" if stamp else ""), str(message.get("content") or ""), ""]
    if prompts_only and not any(True for _ in iter_user_prompt_records(session_list)):
        out += ["_No user prompts found._", ""]
    while out and out[-1] == "":
        out.pop()
    return "\n".join(out) + "\n"


def next_branch_title(base_title: str, existing_titles: Iterable[str]) -> str:
    """Next title in a lineage: "Plan" -> "Plan #2" -> "Plan #3" (the unnumbered original counts as #1)."""
    clean = " ".join(str(base_title or "").split()) or "Branch"
    match = _NUMBERED_TITLE_RE.match(clean)
    base = match.group(1) if match else clean
    numbers = [1]
    for title in existing_titles:
        found = _NUMBERED_TITLE_RE.match(str(title or ""))
        if found and found.group(1).lower() == base.lower():
            numbers.append(int(found.group(2)))
    return f"{base} #{max(numbers) + 1}"[:160]


def _summary(row: Mapping[str, Any]) -> dict[str, Any]:
    meta = row.get("metadata") if isinstance(row.get("metadata"), Mapping) else {}
    out = {
        "session_id": row.get("session_id"),
        "title": row.get("title"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }
    if meta.get("forked_at_message_id") is not None:
        out["forked_at_message_id"] = meta.get("forked_at_message_id")
    return out


def session_lineage(store: Any, session_id: str, *, scan_limit: int = LINEAGE_SCAN_LIMIT) -> dict[str, Any] | None:
    """Parent chain (nearest first) and direct branches of a session, from ``metadata.forked_from``."""
    session = store.get_session(session_id)
    if session is None:
        return None
    ancestors: list[dict[str, Any]] = []
    seen = {session_id}
    current = session
    while True:
        meta = current.get("metadata") if isinstance(current.get("metadata"), Mapping) else {}
        parent_id = str(meta.get("forked_from") or "")
        if not parent_id or parent_id in seen or len(ancestors) >= 50:
            break
        seen.add(parent_id)
        parent = store.get_session(parent_id)
        if parent is None:
            ancestors.append({"session_id": parent_id, "missing": True})
            break
        ancestors.append(_summary(parent))
        current = parent
    children = [
        _summary(row)
        for row in store.list_sessions(limit=scan_limit)
        if isinstance(row.get("metadata"), Mapping) and str(row["metadata"].get("forked_from") or "") == session_id
    ]
    children.sort(key=lambda r: float(r.get("created_at") or 0))
    return {
        "ok": True,
        "session": _summary(session),
        "parent": ancestors[0] if ancestors else None,
        "ancestors": ancestors,
        "children": children,
    }


class BranchIdempotency:
    """Remembers ``idempotency_key -> branch session id`` so a retried branch returns the same child."""

    def __init__(self, ttl_seconds: float = 600.0, max_keys: int = 512) -> None:
        self._ttl = float(ttl_seconds)
        self._max = int(max_keys)
        self._keys: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()

    def get(self, key: str, *, now: float | None = None) -> str | None:
        now = time.time() if now is None else now
        with self._lock:
            hit = self._keys.get(key)
            if hit is None:
                return None
            if now - hit[1] > self._ttl:
                self._keys.pop(key, None)
                return None
            self._keys[key] = (hit[0], now)
            return hit[0]

    def put(self, key: str, session_id: str, *, now: float | None = None) -> None:
        now = time.time() if now is None else now
        with self._lock:
            self._keys[key] = (session_id, now)
            if len(self._keys) > self._max:
                for old in sorted(self._keys, key=lambda k: self._keys[k][1])[: len(self._keys) - self._max]:
                    self._keys.pop(old, None)


__all__ = [
    "BranchIdempotency",
    "MAX_EXPORT_SESSIONS",
    "iter_user_prompt_records",
    "next_branch_title",
    "normalize_export_format",
    "normalize_export_only",
    "render_sessions_export",
    "session_lineage",
]
