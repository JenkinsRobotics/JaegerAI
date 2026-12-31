"""Session write fence: lifecycle/generation gating and Lead-only user-channel enforcement."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from ..store_db import AGENT_SESSION_ID, MAIN_CHAT_SESSION_ID, TEST_LOG_SESSION_ID

LEAD_AGENT_IDS: frozenset[str] = frozenset({"", "jaeger", "lead", "dispatcher", "orchestrator"})
NON_LEAD_SOURCES: frozenset[str] = frozenset(
    {"worker", "subagent", "specialist", "teammate", "bot", "peer", "bot_dm", "worker_report"}
)


@dataclass(frozen=True, slots=True)
class WriteFenceResult:
    """Typed outcome of a session write-fence check."""

    allowed: bool
    status_code: int = 200
    error: str = ""
    detail: str = ""


def _extract_writer_generation(
    generation: int | None,
    metadata: Mapping[str, Any] | None,
) -> int | None:
    if type(generation) is int:
        return generation
    if isinstance(metadata, Mapping):
        for key in ("generation", "execution_generation"):
            val = metadata.get(key)
            if type(val) is int:
                return val
    return None


def is_user_chat_session(store: Any, session_id: str, session_row: Mapping[str, Any] | None) -> bool:
    """True when session_id is a user-facing chat channel where only the Lead may speak."""
    sid = str(session_id or "").strip()
    if not sid or sid in (AGENT_SESSION_ID, TEST_LOG_SESSION_ID):
        return False
    dispatch_sid = str(getattr(store, "dispatch_id", MAIN_CHAT_SESSION_ID) or MAIN_CHAT_SESSION_ID)
    if sid in (MAIN_CHAT_SESSION_ID, dispatch_sid):
        return True
    if session_row is None:
        return False
    if bool(session_row.get("is_dispatch")):
        return True
    md = session_row.get("metadata") if isinstance(session_row.get("metadata"), Mapping) else {}
    if md.get("kind") in ("test_log", "agent_internal") or md.get("internal"):
        return False
    if any(md.get(k) for k in ("bot_id", "group_id", "room_id")):
        return False
    return True


def is_non_lead_writer(metadata: Mapping[str, Any] | None) -> tuple[bool, str]:
    """Identify Worker, Teammate, or Specialist writers from message metadata."""
    if not isinstance(metadata, Mapping) or not metadata:
        return False, ""
    source = str(metadata.get("source") or "").strip().lower()
    if source in NON_LEAD_SOURCES:
        return True, f"source={source}"
    sender_role = str(metadata.get("sender_role") or metadata.get("role_type") or "").strip().lower()
    if sender_role in NON_LEAD_SOURCES:
        return True, f"sender_role={sender_role}"
    for key in ("agent_id", "speaker", "bot_id", "worker_id"):
        val = str(metadata.get(key) or "").strip().lower()
        if val and val not in LEAD_AGENT_IDS:
            return True, f"{key}={val}"
    return False, ""


def check_session_write_fence(
    store: Any,
    session_id: str,
    *,
    role: str = "assistant",
    metadata: Mapping[str, Any] | None = None,
    generation: int | None = None,
    hub: Any = None,
) -> WriteFenceResult:
    """Enforce session lifecycle, generation fencing, and Lead-only user-channel rules."""
    sid = str(session_id or "").strip()
    row = store.get_session(sid) if (store is not None and sid) else None
    if row is not None:
        lifecycle = str(row.get("lifecycle") or "").strip().lower()
        if not lifecycle:
            md = row.get("metadata") if isinstance(row.get("metadata"), Mapping) else {}
            lifecycle = "archived" if (md.get("archived") or row.get("status") == "archived") else "active"
        if lifecycle != "active":
            return WriteFenceResult(
                allowed=False,
                status_code=409,
                error="session_inactive",
                detail=f"Session {sid} is {lifecycle} and does not accept writes.",
            )
        writer_gen = _extract_writer_generation(generation, metadata)
        if writer_gen is not None:
            row_gen = int(row.get("generation") or 1)
            hub_gen = int(hub.current_generation(sid)) if (hub is not None and hasattr(hub, "current_generation")) else 0
            current_gen = max(row_gen, hub_gen)
            if writer_gen != current_gen:
                return WriteFenceResult(
                    allowed=False,
                    status_code=409,
                    error="stale_generation",
                    detail=f"Writer generation {writer_gen} does not match active generation {current_gen}.",
                )

    clean_role = str(role or "assistant").strip().lower()
    if clean_role != "user" and is_user_chat_session(store, sid, row):
        blocked, who = is_non_lead_writer(metadata)
        if blocked:
            return WriteFenceResult(
                allowed=False,
                status_code=403,
                error="lead_only_user_channel",
                detail=f"Only the session Lead may write to user chat {sid} (blocked {who}).",
            )
    return WriteFenceResult(allowed=True)


__all__ = [
    "LEAD_AGENT_IDS",
    "NON_LEAD_SOURCES",
    "WriteFenceResult",
    "check_session_write_fence",
    "is_non_lead_writer",
    "is_user_chat_session",
]
