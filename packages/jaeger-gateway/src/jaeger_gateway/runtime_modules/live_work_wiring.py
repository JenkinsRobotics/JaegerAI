"""Build Live Work sources and republish session/run/tool/plan/health/receipt changes as work.*."""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Mapping

from jaeger_contracts.live_work import LIVE_WORK_SCHEMA
from jaeger_orchestration.live_work import (
    LiveWorkSources,
    build_live_work_snapshot,
    build_work_health_summary,
    tool_file,
)

logger = logging.getLogger(__name__)

_RUNTIME: Any = None
_MAX_RECEIPT_HISTORY = 500


def current_live_work_runtime() -> Any:
    return _RUNTIME


def _without_private_text(event: str, body: dict[str, Any]) -> dict[str, Any]:
    """Keep chat prompts and tool output off the global event feed.

    /v1/events/recent and /v1/events/global are cross-session surfaces, and the
    workbench privacy contract forbids one project's prompt or file contents from
    appearing there. Turn prompts (run.task) and output_preview are therefore
    blanked on published work.* deltas; the Live Work views render the task line
    only when it is non-empty, and the reducer only uses tool.finished to clear
    current_tool.
    """
    run = body.get("run")
    if isinstance(run, Mapping) and run.get("kind") == "turn" and run.get("task"):
        body["run"] = {**dict(run), "task": ""}
    if event == "work.tool.finished" and body.get("output_preview"):
        body["output_preview"] = ""
    return body


def _publish(rt: Any, event: str, payload: Mapping[str, Any]) -> None:
    bus = getattr(rt, "global_bus", None)
    if bus is None or not callable(getattr(bus, "publish", None)):
        return
    body = {"schema": LIVE_WORK_SCHEMA, **dict(payload)}
    body = _without_private_text(event, body)
    try:
        bus.publish(event, body)
    except Exception:
        logger.debug("live work publish %s failed", event, exc_info=True)


def _agent_for_session(rt: Any, session_id: str) -> str:
    if session_id.startswith("sess_bot_"):
        return session_id.removeprefix("sess_bot_") or "jaeger"
    store = getattr(rt, "store", None)
    if store is not None and callable(getattr(store, "get_session", None)):
        try:
            row = store.get_session(session_id) or {}
        except Exception:
            logger.debug("live work session lookup failed", exc_info=True)
            row = {}
        meta = row.get("metadata") if isinstance(row, Mapping) else {}
        if isinstance(meta, Mapping):
            agent = str(meta.get("agent_id") or meta.get("agent") or "").strip()
            if agent:
                return agent
    return "jaeger"


def _module_statuses(rt: Any):
    from .module_status_adapter import is_module_status_enabled

    adapter = getattr(rt, "module_status", None)
    if not is_module_status_enabled() or adapter is None:
        return None
    service = getattr(adapter, "service", adapter)
    if service is None or not callable(getattr(service, "status_answer", None)):
        return None
    return service.status_answer()


def _active_runs(rt: Any) -> list[dict[str, Any]]:
    coordinator = getattr(rt, "coordinator", None)
    if coordinator is None or not callable(getattr(coordinator, "active_runs", None)):
        return []
    rows = []
    for item in coordinator.active_runs():
        row = dict(item)
        sid = str(row.get("session_id") or "")
        row["agent"] = _agent_for_session(rt, sid)
        waiting = getattr(rt, "_live_work_waiting", None)
        if isinstance(waiting, set) and sid in waiting:
            row["status"] = "waiting_approval"
        rows.append(row)
    return rows


def _subagents(rt: Any) -> list[dict[str, Any]]:
    orch = getattr(rt, "subagents", None)
    if orch is None or not callable(getattr(orch, "list_agents", None)):
        return []
    return [dict(item) for item in orch.list_agents(include_completed=False, limit=100)]


def _plans(rt: Any, project_id: str | None) -> list[dict[str, Any]]:
    board = getattr(rt, "task_board", None)
    if board is None:
        return []
    if project_id:
        plans = board.list_plans_for_project(project_id)
    else:
        plans = board.list_plans(limit=60)
    out: list[dict[str, Any]] = []
    for plan in plans:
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


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        logger.debug("live work receipt read failed: %s", path, exc_info=True)
        return None
    return data if isinstance(data, dict) else None


def _receipts(rt: Any, limit: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    state_dir = getattr(rt, "state_dir", None)
    repair_dir = Path(state_dir) / "self_repair" if state_dir else None
    if repair_dir is not None and repair_dir.is_dir():
        for path in repair_dir.glob("*.meta.json"):
            data = _read_json(path)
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
            data = _read_json(path)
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
            data = _read_json(path)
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


def _open_tools_map(rt: Any) -> dict[str, dict[str, dict[str, Any]]]:
    open_map = getattr(rt, "_live_work_open_tools", None)
    if open_map is None:
        open_map = {}
        rt._live_work_open_tools = open_map
    return open_map


def build_sources(rt: Any) -> LiveWorkSources:
    open_map = _open_tools_map(rt)

    def open_tools(session_id: str) -> list[dict[str, Any]]:
        return list((open_map.get(session_id) or {}).values())

    def latest_seq() -> int:
        bus = getattr(rt, "global_bus", None)
        if bus is None or not callable(getattr(bus, "latest_seq", None)):
            return 0
        return int(bus.latest_seq())

    return LiveWorkSources(
        module_statuses=lambda: _module_statuses(rt),
        active_runs=lambda: _active_runs(rt),
        subagents=lambda: _subagents(rt),
        open_tools=open_tools,
        plans=lambda project_id: _plans(rt, project_id),
        receipts=lambda limit: _receipts(rt, limit),
        latest_seq=latest_seq,
    )


def snapshot_for_runtime(rt: Any, *, project_id: str | None = None, receipts_limit: int = 20) -> dict[str, Any]:
    sources = getattr(rt, "live_work_sources", None) or build_sources(rt)
    snap = build_live_work_snapshot(sources, project_id=project_id, receipts_limit=receipts_limit)
    return snap.to_dict()


def _run_payload(rt: Any, session_id: str, payload: Mapping[str, Any], generation: int) -> dict[str, Any]:
    request_id = str(payload.get("request_id") or "")
    coordinator = getattr(rt, "coordinator", None)
    if not request_id and coordinator is not None and callable(getattr(coordinator, "active_runs", None)):
        for row in coordinator.active_runs():
            if row.get("session_id") == session_id:
                request_id = str(row.get("request_id") or "")
                generation = int(row.get("generation") or generation)
                break
    open_map = _open_tools_map(rt)
    opened = list((open_map.get(session_id) or {}).values())
    current = None
    if opened:
        from jaeger_orchestration.live_work import tool_from_mapping
        current = tool_from_mapping(opened[-1]).to_dict()
    return {
        "run_id": request_id,
        "kind": "turn",
        "agent": _agent_for_session(rt, session_id),
        "session_id": session_id,
        "generation": int(generation or 0),
        "status": "waiting_approval" if payload.get("waiting_approval") else "running",
        "task": str(payload.get("prompt") or payload.get("task") or ""),
        "plan_id": str(payload.get("plan_id") or ""),
        "step_id": str(payload.get("step_id") or ""),
        "current_tool": current,
        "started_at": float(payload.get("created_at") or time.time()),
    }


def _observe_hub(rt: Any, rec: Mapping[str, Any]) -> None:
    event = str(rec.get("event") or "")
    session_id = str(rec.get("session_id") or "")
    payload = rec.get("payload") if isinstance(rec.get("payload"), Mapping) else {}
    generation = int(rec.get("generation") or 0)
    open_map = _open_tools_map(rt)
    run_id = str(payload.get("request_id") or "")
    if event == "run.started":
        _publish(rt, "work.run.started", {"run": _run_payload(rt, session_id, payload, generation)})
        return
    if event in ("run.finished", "run.completed", "run.failed", "run.cancelled"):
        status = str(payload.get("verdict") or payload.get("status") or event.removeprefix("run."))
        _publish(rt, "work.run.finished", {"run_id": run_id, "session_id": session_id, "status": status})
        open_map.pop(session_id, None)
        waiting = getattr(rt, "_live_work_waiting", None)
        if isinstance(waiting, set):
            waiting.discard(session_id)
        return
    if event == "approval.requested":
        waiting = getattr(rt, "_live_work_waiting", None)
        if waiting is None:
            waiting = set()
            rt._live_work_waiting = waiting
        waiting.add(session_id)
        run = _run_payload(rt, session_id, {**dict(payload), "waiting_approval": True}, generation)
        run["status"] = "waiting_approval"
        _publish(rt, "work.run.updated", {"run": run})
        return
    if event == "approval.resolved":
        waiting = getattr(rt, "_live_work_waiting", None)
        if isinstance(waiting, set):
            waiting.discard(session_id)
        run = _run_payload(rt, session_id, payload, generation)
        run["status"] = "running"
        _publish(rt, "work.run.updated", {"run": run})
        return
    if event == "tool.started":
        call_id = str(payload.get("call_id") or "")
        tool = {
            "call_id": call_id,
            "tool": str(payload.get("tool") or payload.get("tool_name") or ""),
            "file": tool_file(payload),
            "summary": str(payload.get("summary") or payload.get("tool") or ""),
            "started_at": time.time(),
            "progress": "",
            "fraction": None,
            "arguments": dict(payload.get("arguments") or {}) if isinstance(payload.get("arguments"), Mapping) else {},
        }
        open_map.setdefault(session_id, {})[call_id] = tool
        _publish(rt, "work.tool.started", {"run_id": run_id, "session_id": session_id, "tool": {k: tool[k] for k in ("call_id", "tool", "file", "summary", "started_at", "progress", "fraction")}})
        return
    if event == "tool.progress":
        call_id = str(payload.get("call_id") or "")
        slot = open_map.setdefault(session_id, {}).get(call_id)
        if slot is not None:
            slot["progress"] = str(payload.get("message") or payload.get("progress") or "")
            if payload.get("fraction") is not None:
                slot["fraction"] = payload.get("fraction")
        fraction = payload.get("fraction")
        _publish(rt, "work.tool.progress", {
            "run_id": run_id,
            "call_id": call_id,
            "progress": str(payload.get("message") or payload.get("progress") or ""),
            "fraction": None if fraction is None else float(fraction),
        })
        return
    if event in ("tool.completed", "tool.failed"):
        call_id = str(payload.get("call_id") or "")
        open_map.get(session_id, {}).pop(call_id, None)
        _publish(rt, "work.tool.finished", {
            "run_id": run_id,
            "call_id": call_id,
            "ok": event == "tool.completed" and bool(payload.get("ok", True)),
            "output_preview": str(payload.get("output") or "")[:1000],
            "file": tool_file(payload),
        })


def _plan_fingerprint(plan: Mapping[str, Any]) -> tuple[Any, ...]:
    steps = []
    for step in plan.get("steps") or ():
        if isinstance(step, Mapping):
            steps.append((step.get("item_id"), step.get("state"), step.get("holder"), step.get("result"), json.dumps(step.get("verification") or {}, sort_keys=True, default=str)))
    return (plan.get("state"), tuple(steps))


def refresh_plan_deltas(rt: Any) -> None:
    current = {str(plan.get("id") or plan.get("plan_id")): plan for plan in _plans(rt, None)}
    previous: dict[str, tuple[Any, ...]] = getattr(rt, "_live_work_plan_fp", {})
    if not getattr(rt, "_live_work_plan_seeded", False):
        rt._live_work_plan_fp = {pid: _plan_fingerprint(plan) for pid, plan in current.items()}
        rt._live_work_plan_seeded = True
        return
    for pid, plan in current.items():
        fp = _plan_fingerprint(plan)
        if previous.get(pid) == fp:
            continue
        from jaeger_orchestration.live_work import build_live_work_snapshot
        snap = build_live_work_snapshot(build_sources(rt))
        matched = next((item for item in snap.plans if item.plan_id == pid), None)
        if matched is None:
            continue
        _publish(rt, "work.plan.changed", {
            "plan_id": matched.plan_id,
            "state": matched.state,
            "done": matched.done,
            "verified": matched.verified,
            "total": matched.total,
        })
        old_steps = {}
        if pid in previous:
            old_steps = {row[0]: row for row in previous[pid][1]}
        for step in matched.steps:
            marker = (step.step_id, step.state, step.holder, step.result, json.dumps(dict(step.verification_detail), sort_keys=True, default=str))
            if old_steps.get(step.step_id) != marker:
                _publish(rt, "work.step.changed", {"step": step.to_dict()})
    rt._live_work_plan_fp = {pid: _plan_fingerprint(plan) for pid, plan in current.items()}


def _observe_global(rt: Any, rec: Mapping[str, Any]) -> None:
    event = str(rec.get("event") or "")
    if event.startswith("work."):
        return
    payload = rec.get("payload") if isinstance(rec.get("payload"), Mapping) else {}
    if event in ("work_plan.updated", "board.updated", "task_board.updated"):
        refresh_plan_deltas(rt)
    if event.startswith("subagent."):
        agent_id = str(payload.get("agent_id") or "")
        if event == "subagent.spawned":
            _publish(rt, "work.run.started", {"run": {
                "run_id": agent_id,
                "kind": "subagent",
                "agent": str(payload.get("role") or payload.get("title") or agent_id),
                "session_id": str(payload.get("session_id") or ""),
                "generation": int(payload.get("generation") or 0),
                "status": "running",
                "task": str(payload.get("task") or payload.get("title") or ""),
                "plan_id": str(payload.get("goal_id") or ""),
                "step_id": str(payload.get("step_id") or ""),
                "current_tool": None,
                "started_at": float(payload.get("started_at") or time.time()),
            }})
        elif event in ("subagent.completed", "subagent.failed", "subagent.cancelled"):
            _publish(rt, "work.run.finished", {
                "run_id": agent_id,
                "session_id": str(payload.get("session_id") or ""),
                "status": event.removeprefix("subagent."),
            })
    if event in ("self_repair.completed", "self_repair.rolled_back"):
        rid = str(payload.get("repair_id") or "")
        _publish(rt, "work.receipt.recorded", {"receipt": {
            "receipt_id": f"{rid}:apply",
            "kind": "self_repair_apply",
            "subject": rid,
            "outcome": "pass" if event == "self_repair.completed" else "fail",
            "verifier": "",
            "checks": [],
            "recorded_at": time.time(),
        }})
    if "module" in event and "status" in event:
        _emit_health(rt, str(payload.get("module") or ""))


def _emit_health(rt: Any, module: str, *, summary: Any = None) -> None:
    health = summary if summary is not None else build_work_health_summary(_module_statuses(rt))
    counts = {
        "up": health.up,
        "degraded": health.degraded,
        "down": health.down,
        "off": health.off,
        "unknown": health.unknown,
    }
    chosen = next((item for item in health.modules if item.module == module), None)
    if chosen is None and health.modules:
        chosen = health.modules[0]
    if chosen is None:
        return
    _publish(rt, "work.health.changed", {"module": chosen.to_dict(), "counts": counts})


def _ensure_wiring_locks(rt: Any) -> None:
    if getattr(rt, "_live_work_health_lock", None) is None:
        rt._live_work_health_lock = threading.Lock()
    if getattr(rt, "_live_work_receipt_lock", None) is None:
        rt._live_work_receipt_lock = threading.Lock()
    if getattr(rt, "_live_work_receipt_seen", None) is None:
        rt._live_work_receipt_seen = OrderedDict()


def install_live_work(rt: Any) -> None:
    global _RUNTIME
    _RUNTIME = rt
    rt._live_work_installed = True
    _ensure_wiring_locks(rt)
    if getattr(rt, "_live_work_open_tools", None) is None:
        rt._live_work_open_tools = {}
    if getattr(rt, "_live_work_waiting", None) is None:
        rt._live_work_waiting = set()
    rt.live_work_sources = build_sources(rt)
    rt.live_work_snapshot = lambda project_id=None, receipts_limit=20: snapshot_for_runtime(
        rt, project_id=project_id, receipts_limit=receipts_limit
    )
    hub = getattr(rt, "hub", None)
    if hub is not None and not getattr(hub, "_live_work_wrapped", False):
        original = hub.publish

        def _wrapped(session_id: str, event: str, payload: Mapping[str, Any], *, generation: int | None = None):
            rec = original(session_id, event, payload, generation=generation)
            try:
                _observe_hub(rt, rec)
            except Exception:
                logger.debug("live work hub observe failed", exc_info=True)
            return rec

        hub.publish = _wrapped
        hub._live_work_wrapped = True
    bus = getattr(rt, "global_bus", None)
    if bus is not None and callable(getattr(bus, "on_event", None)) and not getattr(rt, "_live_work_bus_bound", False):
        bus.on_event("*", lambda rec: _observe_global(rt, rec))
        rt._live_work_bus_bound = True
    board = getattr(rt, "task_board", None)
    if board is not None and callable(getattr(board, "on_change", None)) and not getattr(rt, "_live_work_board_bound", False):
        board.on_change(lambda: _on_board_change(rt))
        rt._live_work_board_bound = True
    _bind_health_evidence(rt)
    _bind_receipt_writers(rt)
    refresh_plan_deltas(rt)
    _seed_receipts(rt)
    _seed_health(rt)


def _health_summary_and_fingerprint(rt: Any) -> tuple[Any, tuple[tuple[str, tuple[str, int]], ...]]:
    summary = build_work_health_summary(_module_statuses(rt))
    fp = tuple((item.module, (item.health, len(item.open_defects))) for item in summary.modules)
    return summary, fp


def _seed_health(rt: Any) -> None:
    try:
        _, fp = _health_summary_and_fingerprint(rt)
        rt._live_work_health_fp = fp
    except Exception:
        logger.debug("live work health seed failed", exc_info=True)
        rt._live_work_health_fp = ()


def _refresh_health_deltas(rt: Any) -> None:
    try:
        summary, current = _health_summary_and_fingerprint(rt)
    except Exception:
        logger.debug("live work health refresh failed", exc_info=True)
        return
    previous = dict(getattr(rt, "_live_work_health_fp", ()) or ())
    changed = [module for module, health in current if previous.get(module) != health]
    rt._live_work_health_fp = current
    for module in changed:
        _emit_health(rt, module, summary=summary)


def _after_evidence_write(rt: Any) -> None:
    _ensure_wiring_locks(rt)
    lock: threading.Lock = rt._live_work_health_lock
    with lock:
        if getattr(rt, "_live_work_health_busy", False):
            rt._live_work_health_pending = True
            return
        rt._live_work_health_busy = True
    try:
        while True:
            with lock:
                rt._live_work_health_pending = False
            try:
                _refresh_health_deltas(rt)
            except Exception:
                logger.debug("live work health observe failed", exc_info=True)
            with lock:
                if not getattr(rt, "_live_work_health_pending", False):
                    rt._live_work_health_busy = False
                    return
    except BaseException:
        with lock:
            rt._live_work_health_busy = False
            rt._live_work_health_pending = False
        raise


def _bind_health_evidence(rt: Any) -> None:
    adapter = getattr(rt, "module_status", None)
    if adapter is None:
        return
    ledger = getattr(adapter, "ledger", None)
    if ledger is not None and callable(getattr(ledger, "append", None)) and not getattr(ledger, "_live_work_append_wrapped", False):
        original_append = ledger.append

        def _append(evidence: Any) -> Any:
            result = original_append(evidence)
            if result:
                _after_evidence_write(rt)
            return result

        ledger.append = _append
        ledger._live_work_append_wrapped = True
    service = getattr(adapter, "service", None)
    if service is None or not callable(getattr(service, "record_evidence", None)):
        return
    if getattr(service, "_live_work_evidence_wrapped", False):
        return
    original = service.record_evidence

    def _wrapped(evidence: Any) -> Any:
        result = original(evidence)
        _after_evidence_write(rt)
        return result

    service.record_evidence = _wrapped
    service._live_work_evidence_wrapped = True


def _on_board_change(rt: Any) -> None:
    refresh_plan_deltas(rt)
    refresh_receipt_deltas(rt)


def _receipt_marker(row: Mapping[str, Any]) -> tuple[str, str, float]:
    try:
        recorded_at = float(row.get("recorded_at") or 0.0)
    except (TypeError, ValueError):
        recorded_at = 0.0
    return (str(row.get("kind")), str(row.get("outcome")), recorded_at)


def _record_seen_receipts(seen: OrderedDict[str, tuple[str, str, float]], markers: Mapping[str, tuple[str, str, float]]) -> None:
    for rid, marker in markers.items():
        seen[rid] = marker
        seen.move_to_end(rid)
    while len(seen) > _MAX_RECEIPT_HISTORY:
        seen.popitem(last=False)


def _seed_receipts(rt: Any) -> None:
    _ensure_wiring_locks(rt)
    with rt._live_work_receipt_lock:
        try:
            rows = _receipts(rt, 50)
            markers = {str(row.get("receipt_id")): _receipt_marker(row) for row in rows}
            _record_seen_receipts(rt._live_work_receipt_seen, markers)
            rt._live_work_receipt_fp = markers
        except Exception:
            logger.debug("live work receipt seed failed", exc_info=True)
            rt._live_work_receipt_fp = {}
        rt._live_work_receipt_seeded = True


def refresh_receipt_deltas(rt: Any) -> None:
    _ensure_wiring_locks(rt)
    with rt._live_work_receipt_lock:
        try:
            current_rows = _receipts(rt, 50)
        except Exception:
            logger.debug("live work receipt refresh failed", exc_info=True)
            return
        current = {str(row.get("receipt_id")): row for row in current_rows}
        markers = {rid: _receipt_marker(row) for rid, row in current.items()}
        seen: OrderedDict[str, tuple[str, str, float]] = rt._live_work_receipt_seen
        if not getattr(rt, "_live_work_receipt_seeded", False):
            _record_seen_receipts(seen, markers)
            rt._live_work_receipt_fp = markers
            rt._live_work_receipt_seeded = True
            return
        for rid, row in current.items():
            marker = markers[rid]
            if seen.get(rid) == marker:
                continue
            if str(row.get("kind")) == "self_repair_apply":
                continue
            _publish(rt, "work.receipt.recorded", {"receipt": {
                "receipt_id": rid,
                "kind": row.get("kind"),
                "subject": row.get("subject"),
                "outcome": row.get("outcome"),
                "verifier": row.get("verifier") or "",
                "checks": list(row.get("checks") or []),
                "recorded_at": row.get("recorded_at") or 0.0,
            }})
        _record_seen_receipts(seen, markers)
        rt._live_work_receipt_fp = markers


def _resolve_repair_target(args: tuple[Any, ...], kwargs: Mapping[str, Any], fallback_rt: Any) -> Any:
    candidate = args[0] if args else kwargs.get("rt")
    if candidate is not None and getattr(candidate, "_live_work_installed", False):
        return candidate
    return current_live_work_runtime() or fallback_rt


def _bind_receipt_writers(rt: Any) -> None:
    from . import self_repair_service

    if getattr(self_repair_service, "_live_work_receipt_wrapped", False):
        return
    original_verify = self_repair_service.self_repair_verify
    original_peer = self_repair_service.record_peer_verification

    def _verify(*args: Any, **kwargs: Any) -> Any:
        result = original_verify(*args, **kwargs)
        target = _resolve_repair_target(args, kwargs, rt)
        try:
            if isinstance(result, Mapping) and result.get("repair_id") and result.get("ok") is False and "checks" in result:
                failures = getattr(target, "_live_work_verify_failures", None)
                if failures is None:
                    failures = set()
                    target._live_work_verify_failures = failures
                failures.add(str(result.get("repair_id")))
            refresh_receipt_deltas(target)
        except Exception:
            logger.debug("live work verify receipt observe failed", exc_info=True)
        return result

    def _peer(*args: Any, **kwargs: Any) -> Any:
        result = original_peer(*args, **kwargs)
        target = _resolve_repair_target(args, kwargs, rt)
        try:
            refresh_receipt_deltas(target)
        except Exception:
            logger.debug("live work peer receipt observe failed", exc_info=True)
        return result

    self_repair_service.self_repair_verify = _verify
    self_repair_service.record_peer_verification = _peer
    self_repair_service._live_work_receipt_wrapped = True


__all__ = ["build_sources", "current_live_work_runtime", "install_live_work", "refresh_plan_deltas", "snapshot_for_runtime"]
