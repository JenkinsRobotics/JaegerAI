"""Antigravity-style parallel agent supervision: per-agent progress and plan approve/steer.

Provides:
- Explicit per-agent progress views computed from active runs and plan steps,
  matching runs to steps strictly by stored step_id (no agent-name guessing).
- Durable plan-level approve and steer actions stored in SQLite and optionally
  delivered live to active linked subagent runs via SubagentOrchestrator.
"""

from __future__ import annotations

import logging
import sqlite3
import time
import uuid
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from .plan_artifacts import MAX_SUMMARY_LEN, MAX_TITLE_LEN, sanitize_artifact_text
from .step_run_links import list_active_run_links
from .task_board_models import BoardError

logger = logging.getLogger(__name__)

SUPERVISION_ACTIONS = frozenset({"approve", "steer", "pause", "resume", "reject"})


@dataclass(frozen=True)
class PlanSupervisionView:
    """Safe, bounded plan-level supervision state for Live Work snapshots."""

    approval_state: str = "pending"
    approved_by: str = ""
    approved_at: float | None = None
    active_directive: str = ""
    steer_count: int = 0
    last_action: str = ""
    last_action_at: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "approval_state": self.approval_state,
            "approved_by": self.approved_by,
            "approved_at": self.approved_at,
            "active_directive": self.active_directive,
            "steer_count": self.steer_count,
            "last_action": self.last_action,
            "last_action_at": self.last_action_at,
        }


@dataclass(frozen=True)
class AgentProgressView:
    """Explicit per-agent progress across parallel runs and plan steps."""

    agent: str
    run_id: str = ""
    kind: str = "idle"
    status: str = "idle"
    plan_id: str = ""
    current_step_id: str = ""
    current_step_title: str = ""
    current_tool: str = ""
    steps_done: int = 0
    steps_verified: int = 0
    steps_active: int = 0
    steps_total: int = 0
    progress_fraction: float = 0.0
    updated_at: float = 0.0
    active_tasks: int = 0
    worker_ids: tuple[str, ...] = ()
    activity_state: str = "idle"
    scope: str = "global"

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent": self.agent,
            "run_id": self.run_id,
            "kind": self.kind,
            "status": self.status,
            "plan_id": self.plan_id,
            "current_step_id": self.current_step_id,
            "current_step_title": self.current_step_title,
            "current_tool": self.current_tool,
            "steps_done": self.steps_done,
            "steps_verified": self.steps_verified,
            "steps_active": self.steps_active,
            "steps_total": self.steps_total,
            "progress_fraction": self.progress_fraction,
            "updated_at": self.updated_at,
            "active_tasks": self.active_tasks,
            "worker_ids": list(self.worker_ids),
            "activity_state": self.activity_state,
            "scope": self.scope,
        }


def _row_to_event(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "event_id": str(row["event_id"]),
        "plan_id": str(row["plan_id"]),
        "action": str(row["action"]),
        "actor": str(row["actor"]),
        "directive": str(row["directive"]),
        "target_step_id": str(row["target_step_id"]),
        "target_agent": str(row["target_agent"]),
        "created_at": float(row["created_at"]),
    }


def _record_event(
    conn: sqlite3.Connection,
    *,
    plan_id: str,
    action: str,
    actor: str,
    directive: str,
    target_step_id: str = "",
    target_agent: str = "",
    ts: float,
) -> dict[str, Any]:
    event_id = f"sup_{uuid.uuid4().hex[:10]}"
    conn.execute(
        """
        INSERT INTO plan_supervision_events(
            event_id, plan_id, action, actor, directive, target_step_id, target_agent, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (event_id, plan_id, action, actor, directive, target_step_id, target_agent, ts),
    )
    row = conn.execute(
        "SELECT * FROM plan_supervision_events WHERE event_id = ?",
        (event_id,),
    ).fetchone()
    return _row_to_event(row)


def approve_plan(
    board: Any,
    plan_id: str,
    *,
    actor: str = "owner",
    note: str = "",
    auto_run: bool = False,
    now: float | None = None,
) -> dict[str, Any]:
    """Approve a plan at the plan level, optionally activating it if still suggested."""
    clean_plan = str(plan_id or "").strip()
    if not clean_plan:
        raise BoardError("board_bad_input", "plan_id is required.", status=400)
    safe_actor = sanitize_artifact_text(actor or "owner", max_len=64) or "owner"
    safe_note = sanitize_artifact_text(note, max_len=MAX_SUMMARY_LEN)
    ts = time.time() if now is None else float(now)

    should_activate = False
    with board._lock, board._connect() as conn:
        row = conn.execute(
            "SELECT plan_id, state FROM work_plans WHERE plan_id = ?",
            (clean_plan,),
        ).fetchone()
        if row is None:
            raise BoardError("board_not_found", f"Plan not found: {clean_plan}", status=404)
        should_activate = bool(auto_run and str(row["state"]) == "suggested")
        conn.execute(
            """
            UPDATE work_plans
            SET supervision_state = 'approved',
                approved_by = ?,
                approved_at = ?,
                updated_at = ?
            WHERE plan_id = ?
            """,
            (safe_actor, ts, ts, clean_plan),
        )
        event = _record_event(
            conn,
            plan_id=clean_plan,
            action="approve",
            actor=safe_actor,
            directive=safe_note,
            ts=ts,
        )
    board._emit_change()

    plan_view = None
    if should_activate:
        plan_view = board.move_plan(clean_plan, "run", is_owner=True)

    return {
        "plan_id": clean_plan,
        "event": event,
        "supervision": get_plan_supervision(board, clean_plan),
        "plan": plan_view,
    }


def steer_plan(
    board: Any,
    plan_id: str,
    directive: str,
    *,
    actor: str = "owner",
    target_step_id: str = "",
    target_agent: str = "",
    orchestrator: Any | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Record a plan-level steer directive and forward it to linked active subagent runs."""
    clean_plan = str(plan_id or "").strip()
    if not clean_plan:
        raise BoardError("board_bad_input", "plan_id is required.", status=400)
    safe_directive = sanitize_artifact_text(directive, max_len=MAX_SUMMARY_LEN)
    if not safe_directive:
        raise BoardError("board_bad_input", "directive is required.", status=400)
    safe_actor = sanitize_artifact_text(actor or "owner", max_len=64) or "owner"
    clean_step = str(target_step_id or "").strip()
    clean_agent = str(target_agent or "").strip()
    ts = time.time() if now is None else float(now)

    with board._lock, board._connect() as conn:
        row = conn.execute(
            "SELECT plan_id FROM work_plans WHERE plan_id = ?",
            (clean_plan,),
        ).fetchone()
        if row is None:
            raise BoardError("board_not_found", f"Plan not found: {clean_plan}", status=404)
        conn.execute(
            """
            UPDATE work_plans
            SET supervision_state = 'steered',
                steer_directive = ?,
                updated_at = ?
            WHERE plan_id = ?
            """,
            (safe_directive, ts, clean_plan),
        )
        event = _record_event(
            conn,
            plan_id=clean_plan,
            action="steer",
            actor=safe_actor,
            directive=safe_directive,
            target_step_id=clean_step,
            target_agent=clean_agent,
            ts=ts,
        )
    board._emit_change()

    steered_runs: list[str] = []
    delivery_errors: list[dict[str, str]] = []
    if orchestrator is not None and callable(getattr(orchestrator, "send_message", None)):
        links = list_active_run_links(board, plan_id=clean_plan)
        for run_id, link in links.items():
            if clean_step and link.get("step_id") != clean_step:
                continue
            if clean_agent and link.get("agent") != clean_agent:
                continue
            try:
                orchestrator.send_message(safe_actor, run_id, safe_directive, kind="steer")
                steered_runs.append(run_id)
            except (ValueError, PermissionError, RuntimeError, OSError) as exc:
                logger.warning("Failed to deliver plan steer to run %s: %s", run_id, exc)
                delivery_errors.append({"run_id": run_id, "error": f"{type(exc).__name__}: {exc}"})

    return {
        "plan_id": clean_plan,
        "event": event,
        "steered_runs": steered_runs,
        "delivery_errors": delivery_errors,
        "supervision": get_plan_supervision(board, clean_plan),
    }


def get_plan_supervision(board: Any, plan_id: str, *, limit: int = 20) -> dict[str, Any]:
    """Return durable plan supervision state and recent events."""
    clean_plan = str(plan_id or "").strip()
    if not clean_plan:
        return PlanSupervisionView().to_dict() | {"events": []}
    with board._lock, board._connect() as conn:
        row = conn.execute(
            "SELECT supervision_state, approved_by, approved_at, steer_directive FROM work_plans WHERE plan_id = ?",
            (clean_plan,),
        ).fetchone()
        events_rows = conn.execute(
            "SELECT * FROM plan_supervision_events WHERE plan_id = ? ORDER BY created_at DESC LIMIT ?",
            (clean_plan, max(1, min(int(limit), 50))),
        ).fetchall()
        steer_count_row = conn.execute(
            "SELECT COUNT(*) AS c FROM plan_supervision_events WHERE plan_id = ? AND action = 'steer'",
            (clean_plan,),
        ).fetchone()
    events = [_row_to_event(r) for r in events_rows]
    last_ev = events[0] if events else None
    view = PlanSupervisionView(
        approval_state=str(row["supervision_state"] or "pending") if row is not None else "pending",
        approved_by=str(row["approved_by"] or "") if row is not None else "",
        approved_at=float(row["approved_at"]) if row is not None and row["approved_at"] is not None else None,
        active_directive=sanitize_artifact_text(row["steer_directive"] if row is not None else "", max_len=MAX_SUMMARY_LEN),
        steer_count=int(steer_count_row["c"] or 0) if steer_count_row is not None else 0,
        last_action=str(last_ev["action"]) if last_ev else "",
        last_action_at=float(last_ev["created_at"]) if last_ev else None,
    )
    return view.to_dict() | {"events": events}


def supervision_view_from_mapping(raw: Mapping[str, Any] | None) -> PlanSupervisionView | None:
    if not isinstance(raw, Mapping):
        return None
    approved_at_raw = raw.get("approved_at")
    last_at_raw = raw.get("last_action_at")
    try:
        approved_at = None if approved_at_raw is None else float(approved_at_raw)
    except (TypeError, ValueError):
        approved_at = None
    try:
        last_at = None if last_at_raw is None else float(last_at_raw)
    except (TypeError, ValueError):
        last_at = None
    return PlanSupervisionView(
        approval_state=sanitize_artifact_text(raw.get("approval_state") or "pending", max_len=32) or "pending",
        approved_by=sanitize_artifact_text(raw.get("approved_by") or "", max_len=64),
        approved_at=approved_at,
        active_directive=sanitize_artifact_text(raw.get("active_directive") or "", max_len=MAX_SUMMARY_LEN),
        steer_count=int(raw.get("steer_count") or 0),
        last_action=sanitize_artifact_text(raw.get("last_action") or "", max_len=32),
        last_action_at=last_at,
    )


def _derive_activity_state(status: str, current_tool: str) -> str:
    norm = str(status or "").strip().lower()
    if norm in ("waiting_approval", "needs_input", "blocked"):
        return "blocked"
    if norm == "queued":
        return "queued"
    if norm in ("paused", "pausing"):
        return "paused"
    if norm in ("failed", "error"):
        return "failed"
    if norm in ("completed", "done"):
        return "completed"
    if norm == "offline":
        return "offline"
    if norm in ("running", "working", "executing", "thinking"):
        return "executing" if current_tool else ("executing" if norm == "executing" else "thinking")
    return "idle"


def build_agent_progress(
    runs: Sequence[Any],
    plans: Sequence[Any],
) -> tuple[AgentProgressView, ...]:
    """Compute per-agent progress grouped by permanent agent identity (tasks, not duplicate agents)."""
    steps_by_id: dict[str, Any] = {}
    counts_by_owner: dict[str, dict[str, Any]] = {}

    for plan in plans:
        for step in getattr(plan, "steps", ()) or ():
            step_id = str(getattr(step, "step_id", "") or "")
            if step_id:
                steps_by_id[step_id] = step
            owner = str(getattr(step, "owner", "") or getattr(step, "holder", "") or "").strip()
            if not owner:
                continue
            bucket = counts_by_owner.setdefault(
                owner,
                {"done": 0, "verified": 0, "active": 0, "total": 0, "updated_at": 0.0, "plan_id": ""},
            )
            bucket["total"] += 1
            if getattr(step, "state", "") == "done":
                bucket["done"] += 1
            if getattr(step, "verification", "") == "verified":
                bucket["verified"] += 1
            if getattr(step, "active", False):
                bucket["active"] += 1
            bucket["updated_at"] = max(bucket["updated_at"], float(getattr(step, "updated_at", 0.0) or 0.0))
            if not bucket["plan_id"]:
                bucket["plan_id"] = str(getattr(step, "plan_id", "") or "")

    # Group runs by canonical agent identity so multiple tasks under one agent count as tasks, not separate agents.
    runs_by_agent: dict[str, list[Any]] = {}
    agent_order: list[str] = []
    for run in runs:
        agent = str(getattr(run, "agent", "") or "").strip() or "agent"
        if agent not in runs_by_agent:
            runs_by_agent[agent] = []
            agent_order.append(agent)
        runs_by_agent[agent].append(run)

    views: list[AgentProgressView] = []
    seen_agents: set[str] = set()

    for agent in agent_order:
        seen_agents.add(agent)
        agent_runs = runs_by_agent[agent]
        # Prefer a blocked/waiting_approval run or a run with an active tool/step as the primary representative.
        primary = next(
            (r for r in agent_runs if str(getattr(r, "status", "") or "").lower() == "waiting_approval"),
            None,
        ) or next(
            (r for r in agent_runs if getattr(r, "current_tool", None) is not None),
            None,
        ) or next(
            (r for r in agent_runs if str(getattr(r, "step_id", "") or "").strip()),
            agent_runs[0],
        )
        step_id = str(getattr(primary, "step_id", "") or "").strip()
        linked_step = steps_by_id.get(step_id) if step_id else None
        step_title = sanitize_artifact_text(getattr(linked_step, "title", ""), max_len=MAX_TITLE_LEN) if linked_step else ""
        plan_id = str(getattr(primary, "plan_id", "") or (getattr(linked_step, "plan_id", "") if linked_step else "") or "")
        current_tool_obj = getattr(primary, "current_tool", None)
        current_tool = sanitize_artifact_text(getattr(current_tool_obj, "tool", ""), max_len=64) if current_tool_obj else ""
        bucket = counts_by_owner.get(agent) or {"done": 0, "verified": 0, "active": 0, "total": 0, "updated_at": 0.0}
        total = int(bucket["total"])
        done = int(bucket["done"])
        frac = round(done / total, 4) if total > 0 else 0.0
        worker_ids = tuple(
            rid for rid in (str(getattr(r, "run_id", "") or "").strip() for r in agent_runs) if rid
        )
        raw_status = str(getattr(primary, "status", "") or "running")
        has_conv_scope = any(
            bool(str(getattr(r, "session_id", "") or "").strip())
            and not str(getattr(r, "session_id", "") or "").startswith("sess_jaeger_agents")
            for r in agent_runs
        )
        latest_started = max((float(getattr(r, "started_at", 0.0) or 0.0) for r in agent_runs), default=0.0)
        views.append(
            AgentProgressView(
                agent=agent,
                run_id=str(getattr(primary, "run_id", "") or ""),
                kind=str(getattr(primary, "kind", "") or "subagent"),
                status=raw_status,
                plan_id=plan_id,
                current_step_id=step_id,
                current_step_title=step_title,
                current_tool=current_tool,
                steps_done=done,
                steps_verified=int(bucket["verified"]),
                steps_active=int(bucket["active"]),
                steps_total=total,
                progress_fraction=frac,
                updated_at=max(latest_started, float(bucket["updated_at"])),
                active_tasks=len(agent_runs),
                worker_ids=worker_ids,
                activity_state=_derive_activity_state(raw_status, current_tool),
                scope="conversation" if has_conv_scope else "global",
            )
        )

    for owner, bucket in sorted(counts_by_owner.items()):
        if owner in seen_agents:
            continue
        total = int(bucket["total"])
        done = int(bucket["done"])
        frac = round(done / total, 4) if total > 0 else 0.0
        views.append(
            AgentProgressView(
                agent=owner,
                run_id="",
                kind="idle",
                status="idle",
                plan_id=str(bucket["plan_id"]),
                steps_done=done,
                steps_verified=int(bucket["verified"]),
                steps_active=int(bucket["active"]),
                steps_total=total,
                progress_fraction=frac,
                updated_at=float(bucket["updated_at"]),
                active_tasks=0,
                worker_ids=(),
                activity_state="idle",
                scope="global",
            )
        )
    return tuple(views)


__all__ = [
    "AgentProgressView",
    "PlanSupervisionView",
    "SUPERVISION_ACTIONS",
    "approve_plan",
    "build_agent_progress",
    "get_plan_supervision",
    "steer_plan",
    "supervision_view_from_mapping",
]
