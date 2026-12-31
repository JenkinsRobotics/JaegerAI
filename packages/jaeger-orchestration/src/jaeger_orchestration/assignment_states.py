"""Assignment state machine, evidence gating, orphan reaping, and work.* event mapping."""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Mapping

from .assignment_models import AssignmentRecord

logger = logging.getLogger(__name__)

ASSIGNMENT_STATES: tuple[str, ...] = (
    "Planned",
    "Running",
    "Verifying",
    "Completed",
    "Waiting",
    "Blocked",
    "Interrupted",
    "Recovering",
    "Failed",
)

TERMINAL_ASSIGNMENT_STATES: frozenset[str] = frozenset({"Completed", "Failed"})
ACTIVE_ASSIGNMENT_STATES: frozenset[str] = frozenset({"Planned", "Running", "Verifying", "Recovering"})

VALID_TRANSITIONS: dict[str, frozenset[str]] = {
    "Planned": frozenset({"Running", "Waiting", "Blocked", "Interrupted", "Failed"}),
    "Running": frozenset({"Verifying", "Completed", "Waiting", "Blocked", "Interrupted", "Failed"}),
    "Verifying": frozenset({"Completed", "Running", "Blocked", "Failed"}),
    "Waiting": frozenset({"Planned", "Running", "Blocked", "Interrupted", "Failed"}),
    "Blocked": frozenset({"Planned", "Running", "Waiting", "Failed"}),
    "Interrupted": frozenset({"Recovering", "Planned", "Running", "Failed"}),
    "Recovering": frozenset({"Running", "Verifying", "Waiting", "Interrupted", "Failed"}),
    "Completed": frozenset(),
    "Failed": frozenset({"Recovering", "Planned"}),
}

_STORED_TO_CANONICAL: dict[str, str] = {
    "queued": "Planned",
    "planned": "Planned",
    "running": "Running",
    "verifying": "Verifying",
    "completed": "Completed",
    "done": "Completed",
    "waiting": "Waiting",
    "needs_input": "Waiting",
    "paused": "Waiting",
    "blocked": "Blocked",
    "interrupted": "Interrupted",
    "recovering": "Recovering",
    "failed": "Failed",
    "cancelled": "Failed",
    "canceled": "Failed",
}

ROSTER_STATUS_BY_STATE: dict[str, str] = {
    "Planned": "working",
    "Running": "working",
    "Verifying": "working",
    "Recovering": "working",
    "Waiting": "waiting_on_you",
    "Blocked": "waiting_on_you",
    "Interrupted": "stalled",
    "Completed": "idle",
    "Failed": "idle",
}


def map_stored_status(status: str, *, outcome: str = "", verifying: bool = False) -> str:
    """Map a stored runtime.sqlite3 assignment status to its canonical AssignmentState."""
    if verifying:
        return "Verifying"
    norm_outcome = str(outcome or "").strip().lower()
    norm_status = str(status or "queued").strip().lower()
    if norm_outcome in ("verifying", "pending_verification"):
        return "Verifying"
    if norm_outcome in ("interrupted", "silent_orphan", "orphan_reaped"):
        return "Interrupted" if norm_status != "failed" else "Failed"
    if norm_outcome == "recovering":
        return "Recovering"
    if norm_outcome == "blocked":
        return "Blocked"
    return _STORED_TO_CANONICAL.get(norm_status, "Planned")


def can_transition(from_state: str, to_state: str) -> bool:
    """Return True if transitioning from from_state to to_state is valid."""
    if from_state == to_state:
        return True
    return to_state in VALID_TRANSITIONS.get(from_state, frozenset())


def has_completion_evidence(evidence: Mapping[str, Any] | None, result: str = "") -> bool:
    """Return True only when an assignment carries concrete execution or verification evidence."""
    ev = dict(evidence or {})
    if int(ev.get("ok_tool_calls") or 0) > 0:
        return True
    if ev.get("artifacts") or ev.get("files_changed") or ev.get("verified_output"):
        return True
    if ev.get("evidence_verified") is True or str(ev.get("verification_status") or "").lower() == "passed":
        return True
    if int(ev.get("steps") or 0) > 0 and str(result or "").strip():
        return True
    return False


def evidence_summary(rec: AssignmentRecord) -> str:
    """Build a concise human-readable evidence summary from an AssignmentRecord."""
    ev = rec.evidence if isinstance(rec.evidence, Mapping) else {}
    parts: list[str] = []
    ok_tools = int(ev.get("ok_tool_calls") or 0)
    steps = int(ev.get("steps") or 0)
    if steps:
        parts.append(f"steps={steps}")
    if ok_tools:
        parts.append(f"ok_tools={ok_tools}")
    if ev.get("verification_status"):
        parts.append(f"verification={ev['verification_status']}")
    if not parts and rec.outcome_detail:
        parts.append(str(rec.outcome_detail)[:120])
    if not parts and rec.result:
        parts.append(str(rec.result).splitlines()[0][:120])
    return "; ".join(parts)


def failure_reason_for(rec: AssignmentRecord) -> str | None:
    """Return a non-empty failure reason for Failed assignments, else None."""
    state = map_stored_status(rec.status, outcome=rec.outcome)
    if state != "Failed":
        return None
    reason = str(rec.outcome_detail or "").strip() or str(rec.outcome or "").strip() or str(rec.status or "").strip()
    return reason or "assignment_failed"


def detect_silent_or_orphan(
    rec: AssignmentRecord,
    *,
    now: float | None = None,
    silent_threshold_s: float = 300.0,
) -> dict[str, Any]:
    """Inspect whether an active assignment is silent/stalled or orphaned."""
    ts = float(now if now is not None else time.time())
    state = map_stored_status(rec.status, outcome=rec.outcome)
    if state not in ("Running", "Recovering"):
        return {"assignment_id": rec.assignment_id, "stalled": False, "reason": ""}
    last_touch = float(rec.updated_at or rec.started_at or rec.created_at or 0.0)
    idle_s = max(0.0, ts - last_touch)
    stalled = idle_s >= max(1.0, float(silent_threshold_s))
    return {
        "assignment_id": rec.assignment_id,
        "stalled": stalled,
        "idle_s": round(idle_s, 2),
        "reason": f"silent_run_exceeded_{int(silent_threshold_s)}s" if stalled else "",
    }


def reap_orphan_assignments(
    runtime: Any,
    *,
    now: float | None = None,
    silent_threshold_s: float = 300.0,
) -> list[dict[str, Any]]:
    """Detect and fail silent/orphaned running assignments with an explicit failure_reason."""
    ts = float(now if now is not None else time.time())
    reaped: list[dict[str, Any]] = []
    for rec in runtime.list_assignments(status="running", limit=200):
        check = detect_silent_or_orphan(rec, now=ts, silent_threshold_s=silent_threshold_s)
        if not check["stalled"]:
            continue
        reason = f"Orphaned silent run reaped after {int(check['idle_s'])}s without heartbeat"
        if hasattr(runtime, "fail_assignment"):
            runtime.fail_assignment(rec.assignment_id, reason=reason)
        elif hasattr(runtime, "cancel"):
            runtime.cancel(rec.assignment_id, reason=reason)
        reaped.append({"assignment_id": rec.assignment_id, "agent_id": rec.assignee, "reason": reason})
    return reaped


def _extract_meta(rec: AssignmentRecord, resume_spec: Mapping[str, Any] | None = None) -> dict[str, Any]:
    spec = dict(resume_spec or {})
    ev = rec.evidence if isinstance(rec.evidence, Mapping) else {}
    return {
        "parent_agent_id": str(spec.get("parent_agent_id") or ev.get("parent_agent_id") or rec.parent_id or ""),
        "project_id": str(spec.get("project_id") or ev.get("project_id") or ""),
        "role_preset": str(spec.get("role_preset") or ev.get("role_preset") or rec.mode or "worker"),
        "batch_id": str(spec.get("batch_id") or ev.get("batch_id") or ""),
    }


def assignment_to_api_summary(
    rec: AssignmentRecord,
    *,
    resume_spec: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Serialize an AssignmentRecord into the rc010 GET /v1/assignments contract shape."""
    state = map_stored_status(rec.status, outcome=rec.outcome)
    meta = _extract_meta(rec, resume_spec)
    return {
        "assignment_id": rec.assignment_id,
        "agent_id": rec.assignee,
        "session_id": rec.requester,
        "parent_agent_id": meta["parent_agent_id"],
        "project_id": meta["project_id"],
        "title": rec.title,
        "state": state,
        "status": rec.status,
        "roster_status": ROSTER_STATUS_BY_STATE.get(state, "idle"),
        "role_preset": meta["role_preset"],
        "batch_id": meta["batch_id"],
        "updated_at": rec.updated_at,
        "evidence_summary": evidence_summary(rec),
        "failure_reason": failure_reason_for(rec),
    }


def assignment_to_work_event(
    rec: AssignmentRecord,
    *,
    resume_spec: Mapping[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    """Map an AssignmentRecord change to the canonical work.* SSE event consumed by D roster."""
    summary = assignment_to_api_summary(rec, resume_spec=resume_spec)
    state = summary["state"]
    run_payload: dict[str, Any] = {
        "run_id": rec.assignment_id,
        "assignment_id": rec.assignment_id,
        "agent_id": rec.assignee,
        "session_id": rec.requester,
        "parent_agent_id": summary["parent_agent_id"],
        "project_id": summary["project_id"],
        "title": rec.title,
        "state": state,
        "status": rec.status,
        "roster_status": summary["roster_status"],
        "role_preset": summary["role_preset"],
        "batch_id": summary["batch_id"],
        "updated_at": rec.updated_at,
        "evidence_summary": summary["evidence_summary"],
        "failure_reason": summary["failure_reason"],
    }
    if state == "Running" and rec.started_at is not None and rec.updated_at <= (rec.started_at + 0.05):
        return "work.run.started", {"run": run_payload, "assignment": summary}
    if state in TERMINAL_ASSIGNMENT_STATES:
        return "work.run.finished", {
            "run_id": rec.assignment_id,
            "assignment_id": rec.assignment_id,
            "agent_id": rec.assignee,
            "session_id": rec.requester,
            "state": state,
            "status": "completed" if state == "Completed" else "failed",
            "roster_status": summary["roster_status"],
            "failure_reason": summary["failure_reason"],
            "assignment": summary,
        }
    return "work.run.updated", {"run": run_payload, "assignment": summary}
