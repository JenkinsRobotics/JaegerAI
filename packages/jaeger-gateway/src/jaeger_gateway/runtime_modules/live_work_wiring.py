"""Thin gateway wiring for Live Work snapshots and work.* global delta events."""

from __future__ import annotations

import logging
import time
from typing import Any, Mapping

from jaeger_contracts.live_work import LIVE_WORK_SCHEMA
from jaeger_orchestration.live_work import (
    build_live_work_snapshot,
    build_work_health_summary,
    tool_file,
    tool_from_mapping,
)

from . import live_work_deltas as _deltas
from . import live_work_sources as _sources

logger = logging.getLogger(__name__)

_RUNTIME: Any = None
_MAX_RECEIPT_HISTORY = _deltas.MAX_RECEIPT_HISTORY
_receipts = _sources.receipts
_open_tools_map = _sources.open_tools_map
_agent_for_session = _sources.agent_for_session
_module_statuses = _sources.module_statuses
_active_runs = _sources.active_runs
_subagents = _sources.subagents
_plans = _sources.plans
_resolve_repair_target = _deltas.resolve_repair_target
_ensure_wiring_locks = _deltas.ensure_wiring_locks
_health_summary_and_fingerprint = _deltas.health_summary_and_fingerprint


def current_live_work_runtime() -> Any:
    return _RUNTIME


def build_sources(rt: Any):
    return _sources.build_sources(rt, receipts_fn=lambda target, limit: _receipts(target, limit))


def snapshot_for_runtime(rt: Any, *, project_id: str | None = None, receipts_limit: int = 20) -> dict[str, Any]:
    return _sources.snapshot_for_runtime(rt, project_id=project_id, receipts_limit=receipts_limit)


def _without_private_text(event: str, body: dict[str, Any]) -> dict[str, Any]:
    """Keep chat prompts and tool output off the global event feed.

    Turn prompts are never copied into run.task; only safe metadata labels
    (step title, tool name, file path, agent name, run status) are published.
    output_preview is always blanked on work.tool.finished.
    """
    run = body.get("run")
    if isinstance(run, Mapping) and run.get("kind") == "turn":
        safe = bool(body.pop("_safe_turn_label", False))
        if not safe and run.get("task"):
            body["run"] = {**dict(run), "task": ""}
    if event == "work.tool.finished" and body.get("output_preview"):
        body["output_preview"] = ""
    if event == "work.tool.progress":
        body["progress"] = _sources.safe_tool_progress(body.get("progress"))
        body["fraction"] = _sources.safe_tool_fraction(body.get("fraction"))
        body.pop("message", None)
    return body


def _publish(rt: Any, event: str, payload: Mapping[str, Any]) -> None:
    bus = getattr(rt, "global_bus", None)
    if bus is None or not callable(getattr(bus, "publish", None)):
        return
    body = {"schema": LIVE_WORK_SCHEMA, **dict(payload)}
    body = _without_private_text(event, body)
    try:
        bus.publish(event, body)
    except (RuntimeError, ValueError, TypeError, OSError):
        logger.debug("live work publish %s failed", event, exc_info=True)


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
    current = tool_from_mapping(_sources.safe_tool_mapping(opened[-1])).to_dict() if opened else None
    agent = _agent_for_session(rt, session_id)
    safe_label, resolved_plan, resolved_step = _sources.resolve_safe_turn_context(
        rt,
        agent,
        plan_id=str(payload.get("plan_id") or ""),
        step_id=str(payload.get("step_id") or ""),
        current_tool=current, session_id=session_id, request_id=request_id,
    )
    return {
        "run_id": request_id,
        "kind": "turn",
        "agent": agent,
        "session_id": session_id,
        "generation": int(generation or 0),
        "status": "waiting_approval" if payload.get("waiting_approval") else "running",
        "task": safe_label,
        "plan_id": resolved_plan,
        "step_id": resolved_step,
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
    if event == "todo.updated" and run_id:
        from .shared_objectives import current
        if current(rt, session_id, run_id):
            run = _run_payload(rt, session_id, payload, generation)
            _publish(rt, "work.run.updated", {"run": run, "_safe_turn_label": True})
        return
    if event == "run.started":
        run = _run_payload(rt, session_id, payload, generation)
        _publish(rt, "work.run.started", {"run": run, "_safe_turn_label": True})
        return
    if event in ("run.finished", "run.completed", "run.failed", "run.cancelled"):
        status = str(payload.get("verdict") or payload.get("status") or event.removeprefix("run."))
        from .shared_objectives import settle
        settle(rt, session_id, run_id, event, status)
        kind = str(payload.get("kind") or ("subagent" if str(session_id).startswith("sub_") else "turn"))
        is_bg = bool(payload.get("is_background") or kind == "subagent")
        _publish(rt, "work.run.finished", {
            "run_id": run_id,
            "session_id": session_id,
            "status": status,
            "kind": kind,
            "is_background": is_bg,
            "agent": str(payload.get("agent") or payload.get("bot_id") or "Ares"),
            "task": str(payload.get("task") or payload.get("step_title") or payload.get("summary") or ""),
        })
        open_map.pop(session_id, None)
        waiting = getattr(rt, "_live_work_waiting", None)
        if isinstance(waiting, set):
            waiting.discard(session_id)
            rt._tracked_approval_sessions.discard(session_id)
        return
    if event == "approval.requested":
        waiting = getattr(rt, "_live_work_waiting", None)
        if waiting is None:
            waiting = set()
            rt._live_work_waiting = waiting
        if payload.get("approval_id"):
            rt._tracked_approval_sessions.add(session_id)
        waiting.add(session_id)
        run = _run_payload(rt, session_id, {**dict(payload), "waiting_approval": True}, generation)
        run["status"] = "waiting_approval"
        _publish(rt, "work.run.updated", {"run": run, "_safe_turn_label": True})
        return
    if event == "approval.resolved":
        waiting = getattr(rt, "_live_work_waiting", None)
        if isinstance(waiting, set):
            waiting.discard(session_id)
            rt._tracked_approval_sessions.discard(session_id)
        run = _run_payload(rt, session_id, payload, generation)
        run["status"] = "running"
        _publish(rt, "work.run.updated", {"run": run, "_safe_turn_label": True})
        return
    if event == "tool.started":
        call_id = str(payload.get("call_id") or "")
        tool_name = str(payload.get("tool") or payload.get("tool_name") or "")
        from .shared_objectives import observe_tool
        observe_tool(rt, session_id, run_id, tool_name)
        fpath = tool_file(payload)
        tool = {
            "call_id": call_id,
            "tool": tool_name,
            "file": fpath,
            "summary": _sources.safe_tool_summary(tool_name, fpath),
            "started_at": time.time(),
            "progress": "",
            "fraction": None,
            "arguments": dict(payload.get("arguments") or {}) if isinstance(payload.get("arguments"), Mapping) else {},
        }
        open_map.setdefault(session_id, {})[call_id] = tool
        wire_tool = {k: tool[k] for k in ("call_id", "tool", "file", "summary", "started_at", "progress", "fraction")}
        _publish(rt, "work.tool.started", {"run_id": run_id, "session_id": session_id, "tool": wire_tool})
        return
    if event == "tool.progress":
        call_id = str(payload.get("call_id") or "")
        slot = open_map.setdefault(session_id, {}).get(call_id)
        progress = _sources.safe_tool_progress(payload.get("message") or payload.get("progress"))
        fraction = _sources.safe_tool_fraction(payload.get("fraction"))
        if slot is not None:
            slot["progress"] = progress
            if payload.get("fraction") is not None:
                slot["fraction"] = fraction
        _publish(rt, "work.tool.progress", {
            "run_id": run_id,
            "call_id": call_id,
            "progress": progress,
            "fraction": fraction,
        })
        return
    if event in ("tool.completed", "tool.failed"):
        call_id = str(payload.get("call_id") or "")
        prior = open_map.get(session_id, {}).pop(call_id, None) or {}
        fpath = tool_file(payload) or str(prior.get("file") or "")
        _publish(rt, "work.tool.finished", {
            "run_id": run_id,
            "call_id": call_id,
            "ok": event == "tool.completed" and bool(payload.get("ok", True)),
            "output_preview": "",
            "file": fpath,
        })


def refresh_plan_deltas(rt: Any) -> None:
    _deltas.refresh_plan_deltas(
        rt,
        publish_fn=_publish,
        build_snapshot_fn=build_live_work_snapshot,
        build_sources_fn=build_sources,
    )


def refresh_receipt_deltas(rt: Any) -> None:
    _deltas.refresh_receipt_deltas(rt, receipts_fn=_receipts, publish_fn=_publish)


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


def _refresh_health_deltas(rt: Any) -> None:
    try:
        summary, current = _health_summary_and_fingerprint(rt)
    except (OSError, RuntimeError, ValueError, TypeError, KeyError):
        logger.debug("live work health refresh failed", exc_info=True)
        return
    previous = dict(getattr(rt, "_live_work_health_fp", ()) or ())
    changed = [module for module, state in current if previous.get(module) != state]
    rt._live_work_health_fp = current
    for module in changed:
        _emit_health(rt, module, summary=summary)


def _after_evidence_write(rt: Any) -> None:
    _ensure_wiring_locks(rt)
    with rt._live_work_health_lock:
        if getattr(rt, "_live_work_health_busy", False):
            rt._live_work_health_dirty = True
            return
        rt._live_work_health_busy = True
    try:
        while True:
            try:
                _refresh_health_deltas(rt)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError):
                logger.debug("live work health observe failed", exc_info=True)
            with rt._live_work_health_lock:
                if not getattr(rt, "_live_work_health_dirty", False):
                    rt._live_work_health_busy = False
                    return
                rt._live_work_health_dirty = False
    except BaseException:
        with rt._live_work_health_lock:
            rt._live_work_health_busy = False
            rt._live_work_health_dirty = False
        raise


def _observe_global(rt: Any, rec: Mapping[str, Any]) -> None:
    event = str(rec.get("event") or "")
    if event.startswith("work."):
        return
    payload = rec.get("payload") if isinstance(rec.get("payload"), Mapping) else {}
    if event in ("work_plan.updated", "board.updated", "task_board.updated"):
        refresh_plan_deltas(rt)
    if event.startswith("subagent."):
        agent_id = str(payload.get("agent_id") or "")
        meta_map = getattr(rt, "_subagent_meta", {}) or {}
        sub_meta = meta_map.get(agent_id) if isinstance(meta_map, Mapping) else None
        sub_meta = sub_meta if isinstance(sub_meta, Mapping) else {}
        origin_sid = str(payload.get("origin_session") or payload.get("session_id") or sub_meta.get("origin_session") or "")
        if event == "subagent.spawned":
            _publish(rt, "work.run.started", {"run": {
                "run_id": agent_id,
                "kind": "subagent",
                "agent": str(payload.get("role") or sub_meta.get("role") or payload.get("title") or agent_id),
                "session_id": origin_sid,
                "generation": int(payload.get("generation") or 0),
                "status": "running",
                "task": str(payload.get("task") or payload.get("title") or ""),
                "plan_id": str(payload.get("goal_id") or ""),
                "step_id": str(payload.get("step_id") or ""),
                "current_tool": None,
                "started_at": float(payload.get("started_at") or time.time()),
            }})
        elif event in ("subagent.completed", "subagent.failed", "subagent.cancelled"):
            open_map = _open_tools_map(rt)
            if agent_id:
                open_map.pop(agent_id, None)
                waiting = getattr(rt, "_live_work_waiting", None)
                if isinstance(waiting, set):
                    waiting.discard(agent_id)
                tracked = getattr(rt, "_tracked_approval_sessions", None)
                if isinstance(tracked, set):
                    tracked.discard(agent_id)
            _publish(rt, "work.run.finished", {
                "run_id": agent_id,
                "session_id": origin_sid,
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


def _bind_receipt_writers(rt: Any) -> None:
    from . import self_repair_service

    if getattr(self_repair_service, "_live_work_receipt_wrapped", False):
        return
    original_verify = self_repair_service.self_repair_verify
    original_peer = self_repair_service.record_peer_verification

    def _verify(*args: Any, **kwargs: Any) -> Any:
        result = original_verify(*args, **kwargs)
        target = _resolve_repair_target(args, kwargs, current_live_work_runtime() or rt)
        try:
            if isinstance(result, Mapping) and result.get("repair_id") and result.get("ok") is False and "checks" in result:
                failures = getattr(target, "_live_work_verify_failures", None)
                if failures is None:
                    failures = set()
                    target._live_work_verify_failures = failures
                failures.add(str(result.get("repair_id")))
            refresh_receipt_deltas(target)
        except (OSError, RuntimeError, ValueError, TypeError, KeyError):
            logger.debug("live work verify receipt observe failed", exc_info=True)
        return result

    def _peer(*args: Any, **kwargs: Any) -> Any:
        result = original_peer(*args, **kwargs)
        target = _resolve_repair_target(args, kwargs, current_live_work_runtime() or rt)
        try:
            refresh_receipt_deltas(target)
        except (OSError, RuntimeError, ValueError, TypeError, KeyError):
            logger.debug("live work peer receipt observe failed", exc_info=True)
        return result

    self_repair_service.self_repair_verify = _verify
    self_repair_service.record_peer_verification = _peer
    self_repair_service._live_work_receipt_wrapped = True


def _on_board_change(rt: Any) -> None:
    refresh_plan_deltas(rt)
    refresh_receipt_deltas(rt)


def install_live_work(rt: Any) -> None:
    global _RUNTIME
    _RUNTIME = rt
    if getattr(rt, "_live_work_open_tools", None) is None:
        rt._live_work_open_tools = {}
    if getattr(rt, "_live_work_waiting", None) is None:
        rt._live_work_waiting = set()
    rt._tracked_approval_sessions = set()
    _ensure_wiring_locks(rt)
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
            except (RuntimeError, ValueError, TypeError, KeyError, OSError):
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
    _deltas.seed_receipts(rt, _receipts)
    _deltas.seed_health(rt)


__all__ = [
    "build_sources",
    "current_live_work_runtime",
    "install_live_work",
    "refresh_plan_deltas",
    "refresh_receipt_deltas",
    "snapshot_for_runtime",
]
