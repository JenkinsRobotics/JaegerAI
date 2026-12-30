"""Helpers mirroring Phone WS group mutations into canonical CoreGroupStore."""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any

_LOG = logging.getLogger(__name__)


def mirror_group_disband(cg_store: Any, gid: str) -> None:
    if cg_store is None or not callable(getattr(cg_store, "update_group", None)):
        return
    try:
        cg_store.update_group(gid, {"status": "archived"})
    except Exception:  # noqa: BLE001
        _LOG.debug("Failed to mirror groups.disband %s into CoreGroupStore", gid, exc_info=True)


def mirror_group_members(cg_store: Any, gid: str, members: Sequence[Mapping[str, Any]]) -> None:
    if cg_store is None or not callable(getattr(cg_store, "upsert_member", None)):
        return
    try:
        for m in members:
            mid = str(m.get("id") or m.get("agent_id") or m.get("name") or "").strip()
            raw_role = str(m.get("role") or "member").strip().lower()
            role = raw_role if raw_role in ("owner", "member", "observer") else "member"
            if mid:
                cg_store.upsert_member(gid, {"member_id": mid, "role": role})
    except Exception:  # noqa: BLE001
        _LOG.debug("Failed to mirror groups.members.update %s into CoreGroupStore", gid, exc_info=True)


def mirror_group_message(cg_store: Any, gid: str, msg: Mapping[str, Any], *, idem_key: str = "") -> None:
    if cg_store is None or not callable(getattr(cg_store, "append_message", None)):
        return
    try:
        sender = str(msg.get("sender") or "user")
        cg_store.append_message(
            gid,
            sender_id=sender,
            content=str(msg.get("text") or ""),
            sender_kind="human" if sender in ("user", "owner", "human") else "agent",
            idempotency_key=idem_key or str(msg.get("id") or ""),
            metadata={"source": "groups.send", "message_id": str(msg.get("id") or "")},
        )
    except Exception:  # noqa: BLE001
        _LOG.debug("Failed to mirror groups.send %s into CoreGroupStore", gid, exc_info=True)
