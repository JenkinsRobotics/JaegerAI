"""Format assignment inbox items and reconcile stalled active goals."""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from typing import Any

logger = logging.getLogger(__name__)


def _reconcile_stalled_active_goals(rt: Any, *, now: float | None = None, cooldown_s: float = 1800.0) -> bool:
    """Zero-LLM watchdog: enqueue one bounded check-back if an active goal has zero open work, check-backs, or assignments."""
    t = now if now is not None else time.time()
    try:
        active_goals = list(rt.learning.list_goals(status="active") or [])
    except Exception:
        logger.debug("Goal watchdog could not list active goals", exc_info=True)
        return False
    if not active_goals:
        return False
    open_board_goals = set(rt.task_board.list_open_goal_ids()) if hasattr(rt.task_board, "list_open_goal_ids") else set()
    paused_plans = set(rt.task_board.paused_plan_ids()) if hasattr(rt.task_board, "paused_plan_ids") else set()
    pending_cb_goals = {
        str(cb.goal_id or "").strip()
        for cb in (rt.check_backs.list_items(status="pending") or [])
        if str(cb.goal_id or "").strip()
    }
    active_asg_goals = {
        str(a.goal_id or "").strip()
        for a in (rt.assignments.list_assignments(status=("queued", "running", "resume", "needs_input"), limit=64) or [])
        if str(a.goal_id or "").strip()
    }
    dispatch_sid = str(getattr(getattr(rt, "store", None), "dispatch_id", "") or "sess_jaeger_chat")
    nudged = False
    for g in active_goals:
        gid = str(getattr(g, "goal_id", "") or "").strip()
        if not gid or gid in paused_plans or gid in open_board_goals or gid in pending_cb_goals or gid in active_asg_goals:
            continue
        cp = dict(getattr(g, "checkpoint", None) or {})
        last_touch = max(
            float(cp.get("last_auto_at") or 0.0),
            float(cp.get("last_watchdog_nudge_at") or 0.0),
            float(getattr(g, "updated_at", 0.0) or 0.0),
        )
        if (t - last_touch) < cooldown_s:
            continue
        try:
            rt.check_backs.schedule(
                when="in 1 minute",
                note=f"Goal watchdog: active goal '{g.title}' ({gid}) has no open board items or check-backs. Review progress, enqueue the next verified task, or mark completed/blocked.",
                session_id=dispatch_sid,
                goal_id=gid,
                dedupe_key=f"goal_watchdog:{gid}",
                max_attempts=3,
                now=t,
            )
            cp["last_watchdog_nudge_at"] = t
            rt.learning.upsert_goal(
                goal_id=g.goal_id,
                domain=g.domain,
                title=g.title,
                status=g.status,
                priority=g.priority,
                checkpoint=cp,
                notes=g.notes,
            )
            nudged = True
            break
        except Exception:
            logger.debug("Goal watchdog skipped %s", gid, exc_info=True)
    return nudged


def _settlement_lines(inbox_items: list[dict[str, Any]]) -> list[str]:
    lines: list[str] = []
    for it in inbox_items:
        p = it.get("payload") if isinstance(it.get("payload"), Mapping) else {}
        who = str(p.get("assignee") or "worker")
        title = str(p.get("title") or "")[:90]
        kind = str(it.get("kind") or "child_settled")
        if kind == "child_question":
            lines.append(f"- **@{who} needs an answer** on *{title}*: {str(p.get('question') or '')[:300]}")
        else:
            ev = p.get("evidence") if isinstance(p.get("evidence"), Mapping) else {}
            ok_t = int(ev.get("ok_tool_calls") or 0)
            st = str(p.get("status") or "completed")
            res_txt = str(p.get("result") or p.get("outcome_detail") or "")[:360]
            lines.append(f"- **@{who} ({st}, {ok_t} verified tool calls)** on *{title}*: {res_txt}")
    return lines
