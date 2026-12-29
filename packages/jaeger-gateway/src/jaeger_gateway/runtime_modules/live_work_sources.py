"""Read-only Live Work source collectors and safe-label resolvers."""

from __future__ import annotations

import json
import logging
import math
from pathlib import Path
from typing import Any, Mapping

from jaeger_orchestration import (
    get_plan_artifacts,
    get_plan_supervision,
    list_active_run_links,
)
from jaeger_orchestration.live_work import (
    LiveWorkSources,
    build_live_work_snapshot,
    tool_file,
    tool_from_mapping,
)

logger = logging.getLogger(__name__)

SAFE_TOOL_PROGRESS = frozenset({
    "running", "starting", "working", "finishing", "done", "failed", "queued", "waiting",
})


def safe_tool_progress(value: Any) -> str:
    """Return progress only when it is a fixed, allowlisted status token."""
    if isinstance(value, str) and value in SAFE_TOOL_PROGRESS:
        return value
    return ""


def safe_tool_fraction(value: Any) -> float | None:
    """Return a finite numeric fraction; never publish text placed in this field."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        logger.debug("Ignored non-numeric live work tool fraction")
        return None
    try:
        number = float(value)
    except OverflowError:
        logger.debug("Ignored out-of-range live work tool fraction")
        return None
    if not math.isfinite(number):
        logger.debug("Ignored non-finite live work tool fraction")
        return None
    return number


def safe_tool_mapping(tool: Mapping[str, Any]) -> dict[str, Any]:
    """Copy a tool state with only safe progress metadata."""
    safe = {k: v for k, v in tool.items() if k != "message"}
    safe["progress"] = safe_tool_progress(tool.get("progress"))
    safe["fraction"] = safe_tool_fraction(tool.get("fraction"))
    return safe


def open_tools_map(rt: Any) -> dict[str, dict[str, dict[str, Any]]]:
    open_map = getattr(rt, "_live_work_open_tools", None)
    if open_map is None:
        open_map = {}
        rt._live_work_open_tools = open_map
    return open_map


def agent_for_session(rt: Any, session_id: str) -> str:
    if session_id.startswith("sess_bot_"):
        return session_id.removeprefix("sess_bot_") or "jaeger"
    store = getattr(rt, "store", None)
    if store is not None and callable(getattr(store, "get_session", None)):
        try:
            row = store.get_session(session_id) or {}
        except (OSError, RuntimeError, ValueError, TypeError, KeyError):
            logger.debug("live work session lookup failed", exc_info=True)
            row = {}
        meta = row.get("metadata") if isinstance(row, Mapping) else {}
        if isinstance(meta, Mapping):
            agent = str(meta.get("bot_id") or meta.get("agent_id") or meta.get("agent") or "").strip()
            if agent:
                return agent
    return "jaeger"


def module_statuses(rt: Any):
    from .module_status_adapter import is_module_status_enabled

    adapter = getattr(rt, "module_status", None)
    if not is_module_status_enabled() or adapter is None:
        return None
    service = getattr(adapter, "service", adapter)
    if service is None or not callable(getattr(service, "status_answer", None)):
        return None
    return service.status_answer()


def plans(rt: Any, project_id: str | None) -> list[dict[str, Any]]:
    board = getattr(rt, "task_board", None)
    if board is None:
        return []
    if project_id:
        raw_plans = board.list_plans_for_project(project_id)
    else:
        raw_plans = board.list_plans(limit=60)
    out: list[dict[str, Any]] = []
    for plan in raw_plans:
        row = dict(plan)
        steps = []
        for iid in row.get("item_ids") or ():
            item = board.get(iid) if callable(getattr(board, "get", None)) else None
            if item is None:
                continue
            steps.append(item.to_dict() if hasattr(item, "to_dict") else dict(item))
        row["steps"] = steps
        source = row.get("source") if isinstance(row.get("source"), Mapping) else {}
        row["project_id"] = str(row.get("project_id") or source.get("project_id") or "")
        out.append(row)
    return out


def safe_tool_summary(tool_name: str, file_path: str) -> str:
    clean_tool = str(tool_name or "").strip()
    clean_file = str(file_path or "").strip()
    if clean_tool and clean_file:
        return f"{clean_tool}: {clean_file}"
    return clean_tool or clean_file


def resolve_safe_turn_context(
    rt: Any,
    agent: str,
    *,
    plan_id: str = "",
    step_id: str = "",
    current_tool: Mapping[str, Any] | None = None,
    session_id: str = "", request_id: str = "",
) -> tuple[str, str, str]:
    """Return (safe_task_label, resolved_plan_id, resolved_step_id) using only safe metadata."""
    resolved_plan = str(plan_id or "").strip()
    resolved_step = str(step_id or "").strip()
    if not resolved_step and not resolved_plan and session_id and request_id:
        from .shared_objectives import current
        label = current(rt, session_id, request_id)
        if label:
            return label, "", ""
    step_title = ""
    board = getattr(rt, "task_board", None)
    if board is not None:
        if resolved_step and callable(getattr(board, "get", None)):
            item = board.get(resolved_step)
            if item is not None:
                step_title = str(getattr(item, "title", "") or "").strip()
                if not resolved_plan:
                    resolved_plan = str(getattr(item, "goal_id", "") or "").strip()
        if not step_title and callable(getattr(board, "list_plans", None)):
            for plan in plans(rt, None):
                pid = str(plan.get("id") or plan.get("plan_id") or "")
                for step in plan.get("steps") or ():
                    if not isinstance(step, Mapping):
                        continue
                    sid = str(step.get("item_id") or step.get("step_id") or "")
                    if resolved_step and sid == resolved_step:
                        step_title = str(step.get("title") or "").strip()
                        resolved_plan = resolved_plan or pid
                        break
                    if not resolved_step and str(step.get("state") or "") == "working":
                        labels = step.get("labels") if isinstance(step.get("labels"), Mapping) else {}
                        owner = str(labels.get("step_owner") or step.get("for_bot") or "").strip()
                        holder = str(step.get("holder") or "").strip()
                        if agent and agent in (owner, holder):
                            step_title = str(step.get("title") or "").strip()
                            resolved_step = sid
                            resolved_plan = resolved_plan or pid
                            break
                if step_title:
                    break
    if step_title:
        return step_title, resolved_plan, resolved_step
    if isinstance(current_tool, Mapping):
        tool_label = safe_tool_summary(
            str(current_tool.get("tool") or ""),
            str(current_tool.get("file") or ""),
        )
        if tool_label:
            return tool_label, resolved_plan, resolved_step
    return "", resolved_plan, resolved_step


def active_runs(rt: Any) -> list[dict[str, Any]]:
    coordinator = getattr(rt, "coordinator", None)
    if coordinator is None or not callable(getattr(coordinator, "active_runs", None)):
        return []
    open_map = open_tools_map(rt)
    rows = []
    for item in coordinator.active_runs():
        row = dict(item)
        sid = str(row.get("session_id") or "")
        agent = agent_for_session(rt, sid)
        row["agent"] = agent
        from .shared_objectives import waiting_for_approval
        if waiting_for_approval(rt, sid):
            row["status"] = "waiting_approval"
        opened = list((open_map.get(sid) or {}).values())
        current = tool_from_mapping(safe_tool_mapping(opened[-1])).to_dict() if opened else None
        safe_label, pid, step_id = resolve_safe_turn_context(
            rt,
            agent,
            plan_id=str(row.get("plan_id") or ""),
            step_id=str(row.get("step_id") or ""),
            current_tool=current, session_id=sid, request_id=str(row.get("request_id") or ""),
        )
        row["task"] = safe_label
        if pid:
            row["plan_id"] = pid
        if step_id:
            row["step_id"] = step_id
        rows.append(row)
    return rows


def _reconcile_stale_live_state(rt: Any, live_session_ids: set[str]) -> None:
    """Prune stale open-tool and waiting-approval markers for sessions/workers no longer active."""
    open_map = open_tools_map(rt)
    for sid in list(open_map.keys()):
        if sid not in live_session_ids:
            open_map.pop(sid, None)
    waiting = getattr(rt, "_live_work_waiting", None)
    if isinstance(waiting, set):
        for sid in list(waiting):
            if sid not in live_session_ids:
                waiting.discard(sid)
    tracked = getattr(rt, "_tracked_approval_sessions", None)
    if isinstance(tracked, set):
        for sid in list(tracked):
            if sid not in live_session_ids:
                tracked.discard(sid)


def subagents(rt: Any) -> list[dict[str, Any]]:
    orch = getattr(rt, "subagents", None)
    if orch is None or not callable(getattr(orch, "list_agents", None)):
        return []
    meta_map = getattr(rt, "_subagent_meta", {}) or {}
    out: list[dict[str, Any]] = []
    live_ids: set[str] = set()
    coordinator = getattr(rt, "coordinator", None)
    if coordinator is not None and callable(getattr(coordinator, "active_runs", None)):
        for run in coordinator.active_runs():
            sid = str(run.get("session_id") or "")
            if sid:
                live_ids.add(sid)
    for raw in orch.list_agents(include_completed=False, limit=100):
        row = dict(raw)
        if row.get("finished_at"):
            continue
        aid = str(row.get("agent_id") or "")
        meta = meta_map.get(aid) if isinstance(meta_map, Mapping) else None
        meta = meta if isinstance(meta, Mapping) else {}
        origin_sid = str(meta.get("origin_session") or row.get("session_id") or "").strip()
        if not origin_sid:
            pid = str(row.get("parent_id") or "").strip()
            if pid and pid not in ("coordinator", "sess_jaeger_agents"):
                origin_sid = pid
        if origin_sid:
            row["session_id"] = origin_sid
            live_ids.add(origin_sid)
        if aid:
            row["worker_id"] = aid
            live_ids.add(aid)
        role = str(row.get("role") or meta.get("role") or "").strip()
        if role:
            row["owner_agent"] = role
        row["scope"] = "conversation" if origin_sid else "global"
        out.append(row)
    _reconcile_stale_live_state(rt, live_ids)
    return out


def read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        logger.debug("live work receipt read failed: %s", path, exc_info=True)
        return None
    return data if isinstance(data, dict) else None


def receipts(rt: Any, limit: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    state_dir = getattr(rt, "state_dir", None)
    repair_dir = Path(state_dir) / "self_repair" if state_dir else None
    if repair_dir is not None and repair_dir.is_dir():
        for path in repair_dir.glob("*.meta.json"):
            data = read_json(path)
            if not data:
                continue
            verification = data.get("verification") if isinstance(data.get("verification"), Mapping) else {}
            rid = str(data.get("repair_id") or path.name.removesuffix(".meta.json"))
            observed = getattr(rt, "_live_work_verify_failures", None)
            failed_seen = isinstance(observed, set) and rid in observed
            if not data.get("verified") and not verification and not failed_seen:
                continue
            checks = verification.get("checks") if isinstance(verification.get("checks"), list) else []
            rows.append({
                "receipt_id": f"{rid}:verify",
                "kind": "self_repair_verify",
                "subject": rid,
                "outcome": "pass" if data.get("verified") else "fail",
                "verifier": str(verification.get("verify_level") or ""),
                "checks": [c for c in checks if isinstance(c, Mapping)],
                "recorded_at": float(verification.get("verified_at") or data.get("updated_at") or 0.0),
            })
        for path in repair_dir.glob("*.peer.json"):
            data = read_json(path)
            if not data:
                continue
            rid = str(data.get("repair_id") or path.name.removesuffix(".peer.json"))
            rows.append({
                "receipt_id": f"{rid}:peer",
                "kind": "self_repair_peer",
                "subject": rid,
                "outcome": "pass" if str(data.get("verdict") or "").lower() == "approved" else "fail",
                "verifier": str(data.get("verifier") or ""),
                "checks": [],
                "recorded_at": float(data.get("recorded_at") or 0.0),
            })
        for path in repair_dir.glob("*.receipt.json"):
            data = read_json(path)
            if not data:
                continue
            rid = str(data.get("repair_id") or path.name.removesuffix(".receipt.json"))
            rows.append({
                "receipt_id": f"{rid}:apply",
                "kind": "self_repair_apply",
                "subject": rid,
                "outcome": "pass" if str(data.get("status") or "") == "applied" else "fail",
                "verifier": "",
                "checks": [],
                "recorded_at": float(data.get("recorded_at") or data.get("finished_at") or 0.0),
            })
    board = getattr(rt, "task_board", None)
    if board is not None and callable(getattr(board, "list_plans", None)):
        for plan in board.list_plans(limit=60):
            for iid in plan.get("item_ids") or ():
                item = board.get(iid) if callable(getattr(board, "get", None)) else None
                if item is None:
                    continue
                verification = dict(getattr(item, "verification", None) or {})
                if not verification:
                    continue
                status = str(verification.get("status") or "").lower()
                ok = verification.get("ok")
                if status == "verified" or ok is True:
                    outcome = "pass"
                elif status in ("failed", "fail") or ok is False:
                    outcome = "fail"
                else:
                    continue
                rows.append({
                    "receipt_id": f"{item.item_id}:step",
                    "kind": "step_verify",
                    "subject": item.item_id,
                    "outcome": outcome,
                    "verifier": str(verification.get("verifier") or ""),
                    "checks": [],
                    "recorded_at": float(verification.get("verified_at") or getattr(item, "updated_at", 0.0) or 0.0),
                })
    rows.sort(key=lambda row: float(row.get("recorded_at") or 0.0), reverse=True)
    return rows[: max(1, min(int(limit), 50))]


def build_sources(rt: Any, *, receipts_fn: Any = None) -> LiveWorkSources:
    open_map = open_tools_map(rt)
    get_receipts = receipts_fn or receipts

    def open_tools(session_id: str) -> list[dict[str, Any]]:
        return [safe_tool_mapping(tool) for tool in (open_map.get(session_id) or {}).values()]

    def latest_seq() -> int:
        bus = getattr(rt, "global_bus", None)
        if bus is None or not callable(getattr(bus, "latest_seq", None)):
            return 0
        return int(bus.latest_seq())

    def _run_links() -> dict[str, dict[str, Any]]:
        board = getattr(rt, "task_board", None)
        if board is None:
            return {}
        return list_active_run_links(board)

    def _plan_artifacts(plan_id: str) -> dict[str, dict[str, Any]]:
        board = getattr(rt, "task_board", None)
        if board is None:
            return {}
        return get_plan_artifacts(board, plan_id)

    def _plan_supervision(plan_id: str) -> dict[str, Any] | None:
        board = getattr(rt, "task_board", None)
        if board is None:
            return None
        return get_plan_supervision(board, plan_id)

    return LiveWorkSources(
        module_statuses=lambda: module_statuses(rt),
        active_runs=lambda: active_runs(rt),
        subagents=lambda: subagents(rt),
        open_tools=open_tools,
        plans=lambda project_id: plans(rt, project_id),
        receipts=lambda limit: get_receipts(rt, limit),
        latest_seq=latest_seq,
        run_links=_run_links,
        plan_artifacts=_plan_artifacts,
        plan_supervision=_plan_supervision,
    )


def snapshot_for_runtime(rt: Any, *, project_id: str | None = None, receipts_limit: int = 20) -> dict[str, Any]:
    sources = getattr(rt, "live_work_sources", None) or build_sources(rt)
    snap = build_live_work_snapshot(sources, project_id=project_id, receipts_limit=receipts_limit)
    return snap.to_dict()


__all__ = [
    "active_runs",
    "agent_for_session",
    "build_sources",
    "module_statuses",
    "open_tools_map",
    "plans",
    "read_json",
    "receipts",
    "resolve_safe_turn_context",
    "safe_tool_summary",
    "snapshot_for_runtime",
    "subagents",
    "tool_file",
]
