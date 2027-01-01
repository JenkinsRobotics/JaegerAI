"""Show bounded worker activity and deliver commands to exactly one live run."""

from __future__ import annotations

import math
import re
from typing import Any

from ..agent_registry import resolve_agent_id

_PHASES = {
    "step.model_start",
    "turn.recovery_wait",
    "turn.cancelled",
    "turn.aborted",
    "turn.complete",
}
_FIELDS = (
    "agent_id",
    "role",
    "title",
    "started_at",
    "finished_at",
    "status",
    "steps",
    "control_revision",
    "control_state",
)


def _recent(rt: Any, agent_id: str, limit: int = 5) -> list[dict[str, Any]]:
    progress = []
    for event in reversed(rt.events.history(agent_id)):
        kind = event.event_type
        if kind == "tool.result":
            tool = event.payload.get("tool")
            if not isinstance(tool, str) or not re.fullmatch(
                r"[a-zA-Z0-9._:-]{1,64}", tool
            ):
                continue
            progress.append(
                {"event": kind, "tool": tool, "ok": event.payload.get("ok") is True}
            )
        elif kind in _PHASES:
            progress.append({"event": kind})
        if len(progress) == limit:
            break
    return progress[::-1]


def _direct_chat(rt: Any, role: str) -> str | None:
    sid = f"sess_bot_{role}"
    session = rt.store.get_session(sid)
    meta = (session or {}).get("metadata") or {}
    return sid if meta.get("kind") == "bot_dm" and meta.get("bot_id") == role else None


def _derive_worker_activity_state(status: str, progress: list[dict[str, Any]], *, finished_at: Any) -> str:
    norm = str(status or "").strip().lower()
    if norm == "running" and finished_at:
        return "completed"
    if norm in ("completed", "done"):
        return "completed"
    if norm in ("failed", "error"):
        return "failed"
    if norm in ("cancelled", "canceled", "stopped"):
        return "cancelled"
    if norm in ("paused", "pausing"):
        return "paused"
    if norm in ("needs_input", "waiting_approval", "blocked"):
        return "blocked"
    if norm == "queued":
        return "queued"
    if norm != "running":
        return "idle"
    last_ev = progress[-1].get("event") if progress else ""
    if last_ev == "turn.complete":
        return "completed"
    if last_ev in ("turn.cancelled", "turn.aborted"):
        return "cancelled"
    if last_ev == "turn.recovery_wait":
        return "paused"
    if last_ev == "tool.result":
        return "executing"
    if last_ev == "step.model_start":
        return "thinking"
    return "executing"


def _worker_row(rt: Any, agent: dict[str, Any], chats: dict[str, str | None]) -> dict[str, Any]:
    aid = agent["agent_id"]
    role = agent["role"]
    row = {k: agent[k] for k in _FIELDS if k in agent}
    row.setdefault("control_revision", 0)
    row["worker_id"] = aid
    row["owner_agent"] = resolve_agent_id(role) or str(role or "").strip().lower() or "jaeger"
    row["is_temporary"] = str(aid).startswith("sub_")
    if agent.get("delivery_failures"):
        row["delivery_incomplete"] = True
    progress = _recent(rt, aid)
    row["progress"] = progress
    activity_state = _derive_worker_activity_state(
        str(row.get("status") or ""), progress, finished_at=row.get("finished_at")
    )
    if activity_state in {"thinking", "executing"} and agent.get("execution_started_at", 0) is None:
        activity_state = "queued"
    row["activity_state"] = activity_state
    # Reconcile stale "running" status when a terminal event or finish timestamp is already present.
    if row.get("status") == "running" and activity_state in ("completed", "cancelled", "failed"):
        row["status"] = activity_state
    profile = rt.subagents.effective_profile(aid)
    if profile:
        row.update(
            project=profile.workspace.name, read_only=profile.read_only_default
        )
    meta = rt._subagent_meta.get(aid) or {}
    selected = str(meta.get("model_id") or "")
    if re.fullmatch(r"[a-zA-Z0-9._:/-]{1,128}", selected) and "://" not in selected:
        row["selected_model"] = selected
    if execution := meta.get("execution") or agent.get("execution"):
        row["execution"] = execution
        proof = agent.get("structured_result") or {}
        row["verification_status"] = "blocked" if execution.get("review_reason") else proof.get("verification_status", "unverified")
    if planner := meta.get("planner_model"):
        row["planner_model"] = planner
    if meta.get("review_pending"):
        row["planner_review"] = "queued"
    elif rid := meta.get("review_request"):
        request = rt.store.get_request(rid)
        if request and request.get("session_id") == meta.get("origin_session"):
            row["planner_review"] = request["status"]
    if row.get("status") == "running":
        row.update(live_tokens=meta.get("live_tokens", 0), live_calls=meta.get("live_calls", 0))
    origin = meta.get("origin_session")
    if origin and rt.store.get_session(origin):
        row["origin_session"] = origin
        if meta.get("spawn_request_id"):
            row["parent_request"] = meta["spawn_request_id"]
        row["scope"] = "conversation"
    else:
        row["scope"] = "global"
    if meta.get("resumed_from"):
        row["resumed_from"] = str(meta["resumed_from"])
    if role not in chats:
        chats[role] = _direct_chat(rt, role)
    if chats[role]:
        row["direct_session"] = chats[role]
    return row


def worker_activity(rt: Any) -> dict[str, Any]:
    rows = []
    chats: dict[str, str | None] = {}
    for agent in rt.subagents.list_agents(include_completed=True, limit=24):
        rows.append(_worker_row(rt, agent, chats))
    return {"ok": True, "subagents": rows, "running_count": sum(a.get("status") == "running" for a in rows)}


def worker_detail(rt: Any, agent_id: str) -> dict[str, Any]:
    aid = str(agent_id or "").strip()
    if not aid:
        return {"ok": False, "error": "agent_id is required.", "not_found": True}
    agent = rt.subagents.get_agent(aid)
    if agent is None:
        return {"ok": False, "error": "Subagent not found.", "not_found": True}
    row = _worker_row(rt, agent, {})
    meta = rt._subagent_meta.get(aid) or {}
    if meta.get("goal_id"):
        row["goal_id"] = str(meta["goal_id"])
    from jaeger_orchestration.plan_artifacts import sanitize_artifact_text

    # Only the owner detail endpoint includes the bounded public answer. Exclude
    # model deliberation, tool arguments, stdout and resume transcripts.
    row["progress"] = _recent(rt, aid, limit=32)
    summary = (agent.get("structured_result") or {}).get("summary")
    if summary and row.get("origin_session"):
        row["report"] = sanitize_artifact_text(summary, max_len=900)
    row["result_ready"] = bool(rt.subagents.result_ready(aid))
    row["can_stop"] = row.get("status") == "running"
    row["can_resume"] = row.get("status") != "running"
    return {"ok": True, "subagent": row}


def control_worker(rt: Any, payload: dict[str, Any]) -> dict[str, Any]:
    revision = payload.get("control_revision")
    started = payload.get("started_at")
    message = payload.get("message", "")
    kind = payload.get("kind")
    if (
        payload.keys()
        - {"agent_id", "control_revision", "kind", "message", "started_at"}
        or type(revision) is not int
        or revision < 0
        or type(started) not in (int, float)
        or not 0 < started < math.inf
        or kind not in ("steer", "abort")
        or not isinstance(message, str)
        or len(message) > 4000
        or bool(message.strip()) != (kind == "steer")
    ):
        raise ValueError("Invalid worker command. Check the assignment and message.")
    return rt.subagents.control_live(
        payload["agent_id"],
        started_at=started,
        control_revision=revision,
        kind=kind,
        message=message.strip(),
    )
