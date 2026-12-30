"""Format assignment inbox items and reconcile stalled active goals."""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from typing import Any

logger = logging.getLogger(__name__)


def is_goal_eligible_for_background(
    goal: Any,
    *,
    now_ts: float,
    running_goal_ids: set[str] | frozenset[str] = frozenset(),
    open_board_goals: set[str] | frozenset[str] = frozenset(),
    paused_plans: set[str] | frozenset[str] = frozenset(),
    max_bursts_24h: int = 12,
) -> bool:
    """Single shared eligibility predicate across autodream and background goal watchdogs."""
    if isinstance(goal, Mapping):
        gid = str(goal.get("goal_id") or "").strip()
        status = str(goal.get("status") or "active").strip().lower()
        cp = goal.get("checkpoint") if isinstance(goal.get("checkpoint"), Mapping) else {}
    else:
        gid = str(getattr(goal, "goal_id", "") or "").strip()
        status = str(getattr(goal, "status", "active") or "active").strip().lower()
        raw_cp = getattr(goal, "checkpoint", None)
        cp = raw_cp if isinstance(raw_cp, Mapping) else {}
    if not gid or status != "active":
        return False
    if gid in paused_plans or gid in running_goal_ids or gid in open_board_goals:
        return False
    if str(cp.get("source") or "").strip().lower() == "auto_promoted":
        return False
    if bool(cp.get("needs_owner_decision")) or bool(cp.get("review_only")):
        return False
    if float(cp.get("next_eligible_at") or 0.0) > now_ts:
        return False
    recent_bursts = [
        float(ts) for ts in (cp.get("burst_timestamps_24h") or [])
        if isinstance(ts, (int, float)) and (now_ts - float(ts)) < 86400.0
    ]
    return len(recent_bursts) < max_bursts_24h


def _reconcile_stalled_active_goals(
    rt: Any, *, now: float | None = None, cooldown_s: float = 1800.0, max_watchdog_nudges: int = 3
) -> bool:
    """Zero-LLM watchdog: enqueue bounded check-backs or pause stagnant goals so watchdogs never loop forever."""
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
        if gid in pending_cb_goals or gid in active_asg_goals:
            continue
        if not is_goal_eligible_for_background(
            g,
            now_ts=t,
            open_board_goals=open_board_goals,
            paused_plans=paused_plans,
        ):
            continue
        cp = dict(getattr(g, "checkpoint", None) or {})
        last_auto = float(cp.get("last_auto_at") or 0.0)
        last_nudge = float(cp.get("last_watchdog_nudge_at") or 0.0)
        last_touch = max(last_auto, last_nudge, float(getattr(g, "updated_at", 0.0) or 0.0))
        if (t - last_touch) < cooldown_s:
            continue
        # Reset consecutive no-progress watchdog count only when real autonomous progress ran after the prior nudge.
        nudges = 0 if (last_auto > last_nudge and last_nudge > 0) else int(cp.get("watchdog_nudges_without_progress") or 0)
        if nudges >= max(1, int(max_watchdog_nudges)):
            cp["watchdog_nudges_without_progress"] = nudges
            cp["needs_owner_decision"] = True
            cp["verdict"] = "watchdog_stalled_no_progress"
            cp["last_watchdog_nudge_at"] = t
            try:
                rt.learning.upsert_goal(
                    goal_id=g.goal_id,
                    domain=g.domain,
                    title=g.title,
                    status="paused",
                    priority=g.priority,
                    checkpoint=cp,
                    notes=g.notes,
                )
            except Exception:
                logger.debug("Goal watchdog pause update skipped for %s", gid, exc_info=True)
            continue
        try:
            rt.check_backs.schedule(
                when="in 1 minute",
                note=f"Goal watchdog: active goal '{g.title}' ({gid}) has no open board items or check-backs. Review progress, enqueue the next verified task, or mark completed/blocked.",
                session_id=dispatch_sid,
                goal_id=gid,
                dedupe_key=f"goal_watchdog:{gid}",
                max_attempts=max(1, int(max_watchdog_nudges)),
                now=t,
            )
            cp["last_watchdog_nudge_at"] = t
            cp["watchdog_nudges_without_progress"] = nudges + 1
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
        except ValueError as exc:
            # Chain cap reached in CheckBackStore — pause goal cleanly rather than retrying forever.
            logger.info("Goal watchdog pausing %s after check-back cap: %s", gid, exc)
            cp["needs_owner_decision"] = True
            cp["verdict"] = "watchdog_stalled_no_progress"
            cp["last_watchdog_nudge_at"] = t
            try:
                rt.learning.upsert_goal(
                    goal_id=g.goal_id,
                    domain=g.domain,
                    title=g.title,
                    status="paused",
                    priority=g.priority,
                    checkpoint=cp,
                    notes=g.notes,
                )
            except Exception:
                logger.debug("Goal watchdog cap-pause skipped for %s", gid, exc_info=True)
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
            lines.append(f"- **@{who} ({st}, {ok_t} successful tool calls; outcome unverified)** on *{title}*: {res_txt}")
    return lines
