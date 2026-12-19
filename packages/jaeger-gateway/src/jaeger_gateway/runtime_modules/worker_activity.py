"""Show bounded worker activity and deliver commands to exactly one live run."""

from __future__ import annotations

import math
import re
from typing import Any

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


def _recent(rt: Any, agent_id: str) -> list[dict[str, Any]]:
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
        if len(progress) == 5:
            break
    return progress[::-1]


def _direct_chat(rt: Any, role: str) -> str | None:
    sid = f"sess_bot_{role}"
    session = rt.store.get_session(sid)
    meta = (session or {}).get("metadata") or {}
    return sid if meta.get("kind") == "bot_dm" and meta.get("bot_id") == role else None


def _worker_row(rt: Any, agent: dict[str, Any], chats: dict[str, str | None]) -> dict[str, Any]:
    aid = agent["agent_id"]
    role = agent["role"]
    row = {k: agent[k] for k in _FIELDS if k in agent}
    row.setdefault("control_revision", 0)
    if agent.get("delivery_failures"):
        row["delivery_incomplete"] = True
    row["progress"] = _recent(rt, aid)
    profile = rt.subagents.effective_profile(aid)
    if profile:
        row.update(
            project=profile.workspace.name, read_only=profile.read_only_default
        )
    meta = rt._subagent_meta.get(aid) or {}
    selected = str(meta.get("model_id") or "")
    if re.fullmatch(r"[a-zA-Z0-9._:/-]{1,128}", selected) and "://" not in selected:
        row["selected_model"] = selected
    origin = meta.get("origin_session")
    if origin and rt.store.get_session(origin):
        row["origin_session"] = origin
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
    return {"ok": True, "subagents": rows}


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
    row["result_ready"] = bool(rt.subagents.result_ready(aid))
    row["can_stop"] = agent.get("status") == "running"
    row["can_resume"] = agent.get("status") != "running"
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
