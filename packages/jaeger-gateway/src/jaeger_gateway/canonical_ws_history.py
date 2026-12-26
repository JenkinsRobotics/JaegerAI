"""Bounded transcript reads and metadata fences shared by canonical session actions."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .contracts import ContractValidationError
from .contracts.canonical import (
    SessionDeleteParams,
    SessionHistoryParams,
    SessionMutateParams,
)
from .session_visibility import SessionVisibility
from .store import GatewayStore
from .store_db import AGENT_SESSION_ID, MAIN_CHAT_SESSION_ID, TEST_LOG_SESSION_ID


def stored_messages(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in rows:
        role = str(row.get("role") or "assistant")
        if role not in ("user", "assistant", "system", "tool"):
            role = "assistant"
        meta = row.get("metadata") if isinstance(row.get("metadata"), Mapping) else {}
        out.append(
            {
                "id": int(row.get("id") or 0),
                "role": role,
                "content": str(row.get("content") or ""),
                "created_at": float(row.get("created_at") or 0.0),
                "request_id": meta.get("request_id"),
                "metadata": dict(meta),
            }
        )
    return out

def read_history(
    store: GatewayStore, params: SessionHistoryParams, *, visibility: SessionVisibility,
) -> dict[str, Any]:
    if params.around_id is not None and params.before_id is not None:
        raise ContractValidationError(4000, "Choose either an anchor or a cursor.")
    try:
        page = store.history_page(
            params.session_id, limit=params.limit, order=params.order, offset=params.offset,
            before_id=params.before_id, around_id=params.around_id, visibility=visibility,
        )
    except KeyError as exc:
        raise ContractValidationError(4004, "Message not_found", field_path="around_id") from exc
    page["messages"] = stored_messages(page["messages"])
    return page


def check_fence(params: SessionDeleteParams | SessionMutateParams, revision: int, generation: int) -> None:
    if params.expected_revision is not None and params.expected_revision != revision:
        raise ContractValidationError(4009, "revision_conflict: refresh this conversation.", field_path="expected_revision")
    if params.expected_generation is not None and params.expected_generation != generation:
        raise ContractValidationError(4009, "stale_generation: refresh this conversation.", field_path="expected_generation")


def delete_idle_session(
    store: GatewayStore, params: SessionDeleteParams, row: Mapping[str, Any], *, busy: bool,
) -> dict[str, Any]:
    sid = params.session_id
    dispatch_sid = getattr(store, "dispatch_id", MAIN_CHAT_SESSION_ID)
    if sid in {MAIN_CHAT_SESSION_ID, AGENT_SESSION_ID, TEST_LOG_SESSION_ID, dispatch_sid} or row["metadata"].get("restricted"):
        raise ContractValidationError(4003, "permission_denied: protected conversation.")
    if busy or (params.keep_pinned and row["metadata"].get("pinned")):
        raise ContractValidationError(4009, "session_busy: conversation is active or protected.")
    if not store.delete_session(sid):
        raise ContractValidationError(4004, "Session not_found", field_path="session_id")
    return {"ok": True, "deleted": sid}
