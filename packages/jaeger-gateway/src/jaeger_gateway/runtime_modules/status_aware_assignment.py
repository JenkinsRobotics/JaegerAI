"""Status-aware assignment helpers using ModuleStatusPort when available."""

from __future__ import annotations

import logging
import re
from typing import Any

from jaeger_contracts.status import HealthState, ModuleStatusPort

from ..agent_registry import resolve_role_or_agent_id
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
# Canonical repair specialists, in preference order. Legacy ids (coder/ops) and
# callsigns (rivet/vale) resolve onto these through resolve_role_or_agent_id.
_REPAIR_CANONICAL_ROLES = ("systems_principal", "reliability_auditor")
_REPAIR_INTENT_RE = re.compile(
    r"\b(?:fix|repair|debug|patch|restore|resolve|broken|failing|fails|failure|crash(?:es|ing)?|"
    r"regression|hotfix|remediat\w*)\b",
    re.IGNORECASE,
)


def canonical_role(bot_or_role: Any) -> str:
    raw = bot_or_role if isinstance(bot_or_role, str) else getattr(bot_or_role, "bot_id", "")
    return resolve_role_or_agent_id(str(raw or "").strip().lower().lstrip("@"))


def is_repair_specialist(bot_or_role: Any) -> bool:
    return canonical_role(bot_or_role) in _REPAIR_CANONICAL_ROLES


def has_repair_intent(text: str) -> bool:
    return bool(_REPAIR_INTENT_RE.search(str(text or "")))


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


def _append_unique(items: list[str], values: Any) -> None:
    for value in values or ():
        if value and str(value) not in items:
            items.append(str(value))


def _collect_plan_impact(
    impact: Any,
    *,
    affected_names: list[str],
    statuses_by_mod: dict[str, Any],
    evidence_ids: list[str],
    approval_reasons: list[str],
    requires_owner_approval: bool,
) -> bool:
    """Fold a plan_impact result into the accumulators; returns the owner-approval flag."""
    for mod in getattr(impact, "affected_modules", ()) or ():
        if mod not in affected_names:
            affected_names.append(str(mod))
    for st in getattr(impact, "module_statuses", ()) or ():
        statuses_by_mod[str(st.module)] = st
    _append_unique(evidence_ids, getattr(impact, "evidence_ids", ()))
    if getattr(impact, "requires_owner_approval", False):
        requires_owner_approval = True
    _append_unique(approval_reasons, getattr(impact, "approval_reasons", ()))
    return requires_owner_approval


def _collect_mentioned_nodes(
    port: Any,
    lower_text: str,
    *,
    affected_names: list[str],
    statuses_by_mod: dict[str, Any],
    evidence_ids: list[str],
) -> None:
    """Add modules whose names are mentioned in the task text, with their statuses."""
    if not callable(getattr(port, "list_nodes", None)):
        return
    for node in port.list_nodes():
        name = str(getattr(node, "name", "") or "")
        if not (name and name.lower() in lower_text and name not in statuses_by_mod):
            continue
        if name not in affected_names:
            affected_names.append(name)
        for st in port.status_answer(name):
            statuses_by_mod[str(st.module)] = st
            _append_unique(evidence_ids, getattr(st, "evidence_ids", ()))


def evaluate_assignment_status(
    rt: Any,
    *,
    title: str = "",
    brief: str = "",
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
            requires_owner_approval = _collect_plan_impact(
                port.plan_impact(paths),
                affected_names=affected_names,
                statuses_by_mod=statuses_by_mod,
                evidence_ids=evidence_ids,
                approval_reasons=approval_reasons,
                requires_owner_approval=requires_owner_approval,
            )

        _collect_mentioned_nodes(
            port,
            combined.lower(),
            affected_names=affected_names,
            statuses_by_mod=statuses_by_mod,
            evidence_ids=evidence_ids,
        )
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
    """Conservatively refine an auto-selected specialist using ModuleStatusPort.

    No-op when the status flag is off or the port is absent. Even when enabled, the
    auto-selected specialist is only replaced when ALL of these hold:
    - an impacted/mentioned module is failing or degraded,
    - the task itself asks for repair work (fix/repair/debug/...), so a research or
      creative task that merely mentions a degraded module keeps its specialist,
    - the auto-selected specialist is not already a repair specialist
      (systems_principal / reliability_auditor, including legacy ids and callsigns).
    The status advisory is still returned for prompt context in every enabled case.
    """
    advisory = evaluate_assignment_status(rt, brief=message)
    if advisory is None:
        return default_bot, None

    has_failing_or_degraded = any(
        item.get("health") in (HealthState.FAILING.value, HealthState.DEGRADED.value)
        for item in advisory.get("unhealthy_modules") or ()
    )
    if not has_failing_or_degraded or not has_repair_intent(message):
        return default_bot, advisory

    if default_bot is not None and is_repair_specialist(default_bot):
        return default_bot, advisory

    roster = getattr(rt, "bot_roster", None)
    if roster is not None and callable(getattr(roster, "list_bots", None)):
        enabled = [b for b in roster.list_bots(enabled_only=True) if getattr(b, "enabled", True)]
        for preferred in _REPAIR_CANONICAL_ROLES:
            match = next((b for b in enabled if canonical_role(b) == preferred), None)
            if match is not None:
                return match, advisory
    return default_bot, advisory
