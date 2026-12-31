"""Canonical human-facing session filtering & Hermes-parity non-destructive auto-archive.

Ensures Nexus WebUI (`GET /v1/sessions`) and the Hermes iOS/macOS bridge (`GET /api/sessions`
and `session.list`) present the exact same active conversation list while soft-archiving
idle (>= 3 days) and automated probe/watchdog/benchmark sessions without deleting data.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Any, Mapping

from .store_db import AGENT_SESSION_ID, MAIN_CHAT_SESSION_ID, TEST_LOG_SESSION_ID

logger = logging.getLogger(__name__)

#: Sources excluded from human session pickers (mirrors Hermes `INTERNAL_LISTING_SOURCES`).
INTERNAL_LISTING_SOURCES: frozenset[str] = frozenset({
    "oneshot",
    "tool",
    "kanban",
    "cron",
    "subagent",
    "eval",
    "benchmark",
    "youtube_kb",
    "hermes_dispatcher",
    "autonomous_briefing",
    "agent_to_agent",
    "bot_dm",
})

_INTERNAL_ID_PREFIXES: tuple[str, ...] = (
    "sess_job_",
    "sess_bot_",
    "sess_subagent_",
    "sess_auto_",
    "sess_agent_",
)
_INTERNAL_EXACT_IDS: frozenset[str] = frozenset({AGENT_SESSION_ID, TEST_LOG_SESSION_ID})
_HUMAN_CHAT_KINDS: frozenset[str] = frozenset({"", "chat", "agent_chat"})

#: Automated probe, watchdog, benchmark, and release-verification session titles (soft-archived, never deleted).
AUTOMATED_PROBE_TITLE_RE = re.compile(
    r"(^watchdog check\.)|"
    r"(^deploy check:)|"
    r"(^reply (?:only )?with (?:just|exact|exactly|the single word|[A-Z]{2}\s+followed by)\b)|"
    r"(^bench-\d+$)|"
    r"(^parity-smoke-test$)|"
    r"(^\[P\d+\]\s+(?:live release verification|unattended autonomous))|"
    r"(\bpersona (?:live )?(?:check|verify|verification)\b)|"
    r"(\blive persona (?:check|verify|verification)\b)|"
    r"(^live antigravity .* verification$)|"
    r"(^--help$)",
    re.IGNORECASE,
)


def is_automated_probe_session(row: Mapping[str, Any]) -> bool:
    """True when *row* is a short automated watchdog/verification/benchmark probe."""
    md = _meta(row)
    if md.get("qualification"):
        return True
    raw_count = row.get("message_count")
    if raw_count is not None and int(raw_count) > 6:
        return False
    title = str(row.get("title") or "").strip()
    return bool(title and AUTOMATED_PROBE_TITLE_RE.search(title))


def _persisted_archive_days(store: Any) -> float | None:
    """Read persisted `sessions.archive_days` from Gateway `nexus_preferences` when available."""
    if store is None or not hasattr(store, "_connect"):
        return None
    try:
        with store._connect() as conn:  # noqa: SLF001
            row = conn.execute("SELECT payload FROM nexus_preferences WHERE id=1").fetchone()
        if not row:
            return None
        prefs = json.loads(row[0])
        if not isinstance(prefs, Mapping):
            return None
        sessions_cfg = prefs.get("sessions")
        if not isinstance(sessions_cfg, Mapping):
            return None
        raw_days = sessions_cfg.get("archive_days")
        if isinstance(raw_days, bool) or not isinstance(raw_days, (int, float)):
            return None
        return max(0.0, float(raw_days))
    except Exception:
        logger.debug("Could not read persisted sessions.archive_days", exc_info=True)
        return None


def default_auto_archive_days(store: Any = None) -> float:
    persisted = _persisted_archive_days(store)
    if persisted is not None:
        return persisted
    raw = os.environ.get("JAEGER_SESSION_AUTO_ARCHIVE_DAYS", "3").strip()
    try:
        val = float(raw)
    except ValueError:
        return 3.0
    return max(0.0, val)


def _meta(row: Mapping[str, Any]) -> Mapping[str, Any]:
    md = row.get("metadata")
    return md if isinstance(md, Mapping) else {}


def is_session_archived(row: Mapping[str, Any]) -> bool:
    md = _meta(row)
    return bool(row.get("archived") or md.get("archived") or row.get("status") == "archived")


def is_session_pinned(row: Mapping[str, Any]) -> bool:
    if isinstance(row.get("pinned"), bool):
        return bool(row["pinned"])
    return bool(_meta(row).get("pinned") is True)


def is_group_room_carrier(row: Mapping[str, Any]) -> bool:
    md = _meta(row)
    if md.get("source") == "bot_room" or md.get("room_id") or md.get("hermes_room"):
        return True
    if md.get("kind") == "group" or md.get("group_id"):
        return True
    sid = str(row.get("session_id") or "")
    if sid.startswith(("group", "sess_group_")):
        return True
    return "· group only" in str(row.get("title") or "").lower()


def is_human_chat_session(
    row: Mapping[str, Any],
    *,
    include_internal: bool = False,
    include_groups: bool = False,
    include_external: bool = False,
) -> bool:
    """True when *row* belongs in the human 1:1 conversation rail (WebUI & iOS)."""
    sid = str(row.get("session_id") or "")
    if not sid:
        return False
    md = _meta(row)
    src = str(md.get("source") or "").strip().lower()
    if not include_external and src == "external_channel":
        return False
    if not include_groups and is_group_room_carrier(row):
        return False
    if include_internal:
        return True
    if sid in _INTERNAL_EXACT_IDS or sid.startswith(_INTERNAL_ID_PREFIXES):
        return False
    if md.get("internal") is True or md.get("hidden") is True:
        return False
    if src in INTERNAL_LISTING_SOURCES or is_automated_probe_session(row):
        return False
    kind = str(row.get("kind") or md.get("kind") or "").strip().lower()
    if include_groups and (kind == "group" or is_group_room_carrier(row)):
        return True
    return kind in _HUMAN_CHAT_KINDS


def _auto_archive_reason(
    row: Mapping[str, Any],
    *,
    idle_days: float,
    now_ts: float,
    empty_draft_grace_s: float = 3600.0,
) -> str | None:
    sid = str(row.get("session_id") or "")
    if not sid or sid in {MAIN_CHAT_SESSION_ID, AGENT_SESSION_ID, TEST_LOG_SESSION_ID}:
        return None
    if sid.startswith(_INTERNAL_ID_PREFIXES) or sid.startswith("sess_phone_home_") or is_group_room_carrier(row):
        return None
    if is_session_archived(row) or is_session_pinned(row):
        return None
    if str(row.get("status") or "").lower() in ("running", "streaming", "busy", "working"):
        return None
    md = _meta(row)
    if md.get("internal") is True or md.get("hidden") is True or md.get("is_dispatcher") is True:
        return None
    updated_at = float(row.get("updated_at") or row.get("created_at") or now_ts)
    age_s = max(0.0, now_ts - updated_at)
    msg_count = int(row.get("message_count") or 0)
    title = str(row.get("title") or "").strip()

    if msg_count == 0 and age_s >= empty_draft_grace_s:
        return "empty_draft"
    if md.get("qualification") or (msg_count <= 6 and AUTOMATED_PROBE_TITLE_RE.search(title)):
        return "automated_probe"
    if idle_days > 0 and age_s >= idle_days * 86400.0:
        return "idle_timeout"
    return None


def auto_archive_sessions(
    store: Any,
    *,
    idle_days: float | None = None,
    now: float | None = None,
) -> list[str]:
    """Non-destructively soft-archive stale idle (>= idle_days) and automated probe sessions.

    Preserves 100% of stored messages, FTS5 search index, and original `updated_at` timestamps.
    Exempts `sess_jaeger_chat`, pinned sessions, running turns, and group rooms.
    """
    eff_days = default_auto_archive_days(store) if idle_days is None else float(idle_days)
    now_ts = time.time() if now is None else float(now)
    dispatch_id = getattr(store, "dispatch_id", MAIN_CHAT_SESSION_ID)
    rows = store.list_sessions_with_counts(limit=500, include_archived=False)
    candidates: list[tuple[str, str]] = []
    for row in rows:
        if row.get("session_id") == dispatch_id:
            continue
        reason = _auto_archive_reason(row, idle_days=eff_days, now_ts=now_ts)
        if reason is not None:
            candidates.append((str(row["session_id"]), reason))
    if not candidates:
        return []

    archived_ids: list[str] = []
    with store._lock, store._connect() as conn:  # noqa: SLF001
        for sid, reason in candidates:
            srow = conn.execute(
                "SELECT status, metadata_json FROM sessions WHERE session_id = ?",
                (sid,),
            ).fetchone()
            if srow is None or str(srow["status"] or "") == "running":
                continue
            meta = json.loads(srow["metadata_json"] or "{}")
            if meta.get("pinned") is True or meta.get("archived") is True:
                continue
            meta["archived"] = True
            meta["auto_archived"] = True
            meta["auto_archive_reason"] = reason
            conn.execute(
                "UPDATE sessions SET status = 'archived', metadata_json = ? WHERE session_id = ?",
                (json.dumps(meta), sid),
            )
            archived_ids.append(sid)
    return archived_ids


def list_aligned_web_sessions(
    store: Any,
    *,
    limit: int,
    visibility: Any,
    archived_mode: str = "exclude",
    include_internal: bool = False,
    include_external: bool = False,
    include_groups: bool = False,
) -> list[dict[str, Any]]:
    """Return human conversations for `/v1/sessions` aligned 1:1 with iOS `/api/sessions`."""
    dispatch_id = getattr(store, "dispatch_id", MAIN_CHAT_SESSION_ID)
    include_arch = archived_mode != "exclude"
    out: list[dict[str, Any]] = []
    offset = 0
    while len(out) < limit:
        batch = store.list_sessions_with_counts(
            limit=200,
            offset=offset,
            include_archived=include_arch,
            include_external=include_external,
            visibility=visibility,
        )
        if not batch:
            break
        for row in batch:
            is_group = is_group_room_carrier(row)
            if is_group and "· group only" in str(row.get("title") or "").lower():
                continue
            if not is_human_chat_session(
                row,
                include_internal=include_internal,
                include_groups=include_groups,
                include_external=include_external,
            ):
                continue
            is_arch = is_session_archived(row)
            if archived_mode == "exclude" and is_arch:
                continue
            if archived_mode == "only" and not is_arch:
                continue
            enriched = dict(row)
            enriched["pinned"] = is_session_pinned(row)
            enriched["archived"] = is_arch
            enriched["is_dispatch"] = row.get("session_id") == dispatch_id
            if is_group:
                enriched["is_group"] = True
                md = _meta(row)
                if isinstance(md.get("agent_ids"), list):
                    enriched["agent_ids"] = list(md["agent_ids"])
            out.append(enriched)
            if len(out) >= limit:
                break
        if len(batch) < 200 or offset >= 2000:
            break
        offset += len(batch)
    return out
