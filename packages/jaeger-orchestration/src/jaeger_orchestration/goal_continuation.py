"""Goal continuation accountability audit & stale-claim recovery (ARCHITECTURE.md section 5, F-021)."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import time
from typing import Any, Iterable

logger = logging.getLogger(__name__)

from .task_board import BOARD_OPEN_STATES, BoardError, TaskBoard, TaskBoardItem, _MAX_TRIES

__all__ = [
    "GoalRouteStatus",
    "audit_goal_continuation",
    "reclaim_stale_board_claims",
]


@dataclass(frozen=True)
class GoalRouteStatus:
    """Accountable execution route for one unfinished goal or work plan."""

    goal_id: str
    route: str
    accountable: bool
    paused: bool
    open_items: int
    working_items: int
    ready_items: int
    waiting_items: int
    review_items: int
    needs_person_items: int
    deferred_items: int
    stale_working_items: int
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "goal_id": self.goal_id,
            "route": self.route,
            "accountable": self.accountable,
            "paused": self.paused,
            "open_items": self.open_items,
            "working_items": self.working_items,
            "ready_items": self.ready_items,
            "waiting_items": self.waiting_items,
            "review_items": self.review_items,
            "needs_person_items": self.needs_person_items,
            "deferred_items": self.deferred_items,
            "stale_working_items": self.stale_working_items,
            "reason": self.reason,
        }


def _pick_route(
    *,
    paused: bool,
    stale_count: int,
    working_count: int,
    deferred_count: int,
    ready_count: int,
    review_count: int,
    needs_person_count: int,
    waiting_count: int,
) -> tuple[str, bool, str]:
    if paused:
        return "paused_review", True, "Plan or goal is explicitly paused."
    if stale_count:
        return "stale_claim", False, f"{stale_count} working item(s) have stale claims with no active worker."
    if working_count and not deferred_count:
        return "executing", True, f"{working_count} item(s) actively executing."
    if ready_count:
        return "ready_for_dispatch", True, f"{ready_count} item(s) ready for dispatcher pickup."
    if deferred_count:
        return "retry_scheduled", True, f"{deferred_count} item(s) scheduled for bounded backoff retry."
    if review_count:
        return "paused_review", True, f"{review_count} item(s) waiting for review decision."
    if needs_person_count:
        return "needs_owner", True, f"{needs_person_count} item(s) visibly blocked waiting for owner input."
    if waiting_count:
        return "waiting_dependency", True, f"{waiting_count} item(s) waiting on unmet dependencies."
    return "orphaned", False, "Open goal has no actionable route, retry, or visible blocker."


def _waiting_dependency_stranded(item: TaskBoardItem, board: TaskBoard) -> bool:
    """True when a waiting item can never run because a dependency failed, was cancelled, or is missing."""
    if not item.needs:
        return False
    for nid in item.needs:
        dep = board.get(nid)
        if dep is None or dep.state in ("failed", "cancelled"):
            return True
    return False


def _classify_goal_items(
    goal_id: str,
    items: list[TaskBoardItem],
    *,
    paused: bool,
    active_ids: frozenset[str],
    stale_after_s: float,
    now: float,
    board: TaskBoard,
) -> GoalRouteStatus:
    open_items = [it for it in items if it.state in BOARD_OPEN_STATES]
    working = [it for it in open_items if it.state == "working"]
    deferred = [it for it in open_items if it.later_at is not None and it.later_at > now]
    stale = [
        it
        for it in working
        if it.later_at is None
        and it.item_id not in active_ids
        and (it.holder_since <= 0 or (now - it.holder_since) >= stale_after_s)
    ]
    ready = [it for it in open_items if it.state == "ready" and (it.later_at is None or it.later_at <= now)]
    waiting_all = [it for it in open_items if it.state == "waiting"]
    stranded_waiting = [it for it in waiting_all if _waiting_dependency_stranded(it, board)]
    stranded_ids = {it.item_id for it in stranded_waiting}
    waiting = [it for it in waiting_all if it.item_id not in stranded_ids]
    deferred = [it for it in deferred if it.item_id not in stranded_ids]
    review = [it for it in open_items if it.state == "for_review"]
    needs_person = [it for it in open_items if it.state == "needs_person"]

    route, accountable, reason = _pick_route(
        paused=paused,
        stale_count=len(stale),
        working_count=len(working),
        deferred_count=len(deferred),
        ready_count=len(ready),
        review_count=len(review),
        needs_person_count=len(needs_person),
        waiting_count=len(waiting),
    )
    if route == "orphaned" and stranded_waiting:
        reason = (
            f"{len(stranded_waiting)} waiting item(s) can never run because a dependency "
            "failed, was cancelled, or is missing."
        )

    return GoalRouteStatus(
        goal_id=goal_id,
        route=route,
        accountable=accountable,
        paused=paused,
        open_items=len(open_items),
        working_items=len(working),
        ready_items=len(ready),
        waiting_items=len(waiting),
        review_items=len(review),
        needs_person_items=len(needs_person),
        deferred_items=len(deferred),
        stale_working_items=len(stale),
        reason=reason,
    )


def audit_goal_continuation(
    board: TaskBoard,
    *,
    active_item_ids: Iterable[str] = (),
    paused_goal_ids: Iterable[str] = (),
    goal_ids: Iterable[str] | None = None,
    stale_after_s: float = 900.0,
    now: float | None = None,
) -> dict[str, Any]:
    """Inspect open goals, items, live workers, pauses, and retry deadlines together."""
    ts = float(time.time() if now is None else now)
    active = frozenset(str(x) for x in active_item_ids)
    paused_set = set(board.paused_plan_ids()) | {str(x) for x in paused_goal_ids}
    scope = frozenset(str(x) for x in goal_ids) if goal_ids is not None else None
    open_goals = sorted(g for g in board.list_open_goal_ids() if scope is None or g in scope)
    authorized = [
        pid for pid in board.list_authorized_plan_ids()
        if pid not in open_goals and (scope is None or pid in scope)
    ]
    audited = open_goals + authorized
    by_goal = board.list_items_for_goals(audited)
    statuses: list[GoalRouteStatus] = []
    for gid in open_goals:
        statuses.append(
            _classify_goal_items(
                gid,
                by_goal.get(gid, []),
                paused=(gid in paused_set),
                active_ids=active,
                stale_after_s=stale_after_s,
                now=ts,
                board=board,
            )
        )
    for pid in authorized:
        items = by_goal.get(pid, [])
        if not items:
            continue
        if any(it.state in BOARD_OPEN_STATES for it in items):
            continue
        if all(it.state == "done" for it in items):
            continue
        if not any(it.state in ("failed", "cancelled") for it in items):
            continue
        statuses.append(
            GoalRouteStatus(
                goal_id=pid,
                route="orphaned",
                accountable=False,
                paused=False,
                open_items=0,
                working_items=0,
                ready_items=0,
                waiting_items=0,
                review_items=0,
                needs_person_items=0,
                deferred_items=0,
                stale_working_items=0,
                reason="Authorized plan has no open steps and remaining steps failed or were cancelled.",
            )
        )
    unaccounted = [s.goal_id for s in statuses if not s.accountable]
    orphaned_blockers = [s.to_dict() for s in statuses if s.route == "orphaned"]
    return {
        "ok": len(unaccounted) == 0,
        "checked_at": ts,
        "open_goal_count": len(statuses),
        "unaccounted_goal_ids": unaccounted,
        "orphaned_blockers": orphaned_blockers,
        "goals": [s.to_dict() for s in statuses],
    }


def reclaim_stale_board_claims(
    board: TaskBoard,
    *,
    active_item_ids: Iterable[str] = (),
    goal_ids: Iterable[str] | None = None,
    stale_after_s: float = 900.0,
    max_attempts: int = _MAX_TRIES,
    now: float | None = None,
) -> dict[str, list[str]]:
    """Release stale working items with no live worker back to ready or failed."""
    ts = float(time.time() if now is None else now)
    active = frozenset(str(x) for x in active_item_ids)
    scope = frozenset(str(x) for x in goal_ids) if goal_ids is not None else None
    reclaimed: list[str] = []
    exhausted: list[str] = []
    for item in board.list_all_working_items():
        if item.later_at is not None or item.item_id in active:
            continue
        if scope is not None and item.goal_id not in scope:
            continue
        if item.holder_since and (ts - item.holder_since) < stale_after_s:
            continue
        try:
            if item.attempts >= max_attempts:
                board.move(
                    item.item_id,
                    "failed",
                    actor_kind="dispatcher",
                    expected_attempt=item.attempts,
                    text=f"Stale claim exceeded max attempts ({max_attempts}).",
                    now=ts,
                )
                exhausted.append(item.item_id)
            else:
                board.move(
                    item.item_id,
                    "release",
                    actor_kind="dispatcher",
                    expected_attempt=item.attempts,
                    text="Reclaimed stale worker claim for retry.",
                    now=ts,
                )
                reclaimed.append(item.item_id)
        except BoardError as exc:
            logger.debug("Skipping concurrent stale-claim move for %s: %s", item.item_id, exc)
            continue
    return {"reclaimed": reclaimed, "exhausted": exhausted}
