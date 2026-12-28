"""Status-aware assignment helpers using ModuleStatusPort when available."""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from typing import Any

from jaeger_contracts.status import HealthState, ModuleStatusPort

from .module_status_adapter import is_module_status_enabled

logger = logging.getLogger(__name__)

_PATH_RE = re.compile(r"(?:packages/[a-zA-Z0-9_./-]+|docs/[a-zA-Z0-9_./-]+|scripts/[a-zA-Z0-9_./-]+|dev/[a-zA-Z0-9_./-]+)")
_UNHEALTHY_STATES = frozenset({
    HealthState.FAILING,
    HealthState.DEGRADED,
    HealthState.DISABLED,
    HealthState.NOT_INSTALLED,
    HealthState.STALE,
})
_REPAIR_ROLES = ("coder", "ops", "swe", "engineer")


def resolve_module_status_port(rt: Any) -> ModuleStatusPort | None:
    """Return the active ModuleStatusPort only when the status flag is ON and a port is wired."""
    if not is_module_status_enabled():
        return None
    adapter = getattr(rt, "module_status", None)
    if adapter is None:
        return None
    service = getattr(adapter, "service", None)
    if service is not None and callable(getattr(service, "status_answer", None)):
        return service
    if callable(getattr(adapter, "status_answer", None)):
        return adapter
    return None


def extract_paths_from_text(text: str) -> list[str]:
    """Extract unique repo-relative paths referenced in a task brief or title."""
    seen: list[str] = []
    for match in _PATH_RE.findall(str(text or "")):
        cleaned = match.rstrip(".,;:)]}'\"")
        if cleaned and cleaned not in seen:
            seen.append(cleaned)
    return seen[:20]


def evaluate_assignment_status(
    rt: Any,
    *,
    title: str = "",
    brief: str = "",
    role: str = "",
) -> dict[str, Any] | None:
    """Query ModuleStatusPort for affected/mentioned modules; returns None when disabled or absent."""
    port = resolve_module_status_port(rt)
    if port is None:
        return None

    combined = f"{title}\n{brief}".strip()
    paths = extract_paths_from_text(combined)
    affected_names: list[str] = []
    statuses_by_mod: dict[str, Any] = {}
    evidence_ids: list[str] = []
    requires_owner_approval = False
    approval_reasons: list[str] = []

    try:
        if paths and callable(getattr(port, "plan_impact", None)):
            impact = port.plan_impact(paths)
            for mod in getattr(impact, "affected_modules", ()) or ():
                if mod not in affected_names:
                    affected_names.append(str(mod))
            for st in getattr(impact, "module_statuses", ()) or ():
                statuses_by_mod[str(st.module)] = st
            for eid in getattr(impact, "evidence_ids", ()) or ():
                if eid and eid not in evidence_ids:
                    evidence_ids.append(str(eid))
            if getattr(impact, "requires_owner_approval", False):
                requires_owner_approval = True
            for r in getattr(impact, "approval_reasons", ()) or ():
                if r and r not in approval_reasons:
                    approval_reasons.append(str(r))

        lower_text = combined.lower()
        if callable(getattr(port, "list_nodes", None)):
            for node in port.list_nodes():
                name = str(getattr(node, "name", "") or "")
                if name and name.lower() in lower_text and name not in statuses_by_mod:
                    if name not in affected_names:
                        affected_names.append(name)
                    for st in port.status_answer(name):
                        statuses_by_mod[str(st.module)] = st
                        for eid in getattr(st, "evidence_ids", ()) or ():
                            if eid and eid not in evidence_ids:
                                evidence_ids.append(str(eid))
    except Exception:  # noqa: BLE001
        logger.debug("Status-aware assignment lookup failed; continuing without advisory", exc_info=True)
        return None

    unhealthy: list[dict[str, Any]] = []
    for mod_name, st in statuses_by_mod.items():
        health = getattr(st, "health", HealthState.UNKNOWN)
        if health in _UNHEALTHY_STATES:
            st_eids = [str(e) for e in (getattr(st, "evidence_ids", ()) or ()) if e]
            for eid in st_eids:
                if eid not in evidence_ids:
                    evidence_ids.append(eid)
            unhealthy.append({
                "module": mod_name,
                "health": health.value if isinstance(health, HealthState) else str(health),
                "maturity": st.maturity.value if hasattr(st.maturity, "value") else str(st.maturity),
                "reasons": list(getattr(st, "reasons", ()) or ())[:3],
                "degraded_by": list(getattr(st, "degraded_by", ()) or ())[:5],
                "evidence_ids": st_eids[:6],
            })

    lines: list[str] = []
    if unhealthy or requires_owner_approval:
        lines.append("[Module Status Advisory (evidence-backed)]")
        for item in unhealthy[:8]:
            detail = f"- {item['module']}: health={item['health']} maturity={item['maturity']}"
            if item["degraded_by"]:
                detail += f" degraded_by={','.join(item['degraded_by'])}"
            if item["reasons"]:
                detail += f" ({'; '.join(item['reasons'][:2])})"
            if item["evidence_ids"]:
                detail += f" [evidence: {', '.join(item['evidence_ids'][:3])}]"
            lines.append(detail)
        if requires_owner_approval:
            reason_str = "; ".join(approval_reasons[:3]) or "impacted module requires owner approval"
            lines.append(f"- OWNER APPROVAL REQUIRED before mutating protected/sensitive modules: {reason_str}")

    return {
        "affected_modules": affected_names,
        "unhealthy_modules": unhealthy,
        "requires_owner_approval": requires_owner_approval,
        "approval_reasons": approval_reasons,
        "evidence_ids": evidence_ids[:16],
        "prompt_block": "\n".join(lines)[:1800],
    }


def pick_status_aware_specialist(
    rt: Any,
    message: str,
    *,
    default_bot: Any = None,
) -> tuple[Any, dict[str, Any] | None]:
    """Optionally refine auto-selected specialist using ModuleStatusPort; noop when disabled/absent."""
    advisory = evaluate_assignment_status(rt, brief=message)
    if advisory is None:
        return default_bot, None

    has_failing_or_degraded = any(
        item.get("health") in (HealthState.FAILING.value, HealthState.DEGRADED.value)
        for item in advisory.get("unhealthy_modules") or ()
    )
    if not has_failing_or_degraded:
        return default_bot, advisory

    if default_bot is not None:
        bid = str(getattr(default_bot, "bot_id", "") or "").strip().lower()
        if bid in _REPAIR_ROLES:
            return default_bot, advisory

    roster = getattr(rt, "bot_roster", None)
    if roster is not None and callable(getattr(roster, "list_bots", None)):
        enabled = [b for b in roster.list_bots(enabled_only=True) if getattr(b, "enabled", True)]
        for preferred in _REPAIR_ROLES:
            match = next((b for b in enabled if str(getattr(b, "bot_id", "")).lower() == preferred), None)
            if match is not None:
                return match, advisory
    return default_bot, advisory
