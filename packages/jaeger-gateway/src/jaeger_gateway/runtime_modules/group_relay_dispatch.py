"""Bounded group-relay dispatch with session identity validation."""
from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any


def _relay_target(group: dict[str, Any], gid: str) -> str:
    metadata = group.get("metadata")
    linked_sid = str((metadata if isinstance(metadata, Mapping) else {}).get("session_id") or "").strip()
    safe_gid = "".join(c if c.isalnum() or c in "-_" else "_" for c in gid).strip("_") or "default"
    return linked_sid if linked_sid and not linked_sid.startswith("group:") else f"sess_group_{safe_gid}"


def _ensure_group_session(store: Any, group: dict[str, Any], gid: str, target_sid: str) -> bool:
    if store.get_session(target_sid) is None:
        member_ids = [
            str(member.get("member_id") or "").strip()
            for member in (group.get("members") or ())
            if isinstance(member, Mapping) and str(member.get("member_id") or "").strip()
        ] or ["jaeger"]
        store.create_session(
            session_id=target_sid,
            title=str(group.get("name") or f"Group · {gid}"),
            metadata={"kind": "group", "group_id": gid, "agent_ids": member_ids},
        )
    metadata = (store.get_session(target_sid) or {}).get("metadata") or {}
    return (target_sid != store.dispatch_id and metadata.get("kind") == "group"
            and (metadata.get("group_id") or metadata.get("room_id")) == gid)


def build_core_group_relay_dispatcher(store: Any, coordinator: Any) -> Any:
    """Build the group dispatcher without granting relayed messages owner privileges."""
    def dispatch(group: dict[str, Any], message: dict[str, Any]) -> dict[str, Any]:
        gid = str(group.get("group_id") or "").strip()
        text = str(message.get("content") or "").strip()
        if not gid or not text or coordinator is None:
            return {"dispatched": False, "reason": "coordinator_unavailable"}
        target_sid = _relay_target(group, gid)
        if not _ensure_group_session(store, group, gid, target_sid):
            return {"dispatched": False, "reason": "group_session_mismatch"}
        request_id = f"grprelay_{str(message.get('message_id') or uuid.uuid4().hex[:10])}"
        rid, _future = coordinator.submit(target_sid, text, request_id=request_id,
                                          owner_authenticated=False)
        return {"dispatched": True, "session_id": target_sid, "request_id": rid}

    return dispatch
