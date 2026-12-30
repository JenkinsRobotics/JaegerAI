"""TaskBoard write-through helper for Phone Kanban API."""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any

logger = logging.getLogger(__name__)


def tb_to_kanban_task(it: Any) -> dict[str, Any]:
    state_to_col = {
        "waiting": "backlog",
        "ready": "ready",
        "working": "in_progress",
        "needs_person": "review",
        "for_review": "review",
        "done": "done",
        "failed": "backlog",
        "cancelled": "backlog",
    }
    prio_map = {1: "high", 2: "medium", 3: "low"}
    return {
        "id": it.item_id,
        "title": it.title,
        "description": it.brief,
        "status": state_to_col.get(it.state, "backlog"),
        "state": it.state,
        "human_status": it.human_status(),
        "priority": prio_map.get(it.priority, "medium"),
        "assignee": it.holder or it.for_bot or "jaeger",
        "for_bot": it.for_bot,
        "holder": it.holder,
        "goal_id": it.goal_id,
        "result": it.result,
        "tags": [f"{k}:{v}" for k, v in (it.labels or {}).items()],
        "comments": [],
        "log": [{"ts": it.created_at, "event": it.state}],
        "home_channels": [],
        "estimate": None,
        "created_at": it.created_at,
        "updated_at": it.updated_at,
    }


def create_task_board_item(
    tb: Any,
    *,
    title: str,
    description: str,
    assignee: str,
    priority: str,
    status: str,
    board_slug: str,
    tags: Sequence[Any],
    to_kanban: Any,
) -> dict[str, Any] | None:
    try:
        prio_map = {"high": 1, "urgent": 1, "1": 1, "medium": 2, "2": 2, "low": 3, "3": 3}
        labels: dict[str, str] = {}
        if board_slug and board_slug != "default":
            labels["board"] = board_slug
        if tags:
            labels["tags"] = ",".join(str(t) for t in tags)
        item = tb.add_item(
            title=title,
            brief=description or title,
            for_bot=assignee,
            priority=prio_map.get(priority.lower(), 2),
            labels=labels,
        )
        out = to_kanban(item)
        out["status"] = status
        return out
    except Exception:  # noqa: BLE001
        logger.debug("TaskBoard add_item failed; falling back to local kanban JSON", exc_info=True)
        return None
