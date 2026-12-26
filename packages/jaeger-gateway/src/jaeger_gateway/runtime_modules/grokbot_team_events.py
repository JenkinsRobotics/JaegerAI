"""Event-routine filter matching and inbound channel activation helpers for Grok Bot routines."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Mapping
from typing import Any

from jaeger_orchestration import RoutineError
from jaeger_orchestration.routines import routine_lifecycle_status

logger = logging.getLogger(__name__)


def rotate_routine_webhook_token(rt: Any, routine_id: str) -> dict[str, Any]:
    """Rotate a webhook routine's secret token and return the updated routine with the new secret."""
    routine = rt.routines.rotate_webhook_token(routine_id)
    return {"ok": True, "routine": routine.to_dict(include_secret=True)}


def _resolve_payload_path(payload: Mapping[str, Any], path: str) -> tuple[bool, Any]:
    cur: Any = payload
    for seg in path.split("."):
        if not isinstance(cur, Mapping) or seg not in cur:
            return False, None
        cur = cur[seg]
    return True, cur


def _matches_event_filter(event_filter: str, *, event_type: str, payload: Mapping[str, Any]) -> bool:
    flt = str(event_filter or "").strip()
    if not flt:
        return True
    if "=" in flt:
        clauses = [c.strip() for c in flt.split(",") if c.strip()]
        if not clauses:
            return True
        for clause in clauses:
            if "=" not in clause:
                return False
            key, expected = clause.split("=", 1)
            key = key.strip()
            expected_low = expected.strip().lower()
            if not key:
                return False
            if key.lower() in ("type", "event", "event_type"):
                if str(event_type or "").strip().lower() != expected_low:
                    return False
                continue
            found, val = _resolve_payload_path(payload, key)
            if not found:
                return False
            if isinstance(val, (list, tuple, set)):
                if not any(str(item).strip().lower() == expected_low for item in val):
                    return False
            elif str(val).strip().lower() != expected_low:
                return False
        return True
    needle = flt.lower()
    if needle in str(event_type or "").lower():
        return True
    try:
        haystack = json.dumps(payload, sort_keys=True, default=str)[:8000].lower()
    except Exception:
        logger.debug("handled exception in grokbot_team_events", exc_info=True)
        haystack = str(payload)[:8000].lower()
    return needle in haystack


def _matches_event_source(routine_source: str, incoming_source: str, payload: Mapping[str, Any]) -> bool:
    raw = str(routine_source or "").strip().lower()
    if not raw or raw == "*":
        return True
    tokens = {tok.strip() for tok in raw.split(",") if tok.strip()}
    if "*" in tokens or incoming_source in tokens:
        return True
    if incoming_source == "email" and str(payload.get("provider") or "").strip().lower() == "gmail" and "gmail" in tokens:
        return True
    return bool(incoming_source == "gmail" and "email" in tokens)


def activate_event_routines_impl(
    rt: Any,
    event_source: str,
    *,
    dispatch_fn: Callable[..., dict[str, Any]],
    event_type: str = "",
    payload: Mapping[str, Any] | None = None,
    dry_run: bool = False,
    now: float | None = None,
) -> dict[str, Any]:
    """Match and dispatch enabled event-triggered routines for an inbound event."""
    src = str(event_source or "").strip().lower()
    if not src:
        raise RoutineError("invalid_event_source", "event_source is required.", status=400)
    etype = str(event_type or "").strip()
    event_payload = dict(payload) if isinstance(payload, Mapping) else {}
    ts = time.time() if now is None else float(now)
    routines = rt.routines.list_routines(enabled_only=True)
    matched: list[dict[str, Any]] = []
    triggered: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    trigger_envelope = {
        "event_source": src,
        "event_type": etype,
        "payload": event_payload,
        "received_at": ts,
    }
    for routine in routines:
        if routine.trigger_type != "event":
            continue
        if not _matches_event_source(routine.event_source, src, event_payload):
            continue
        if not _matches_event_filter(routine.event_filter, event_type=etype, payload=event_payload):
            continue
        entry = {
            "routine_id": routine.routine_id,
            "bot_id": routine.bot_id,
            "name": routine.name,
            "event_source": routine.event_source,
            "event_filter": routine.event_filter,
        }
        status = routine_lifecycle_status(routine, now=ts)
        if status != "active":
            if status == "expired" and not dry_run:
                try:
                    rt.routines.set_enabled(routine.routine_id, False)
                except Exception:
                    logger.debug("Suppressed exception", exc_info=True)
            skipped.append({**entry, "reason": status})
            continue
        matched.append(entry)
        if dry_run:
            continue
        try:
            # Count before dispatch so a synchronous completion is not
            # overwritten by record_trigger_run setting last_status='running'.
            rt.routines.record_trigger_run(routine.routine_id, now=ts)
            res = dispatch_fn(rt, routine, trigger_payload=trigger_envelope)
            if res.get("ok"):
                triggered.append({**entry, "run": res})
            else:
                rt.routines.record_outcome(routine.routine_id, str(res.get("error") or "failed"))
                errors.append({**entry, "error": str(res.get("error") or "dispatch_failed")})
        except Exception as exc:
            logger.debug("handled exception in grokbot_team_events", exc_info=True)
            errors.append({**entry, "error": str(exc)})
    if not dry_run and triggered and getattr(rt, "global_bus", None) is not None:
        try:
            rt.global_bus.publish(
                "routine.event_activated",
                {
                    "event_source": src,
                    "event_type": etype,
                    "matched_count": len(matched),
                    "triggered_count": len(triggered),
                    "skipped_count": len(skipped),
                    "routine_ids": [t["routine_id"] for t in triggered],
                },
            )
        except Exception:
            logger.debug("handled exception in grokbot_team_events", exc_info=True)
    return {
        "ok": True,
        "event_source": src,
        "event_type": etype,
        "dry_run": bool(dry_run),
        "matched_count": len(matched),
        "triggered_count": len(triggered),
        "skipped_count": len(skipped),
        "matched": matched,
        "triggered": triggered,
        "skipped": skipped,
        "errors": errors,
    }
