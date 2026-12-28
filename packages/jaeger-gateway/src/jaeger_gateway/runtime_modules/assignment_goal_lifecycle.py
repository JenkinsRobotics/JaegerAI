"""Goal lifecycle cascades for assignments, check-backs and the task board (extracted from assignment_coordinator)."""

from __future__ import annotations

import logging
import time
from typing import Any

from jaeger_orchestration import BOARD_OPEN_STATES, BoardError

from .bot_dm_service import append_agent_session

logger = logging.getLogger(__name__)


def on_goal_status_changed(rt: Any, goal_id: str | None, status: str) -> dict[str, Any]:
    """Cascade-cancel pending check-backs, queued assignments, and open board items when a goal is paused/completed/abandoned."""
    gid = str(goal_id or "").strip()
    clean_status = str(status or "").strip().lower()
    if not gid or clean_status not in ("paused", "completed", "abandoned"):
        return {"cancelled_check_backs": 0, "cancelled_assignments": 0, "cancelled_board_items": 0}
    cb_cnt = rt.check_backs.cancel_for_goal(gid) if hasattr(rt, "check_backs") else 0
    asg_ids = rt.assignments.cancel_for_goal(gid, reason=f"Goal {gid} marked {clean_status}") if hasattr(rt, "assignments") else []
    board_cnt = 0
    if hasattr(rt, "task_board") and clean_status in ("completed", "abandoned"):
        try:
            for item in rt.task_board.list_items(goal_id=gid, limit=100):
                if item.state in BOARD_OPEN_STATES:
                    try:
                        rt.task_board.move(item.item_id, "cancel", actor_kind="owner", text=f"Goal {gid} marked {clean_status}")
                        board_cnt += 1
                    except BoardError:
                        logger.debug("Board item %s could not be cancelled for goal %s", item.item_id, gid, exc_info=True)
        except Exception:  # noqa: BLE001
            logger.debug("Cascade board cancel skipped for goal %s", gid, exc_info=True)
    if cb_cnt or asg_ids or board_cnt:
        append_agent_session(
            rt,
            "dispatcher",
            f"Cascade-stopped goal `{gid}` ({clean_status}): cancelled {cb_cnt} check-back(s), {len(asg_ids)} assignment(s), {board_cnt} board item(s).",
            kind="cascade_cancel",
            meta={
                "goal_id": gid,
                "status": clean_status,
                "cancelled_check_backs": cb_cnt,
                "cancelled_assignments": len(asg_ids),
                "cancelled_board_items": board_cnt,
            },
        )
    return {"cancelled_check_backs": cb_cnt, "cancelled_assignments": len(asg_ids), "cancelled_board_items": board_cnt}


def sync_goal_from_task_board(rt: Any, goal_id: str | None) -> bool:
    """Mark a linked PersistentGoal completed only after board settlement and checkpoint acceptance."""
    gid = str(goal_id or "").strip()
    if not gid or not hasattr(rt, "task_board") or not hasattr(rt, "learning"):
        return False
    candidate_gid = rt.task_board.settled_goal_id(gid)
    if not candidate_gid:
        return False
    goal_obj = next((g for g in rt.learning.list_goals(status=None) if g.goal_id == candidate_gid), None)
    if goal_obj is None or goal_obj.status != "active":
        return False
    checkpoint = goal_obj.checkpoint or {}
    if checkpoint.get("remaining") or checkpoint.get("verified", goal_obj.domain != "engineering") is not True:
        return False
    rt.learning.upsert_goal(
        goal_id=goal_obj.goal_id,
        domain=goal_obj.domain,
        title=goal_obj.title,
        status="completed",
        priority=goal_obj.priority,
        checkpoint={**(goal_obj.checkpoint or {}), "completed_via": "task_board", "completed_at": time.time()},
        notes=goal_obj.notes,
    )
    on_goal_status_changed(rt, goal_obj.goal_id, "completed")
    return True
