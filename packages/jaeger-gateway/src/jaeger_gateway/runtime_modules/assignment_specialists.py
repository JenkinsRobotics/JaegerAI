"""Dispatchable specialist listing (extracted from assignment_coordinator)."""

from __future__ import annotations

from typing import Any

from jaeger_cognition import BUILTIN_SPECIALIST_AGENTS
from jaeger_orchestration import SpecialistBot

from ..agent_registry import (
    list_canonical_agents,
    resolve_role_or_agent_id,
    sort_workers_by_priority,
)


def _builtin_specialist_bot(agent_id: str) -> SpecialistBot | None:
    for spec in BUILTIN_SPECIALIST_AGENTS:
        if spec.agent_id == agent_id:
            instr = (
                str(getattr(spec, "instructions", "") or getattr(spec, "system_prompt", "")).strip()
                or f"You are Jaeger's {spec.name} ({spec.role}). {spec.description}"
            )
            return SpecialistBot(
                bot_id=spec.agent_id,
                name=spec.name,
                specialty=spec.role or spec.description,
                instructions="\n\n".join(dict.fromkeys(filter(None, (instr, spec.discipline.strip())))),
                enabled=True,
                builtin=True,
            )
    return None


def list_dispatchable_specialists(rt: Any) -> list[SpecialistBot]:
    """Return enabled specialists across BotRoster, BUILTIN_SPECIALIST_AGENTS, and custom profiles (Tier 1 first)."""
    roster = getattr(rt, "bot_roster", None)
    has_list = roster is not None and hasattr(roster, "list_bots")
    all_roster = list(roster.list_bots()) if has_list else []
    # Respect an intentionally empty desktop-first BotRoster (no phantom specialists).
    allow_builtin_fallback = (not has_list) or bool(all_roster)
    disabled_canonical = {
        resolve_role_or_agent_id(b.bot_id)
        for b in all_roster
        if not b.enabled
    } | {b.bot_id.lower() for b in all_roster if not b.enabled}
    out: list[SpecialistBot] = [b for b in all_roster if b.enabled]
    seen_canonical = {resolve_role_or_agent_id(b.bot_id) for b in out} | {b.bot_id.lower() for b in out}
    if allow_builtin_fallback:
        for spec in BUILTIN_SPECIALIST_AGENTS:
            if spec.agent_id in seen_canonical or spec.agent_id in disabled_canonical:
                continue
            synth = _builtin_specialist_bot(spec.agent_id)
            if synth is not None:
                out.append(synth)
                seen_canonical.add(spec.agent_id)
    store = getattr(rt, "store", None)
    if store is not None and allow_builtin_fallback:
        for entry in list_canonical_agents(store=store, roster=roster, include_runners=False):
            cid = str(entry.get("agent_id") or "").strip().lower()
            if not cid or cid in seen_canonical or cid in disabled_canonical or not entry.get("enabled", True):
                continue
            out.append(
                SpecialistBot(
                    bot_id=cid,
                    name=str(entry.get("name") or cid),
                    specialty=str(entry.get("specialty") or entry.get("description") or "Specialist"),
                    instructions=str(entry.get("instructions") or f"You are Jaeger's {entry.get('name') or cid} specialist."),
                    model_override=str(entry.get("model_override") or ""),
                    enabled=True,
                    builtin=bool(entry.get("builtin", False)),
                )
            )
            seen_canonical.add(cid)
    return sort_workers_by_priority(out)
