"""Delta computation and bounded fingerprint tracking for Live Work events."""

from __future__ import annotations

import json
import logging
import threading
from collections import OrderedDict
from typing import Any, Callable, Mapping

from jaeger_orchestration.live_work import build_work_health_summary

from .live_work_sources import module_statuses, plans

logger = logging.getLogger(__name__)

MAX_RECEIPT_HISTORY = 500


def ensure_wiring_locks(rt: Any) -> None:
    if getattr(rt, "_live_work_health_lock", None) is None:
        rt._live_work_health_lock = threading.Lock()
    if getattr(rt, "_live_work_receipt_lock", None) is None:
        rt._live_work_receipt_lock = threading.Lock()
    if getattr(rt, "_live_work_plan_lock", None) is None:
        rt._live_work_plan_lock = threading.Lock()


def plan_fingerprint(plan: Mapping[str, Any]) -> tuple[Any, ...]:
    steps = []
    for step in plan.get("steps") or ():
        if isinstance(step, Mapping):
            steps.append((
                step.get("item_id"),
                step.get("state"),
                step.get("holder"),
                step.get("result"),
                json.dumps(step.get("verification") or {}, sort_keys=True, default=str),
            ))
    return (plan.get("state"), tuple(steps))


def receipt_marker(row: Mapping[str, Any]) -> tuple[str, str, float]:
    return (
        str(row.get("kind") or ""),
        str(row.get("outcome") or ""),
        float(row.get("recorded_at") or 0.0),
    )


def record_seen_receipts(
    seen: OrderedDict[str, tuple[str, str, float]],
    markers: Mapping[str, tuple[str, str, float]],
) -> None:
    for rid, marker in markers.items():
        seen[rid] = marker
        seen.move_to_end(rid)
    while len(seen) > MAX_RECEIPT_HISTORY:
        seen.popitem(last=False)


def health_summary_and_fingerprint(rt: Any) -> tuple[Any, tuple[tuple[str, tuple[str, int]], ...]]:
    summary = build_work_health_summary(module_statuses(rt))
    fp = tuple((item.module, (item.health, len(item.open_defects))) for item in summary.modules)
    return summary, fp


def seed_health(rt: Any) -> None:
    try:
        _, rt._live_work_health_fp = health_summary_and_fingerprint(rt)
    except (OSError, RuntimeError, ValueError, TypeError, KeyError):
        logger.debug("live work health seed failed", exc_info=True)
        rt._live_work_health_fp = ()


def resolve_repair_target(args: tuple[Any, ...], kwargs: Mapping[str, Any], fallback_rt: Any) -> Any:
    if args:
        return args[0]
    if "rt" in kwargs:
        return kwargs["rt"]
    return fallback_rt


def seed_receipts(rt: Any, receipts_fn: Callable[[Any, int], list[dict[str, Any]]]) -> None:
    ensure_wiring_locks(rt)
    with rt._live_work_receipt_lock:
        seen: OrderedDict[str, tuple[str, str, float]] = OrderedDict()
        try:
            markers = {str(row.get("receipt_id")): receipt_marker(row) for row in receipts_fn(rt, 50)}
            record_seen_receipts(seen, markers)
        except (OSError, RuntimeError, ValueError, TypeError, KeyError):
            logger.debug("live work receipt seed failed", exc_info=True)
        rt._live_work_receipt_fp = seen
        rt._live_work_receipt_seeded = True


def refresh_plan_deltas(
    rt: Any,
    *,
    publish_fn: Callable[[Any, str, Mapping[str, Any]], None],
    build_snapshot_fn: Callable[..., Any],
    build_sources_fn: Callable[[Any], Any],
) -> None:
    ensure_wiring_locks(rt)
    with rt._live_work_plan_lock:
        current = {str(plan.get("id") or plan.get("plan_id")): plan for plan in plans(rt, None)}
        previous: dict[str, tuple[Any, ...]] = getattr(rt, "_live_work_plan_fp", {})
        if not getattr(rt, "_live_work_plan_seeded", False):
            rt._live_work_plan_fp = {pid: plan_fingerprint(plan) for pid, plan in current.items()}
            rt._live_work_plan_seeded = True
            return
        for pid, plan in current.items():
            fp = plan_fingerprint(plan)
            if previous.get(pid) == fp:
                continue
            snap = build_snapshot_fn(build_sources_fn(rt))
            matched = next((item for item in snap.plans if item.plan_id == pid), None)
            if matched is None:
                continue
            publish_fn(rt, "work.plan.changed", {
                "plan_id": matched.plan_id,
                "state": matched.state,
                "done": matched.done,
                "verified": matched.verified,
                "total": matched.total,
            })
            old_steps = {row[0]: row for row in previous[pid][1]} if pid in previous else {}
            for step in matched.steps:
                marker = (
                    step.step_id,
                    step.state,
                    step.holder,
                    step.result,
                    json.dumps(dict(step.verification_detail), sort_keys=True, default=str),
                )
                if old_steps.get(step.step_id) != marker:
                    publish_fn(rt, "work.step.changed", {"step": step.to_dict()})
        rt._live_work_plan_fp = {pid: plan_fingerprint(plan) for pid, plan in current.items()}


def refresh_receipt_deltas(
    rt: Any,
    *,
    receipts_fn: Callable[[Any, int], list[dict[str, Any]]],
    publish_fn: Callable[[Any, str, Mapping[str, Any]], None],
) -> None:
    ensure_wiring_locks(rt)
    to_publish: list[dict[str, Any]] = []
    with rt._live_work_receipt_lock:
        try:
            current_rows = receipts_fn(rt, 50)
        except (OSError, RuntimeError, ValueError, TypeError, KeyError):
            logger.debug("live work receipt refresh failed", exc_info=True)
            return
        current = {str(row.get("receipt_id")): row for row in current_rows}
        markers = {rid: receipt_marker(row) for rid, row in current.items()}
        seen = getattr(rt, "_live_work_receipt_fp", None)
        if not isinstance(seen, OrderedDict):
            seen = OrderedDict(seen or {})
            rt._live_work_receipt_fp = seen
        if not getattr(rt, "_live_work_receipt_seeded", False):
            record_seen_receipts(seen, markers)
            rt._live_work_receipt_seeded = True
            return
        for rid, row in current.items():
            if seen.get(rid) == markers[rid]:
                continue
            if str(row.get("kind")) == "self_repair_apply":
                continue
            to_publish.append({
                "receipt_id": rid,
                "kind": row.get("kind"),
                "subject": row.get("subject"),
                "outcome": row.get("outcome"),
                "verifier": row.get("verifier") or "",
                "checks": list(row.get("checks") or []),
                "recorded_at": row.get("recorded_at") or 0.0,
            })
        record_seen_receipts(seen, markers)
    for receipt in to_publish:
        publish_fn(rt, "work.receipt.recorded", {"receipt": receipt})


__all__ = [
    "MAX_RECEIPT_HISTORY",
    "ensure_wiring_locks",
    "health_summary_and_fingerprint",
    "plan_fingerprint",
    "receipt_marker",
    "record_seen_receipts",
    "refresh_plan_deltas",
    "refresh_receipt_deltas",
    "resolve_repair_target",
    "seed_health",
    "seed_receipts",
]
