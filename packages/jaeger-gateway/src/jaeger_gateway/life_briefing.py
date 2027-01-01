"""Turnkey personal life briefing aggregator (daily & weekly).

Combines six personal-operations domains into a single structured brief + Markdown render:
  1. Calendar (upcoming events)
  2. Mail Steward summary (aggregate readiness / triage counts; never leaks raw bodies)
  3. Commitments (local intake actions & pending reply drafts)
  4. Tasks (TaskBoard / Kanban open items)
  5. Finance alerts (upcoming bills, budget warnings, anomalies — optional `jaeger-finance`)
  6. Routines (active scheduled routines & open routine incidents)

Every absent, disabled, or failing source is explicitly disclosed in `disclosures` and
in the rendered brief — never silently faked or omitted.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime
from typing import Any

from .dispatch import resolve_dispatch_session_id

logger = logging.getLogger(__name__)

_HORIZON_DAYS: dict[str, int] = {"daily": 1, "weekly": 7}


def _parse_as_of(value: str | date | None) -> date:
    if value is None:
        return date.today()
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value).strip()[:10])


def _section_unavailable(reason: str, *, status: str = "unavailable") -> dict[str, Any]:
    return {
        "status": status,
        "available": False,
        "disclosure": reason,
        "count": 0,
        "items": [],
    }


def _collect_calendar(days: int, *, runtime: Any, calendar_provider: Callable[[int], Any] | None) -> dict[str, Any]:
    if calendar_provider is None and runtime is not None and getattr(runtime, "portable_core", False):
        return _section_unavailable("Calendar is disabled in portable_core mode.", status="disabled")
    fn = calendar_provider
    if fn is None and runtime is not None and callable(getattr(runtime, "_apple_calendar_tool", None)):
        fn = lambda span: runtime._apple_calendar_tool({"action": "list_events", "days": span})
    if fn is None:
        return _section_unavailable("Calendar source is not configured.")
    try:
        raw = fn(days)
    except Exception as exc:
        logger.debug("Life briefing calendar probe failed: %s", exc, exc_info=True)
        return _section_unavailable(f"Calendar source returned an error ({type(exc).__name__}).", status="error")

    if isinstance(raw, Mapping):
        if raw.get("ok") is False:
            err = str(raw.get("error") or "calendar unavailable")
            return _section_unavailable(f"Calendar unavailable: {err}")
        events = list(raw.get("events") or raw.get("items") or [])
    elif isinstance(raw, list):
        events = list(raw)
    else:
        return _section_unavailable("Calendar provider returned an unexpected payload.", status="error")

    return {"status": "ok", "available": True, "disclosure": None, "count": len(events), "items": events}


def _collect_mail_steward(*, runtime: Any, mail_steward: Any) -> dict[str, Any]:
    plugins = getattr(runtime, "plugin_runtime", None)
    if plugins is not None and plugins.service("mail-manager", "workflow") is None:
        return _section_unavailable("Plugin disabled.")
    svc = mail_steward if mail_steward is not None else getattr(runtime, "mail_steward", None)
    if svc is None:
        return _section_unavailable("Mail Steward service is not configured.")
    try:
        readiness = dict(svc.readiness()) if callable(getattr(svc, "readiness", None)) else {}
        snap = dict(svc.snapshot()) if callable(getattr(svc, "snapshot", None)) else {}
    except Exception as exc:
        logger.debug("Life briefing Mail Steward probe failed: %s", exc, exc_info=True)
        return _section_unavailable(f"Mail Steward summary failed ({type(exc).__name__}).", status="error")

    enabled = bool(readiness.get("enabled", snap.get("enabled", False)))
    scan_ready = bool(readiness.get("scan_ready", False))
    blockers = list(readiness.get("blocking_reasons") or [])
    if not enabled and not scan_ready:
        detail = f" ({'; '.join(str(b) for b in blockers[:3])})" if blockers else ""
        return {
            "status": "disabled",
            "available": False,
            "disclosure": f"Mail Steward is disabled or not scan-ready{detail}.",
            "count": 0,
            "items": [],
            "summary": {
                "enabled": enabled,
                "scan_ready": scan_ready,
                "execution_mode": readiness.get("execution_mode") or snap.get("execution_mode") or "off",
                "blocking_reasons": blockers,
            },
        }

    state = snap.get("state") if isinstance(snap.get("state"), Mapping) else {}
    last_summary = state.get("last_summary") if isinstance(state.get("last_summary"), Mapping) else {}
    summary = {
        "enabled": enabled,
        "scan_ready": scan_ready,
        "execution_mode": readiness.get("execution_mode") or snap.get("execution_mode") or "propose_only",
        "accounts_count": int(readiness.get("accounts_count") or snap.get("accounts_count") or 0),
        "last_summary": dict(last_summary),
        "pending_proposals": int(last_summary.get("proposed") or snap.get("pending_proposals") or 0),
    }
    return {
        "status": "ok",
        "available": True,
        "disclosure": None,
        "count": summary["pending_proposals"],
        "items": [],
        "summary": summary,
    }


def _collect_commitments(*, runtime: Any, intake_service: Any, intake_store: Any) -> dict[str, Any]:
    svc = intake_service if intake_service is not None else getattr(runtime, "intake_service", None)
    if svc is None:
        store = intake_store if intake_store is not None else getattr(runtime, "intake_store", None)
        if store is None:
            return _section_unavailable("Knowledge intake / commitments store is not configured.")
        from .runtime_modules.intake_runtime_service import IntakeRuntimeService

        svc = IntakeRuntimeService(store=store, enable_triage=False)

    try:
        data = svc.list_commitments(status="proposed", include_drafts=True, limit=50)
    except Exception as exc:
        logger.debug("Life briefing commitments query failed: %s", exc, exc_info=True)
        return _section_unavailable(f"Commitments query failed ({type(exc).__name__}).", status="error")

    commitments = list(data.get("commitments") or [])
    drafts = list(data.get("drafts") or [])
    enabled_sources = int(data.get("enabled_sources_count") or 0)
    if enabled_sources == 0 and not commitments and not drafts:
        return {
            "status": "disabled",
            "available": False,
            "disclosure": "Knowledge intake sources are all switched OFF; no commitments collected.",
            "count": 0,
            "items": [],
            "drafts": [],
            "enabled_sources_count": 0,
        }

    disclosure = (
        "All intake sources are currently switched OFF; showing previously stored commitments only."
        if enabled_sources == 0
        else None
    )
    return {
        "status": "ok",
        "available": True,
        "disclosure": disclosure,
        "count": len(commitments),
        "items": commitments,
        "drafts": drafts,
        "drafts_count": len(drafts),
        "enabled_sources_count": enabled_sources,
    }


def _collect_tasks(*, runtime: Any, task_board: Any) -> dict[str, Any]:
    board = task_board
    if board is None and runtime is not None:
        board = getattr(runtime, "task_board", None) or getattr(runtime, "board", None)
    if board is None:
        return _section_unavailable("Task board is not configured.")
    try:
        items: list[dict[str, Any]] = []
        if callable(getattr(board, "list_items", None)):
            raw_items = board.list_items(state=("working", "needs_person", "ready"), limit=50)
            items = [it.to_dict() if hasattr(it, "to_dict") else dict(it) for it in raw_items]
        elif callable(getattr(board, "list_cards", None)):
            raw_cards = [c for c in board.list_cards(limit=50) if getattr(c, "column", "") != "done"]
            items = [c.to_dict() if hasattr(c, "to_dict") else dict(c) for c in raw_cards]
        else:
            return _section_unavailable("Task board does not expose a supported listing interface.", status="error")
    except Exception as exc:
        logger.debug("Life briefing task board query failed: %s", exc, exc_info=True)
        return _section_unavailable(f"Task board query failed ({type(exc).__name__}).", status="error")

    return {"status": "ok", "available": True, "disclosure": None, "count": len(items), "items": items}


def _collect_finance_alerts(ref_date: date, days: int, *, runtime: Any, finance_store: Any) -> dict[str, Any]:
    plugins = getattr(runtime, "plugin_runtime", None)
    if plugins is not None and plugins.service("personal-finance", "workflow") is None:
        return _section_unavailable("Plugin disabled.")
    try:
        import jaeger_finance as finance_mod
    except ImportError:
        return _section_unavailable("Optional package 'jaeger-finance' is not installed.")

    store = finance_store if finance_store is not None else getattr(runtime, "finance_store", None)
    if store is None:
        return _section_unavailable("Personal finance ledger is not configured.")

    bill_horizon = 7 if days <= 1 else 14
    month = ref_date.strftime("%Y-%m")
    try:
        analyzer = finance_mod.FinanceAnalyzer(store)
        bills = [b.to_dict() for b in analyzer.upcoming_bill_alerts(as_of=ref_date, horizon_days=bill_horizon)]
        budgets = [
            b.to_dict()
            for b in analyzer.monthly_budget_status(month)
            if b.status in ("warning", "exceeded")
        ]
        anomalies = [a.to_dict() for a in analyzer.detect_spend_anomalies(as_of=ref_date)]
        pending_proposals = [p.to_dict() for p in store.list_proposals(status="pending")]
    except Exception as exc:
        logger.debug("Life briefing finance analyzer failed: %s", exc, exc_info=True)
        return _section_unavailable(f"Finance alerts failed ({type(exc).__name__}).", status="error")

    total_alerts = len(bills) + len(budgets) + len(anomalies)
    return {
        "status": "ok",
        "available": True,
        "disclosure": None,
        "advisory_only": True,
        "auto_spend_enabled": False,
        "count": total_alerts,
        "items": bills,
        "upcoming_bills": bills,
        "budget_warnings": budgets,
        "spend_anomalies": anomalies,
        "pending_proposals": pending_proposals,
    }


def _collect_routines(*, runtime: Any, routines_source: Any, gateway_store: Any) -> dict[str, Any]:
    try:
        if routines_source is not None:
            if callable(routines_source):
                rows = list(routines_source())
            elif callable(getattr(routines_source, "list_routines", None)):
                rows = [r.to_dict() if hasattr(r, "to_dict") else dict(r) for r in routines_source.list_routines()]
            else:
                rows = list(routines_source)
            return {"status": "ok", "available": True, "disclosure": None, "count": len(rows), "items": rows, "open_incidents": []}

        store = gateway_store if gateway_store is not None else getattr(runtime, "store", None)
        if store is not None and callable(getattr(store, "list_routines", None)):
            dispatch_sid = resolve_dispatch_session_id(store)
            rows = list(store.list_routines(dispatch_sid))
            incidents = (
                list(store.list_routine_incidents(dispatch_sid, state="open", limit=25))
                if callable(getattr(store, "list_routine_incidents", None))
                else []
            )
            return {
                "status": "ok",
                "available": True,
                "disclosure": None,
                "count": len(rows),
                "items": rows,
                "open_incidents": incidents,
            }

        rt_routines = getattr(runtime, "routines", None) if runtime is not None else None
        if rt_routines is not None and callable(getattr(rt_routines, "list_routines", None)):
            rows = [r.to_dict() if hasattr(r, "to_dict") else dict(r) for r in rt_routines.list_routines()]
            return {"status": "ok", "available": True, "disclosure": None, "count": len(rows), "items": rows, "open_incidents": []}
    except Exception as exc:
        logger.debug("Life briefing routines query failed: %s", exc, exc_info=True)
        return _section_unavailable(f"Routines query failed ({type(exc).__name__}).", status="error")

    return _section_unavailable("Routines store is not configured.")


def _build_highlights(sections: Mapping[str, Mapping[str, Any]]) -> list[str]:
    highlights: list[str] = []
    cal = sections["calendar"]
    if cal["available"]:
        highlights.append(f"Calendar: {cal['count']} upcoming event(s).")
    mail = sections["mail_steward"]
    if mail["available"]:
        summary = mail.get("summary") or {}
        highlights.append(
            f"Mail Steward ({summary.get('execution_mode', 'propose_only')}): {mail['count']} pending triage proposal(s)."
        )
    comm = sections["commitments"]
    if comm["available"]:
        highlights.append(
            f"Commitments: {comm['count']} open action(s), {comm.get('drafts_count', 0)} reply draft(s)."
        )
    tasks = sections["tasks"]
    if tasks["available"]:
        highlights.append(f"Tasks: {tasks['count']} active task(s) on board.")
    fin = sections["finance_alerts"]
    if fin["available"]:
        highlights.append(
            f"Finance alerts: {len(fin.get('upcoming_bills') or [])} upcoming bill(s), "
            f"{len(fin.get('budget_warnings') or [])} budget warning(s), "
            f"{len(fin.get('spend_anomalies') or [])} spend anomaly(ies)."
        )
    routines = sections["routines"]
    if routines["available"]:
        inc = len(routines.get("open_incidents") or [])
        highlights.append(f"Routines: {routines['count']} scheduled routine(s), {inc} open incident(s).")
    return highlights


def _render_markdown(
    *,
    horizon: str,
    as_of_iso: str,
    highlights: list[str],
    disclosures: list[str],
) -> str:
    title = f"# {horizon.capitalize()} Life Briefing ({as_of_iso})"
    lines = [title, ""]
    lines.append("## Highlights")
    if highlights:
        lines.extend(f"- {item}" for item in highlights)
    else:
        lines.append("- No active sources reported items for this window.")
    if disclosures:
        lines.extend(["", "## Source Disclosures"])
        lines.extend(f"- {note}" for note in disclosures)
    return "\n".join(lines) + "\n"


def build_life_briefing(
    *,
    horizon: str = "daily",
    as_of: str | date | None = None,
    runtime: Any = None,
    calendar_provider: Callable[[int], Any] | None = None,
    mail_steward: Any = None,
    intake_store: Any = None,
    intake_service: Any = None,
    task_board: Any = None,
    finance_store: Any = None,
    routines_source: Any = None,
    gateway_store: Any = None,
) -> dict[str, Any]:
    """Aggregate Calendar, Mail Steward, Commitments, Tasks, Finance alerts, and Routines."""
    norm_horizon = str(horizon or "daily").strip().lower()
    if norm_horizon not in _HORIZON_DAYS:
        raise ValueError(f"Unsupported horizon {horizon!r}; expected 'daily' or 'weekly'.")
    days = _HORIZON_DAYS[norm_horizon]
    ref_date = _parse_as_of(as_of)

    sections: dict[str, dict[str, Any]] = {
        "calendar": _collect_calendar(days, runtime=runtime, calendar_provider=calendar_provider),
        "mail_steward": _collect_mail_steward(runtime=runtime, mail_steward=mail_steward),
        "commitments": _collect_commitments(
            runtime=runtime,
            intake_service=intake_service,
            intake_store=intake_store,
        ),
        "tasks": _collect_tasks(runtime=runtime, task_board=task_board),
        "finance_alerts": _collect_finance_alerts(ref_date, days, runtime=runtime, finance_store=finance_store),
        "routines": _collect_routines(
            runtime=runtime,
            routines_source=routines_source,
            gateway_store=gateway_store,
        ),
    }

    sources_available = [name for name, sec in sections.items() if sec["available"]]
    sources_unavailable = [name for name, sec in sections.items() if not sec["available"]]
    disclosures = [
        f"{name}: {sec['disclosure']}"
        for name, sec in sections.items()
        if sec.get("disclosure")
    ]
    highlights = _build_highlights(sections)
    markdown = _render_markdown(
        horizon=norm_horizon,
        as_of_iso=ref_date.isoformat(),
        highlights=highlights,
        disclosures=disclosures,
    )

    return {
        "ok": True,
        "horizon": norm_horizon,
        "days": days,
        "as_of": ref_date.isoformat(),
        "generated_at": datetime.now(UTC).isoformat(),
        "sources_available": sources_available,
        "sources_unavailable": sources_unavailable,
        "disclosures": disclosures,
        "sections": sections,
        "highlights": highlights,
        "markdown": markdown,
    }


__all__ = ["build_life_briefing"]
