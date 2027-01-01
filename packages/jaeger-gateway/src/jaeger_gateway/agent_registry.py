"""Unified canonical Agent & Specialist registry.

Reconciles built-in specialist agents, owner-authored ``native_identity`` overrides,
persisted ``BotRoster`` entries (including legacy callsign aliases like ``rivet``),
and custom ``nexus_agent_profiles`` into a single deduplicated view.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from typing import Any

from jaeger_cognition import BUILTIN_SPECIALIST_AGENTS
from jaeger_orchestration.roster import (
    KNOWN_RUNNER_IDS,
    bot_priority_tier as worker_priority_tier,
    sort_bots_by_priority as sort_workers_by_priority,
)

from . import native_identity

logger = logging.getLogger(__name__)

__all__ = [
    "CANONICAL_CALLSIGN_ALIASES",
    "KNOWN_RUNNER_IDS",
    "LEGACY_ROLE_ALIASES",
    "get_canonical_agent",
    "list_canonical_agents",
    "resolve_agent_id",
    "resolve_role_or_agent_id",
    "sort_workers_by_priority",
    "worker_priority_tier",
]

CANONICAL_CALLSIGN_ALIASES: dict[str, str] = {
    "rivet": "systems_principal",
    "vale": "reliability_auditor",
    "folio": "research_strategist",
    "caliper": "robotics_architect",
    "lumen": "creative_producer",
}

LEGACY_ROLE_ALIASES: dict[str, str] = {
    "coder": "systems_principal",
    "ops": "reliability_auditor",
    "researcher": "research_strategist",
    "creator": "creative_producer",
}

_SECRET_RE = re.compile(
    r"(?i)"
    r"(?:sk-[A-Za-z0-9_-]{12,}"
    r"|gh[pousr]_[A-Za-z0-9]{12,}"
    r"|Bearer\s+[A-Za-z0-9._-]{12,}"
    r"|(?:api[_-]?key|access[_-]?token|auth[_-]?token|secret|password)\s*[:=]\s*\S+)"
)


def resolve_agent_id(raw_id: str) -> str:
    """Resolve callsign aliases (case-insensitively) to canonical specialist IDs."""
    norm = str(raw_id or "").strip().lower()
    if not norm:
        return ""
    return CANONICAL_CALLSIGN_ALIASES.get(norm, norm)


def resolve_role_or_agent_id(raw_id: str) -> str:
    """Resolve callsigns AND legacy starter role slugs (coder/ops/researcher/creator) to canonical IDs."""
    norm = resolve_agent_id(raw_id)
    return LEGACY_ROLE_ALIASES.get(norm, norm)


def _aliases_for(canonical_id: str) -> list[str]:
    return [alias for alias, target in CANONICAL_CALLSIGN_ALIASES.items() if target == canonical_id]


def _is_generic_instructions(text: str) -> bool:
    clean = " ".join(str(text or "").split()).strip()
    if not clean:
        return True
    return clean.startswith("You are Jaeger's ") and clean.endswith(
        "Execute assigned tasks cleanly and report verified results."
    )


def _sanitize_instructions(text: str, *, max_len: int = 500) -> str:
    clean = " ".join(str(text or "").split()).strip()
    if not clean:
        return ""
    redacted = _SECRET_RE.sub("[REDACTED]", clean)
    if len(redacted) > max_len:
        return redacted[: max_len - 1].rstrip() + "…"
    return redacted


def _merge_aliases(existing: list[str], extra: list[str], *, canonical_id: str) -> list[str]:
    out = list(existing)
    for item in extra:
        norm = str(item or "").strip().lower()
        if norm and norm != canonical_id and norm not in out:
            out.append(norm)
    return out


def _load_owner_profiles(store: Any) -> list[tuple[str, str]]:
    if store is None or not hasattr(store, "_connect"):
        return []
    try:
        with store._connect() as db:
            exists = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='nexus_agent_profiles'"
            ).fetchone()
            if not exists:
                return []
            rows = db.execute(
                "SELECT agent_id, name FROM nexus_agent_profiles ORDER BY rowid"
            ).fetchall()
            return [(str(r[0]), str(r[1])) for r in rows if r and r[0]]
    except sqlite3.Error:
        logger.debug("Could not read nexus_agent_profiles from store", exc_info=True)
        return []


def _load_identity_data(store: Any, agent_id: str) -> dict[str, str]:
    try:
        loaded = native_identity.load(store, agent_id)
        if loaded:
            return dict(loaded[1])
    except (sqlite3.Error, ValueError, TypeError):
        logger.debug("Could not load native identity for %s", agent_id, exc_info=True)
    return {}


def _merge_roster_bot(entry: dict[str, Any], bot: Any, *, canonical_id: str, is_exact_canonical: bool) -> None:
    bot_id_low = str(getattr(bot, "bot_id", "") or "").strip().lower()
    raw_kind = str(getattr(bot, "kind", "agent") or "agent").strip().lower()
    if raw_kind == "runner" or canonical_id in KNOWN_RUNNER_IDS:
        entry["kind"] = "runner"

    extra_aliases = list(getattr(bot, "aliases", ()) or ())
    if bot_id_low and bot_id_low != canonical_id:
        extra_aliases.append(bot_id_low)
    entry["aliases"] = _merge_aliases(entry["aliases"], extra_aliases, canonical_id=canonical_id)

    bot_instr = _sanitize_instructions(str(getattr(bot, "instructions", "") or ""))
    existing_instr = str(entry.get("instructions") or "")
    if bot_instr:
        existing_generic = _is_generic_instructions(existing_instr)
        bot_generic = _is_generic_instructions(bot_instr)
        if not existing_instr or (existing_generic and not bot_generic) or (is_exact_canonical and not bot_generic):
            entry["instructions"] = bot_instr
            entry["has_instructions"] = True

    model_override = str(getattr(bot, "model_override", "") or "").strip()
    if model_override and (is_exact_canonical or not entry.get("model_override")):
        entry["model_override"] = model_override

    approval_level = str(getattr(bot, "approval_level", "") or "").strip()
    if approval_level and (is_exact_canonical or not entry.get("_roster_merged")):
        entry["approval_level"] = approval_level

    if is_exact_canonical or not entry.get("_roster_merged"):
        entry["enabled"] = bool(getattr(bot, "enabled", True))

    specialty = str(getattr(bot, "specialty", "") or "").strip()
    if specialty and not entry.get("specialty"):
        entry["specialty"] = specialty
    if specialty and not entry.get("description"):
        entry["description"] = specialty

    entry["_roster_merged"] = True


def list_canonical_agents(
    store: Any = None,
    roster: Any = None,
    *,
    include_runners: bool = False,
    configured_only: bool = False,
) -> list[dict[str, Any]]:
    """Return deduplicated canonical agents across builtin specialists, store profiles, and BotRoster."""
    by_id: dict[str, dict[str, Any]] = {}
    order: list[str] = []

    def _register(entry: dict[str, Any]) -> None:
        cid = entry["agent_id"]
        if cid not in by_id:
            order.append(cid)
        by_id[cid] = entry

    # 1. Built-in specialist agents + native_identity overrides
    for spec in BUILTIN_SPECIALIST_AGENTS:
        cid = spec.agent_id
        ident = _load_identity_data(store, cid)
        callsign = str(ident.get("callsign") or "").strip()
        role_name = spec.name
        _register(
            {
                "agent_id": cid,
                "id": cid,
                "name": callsign or role_name,
                "callsign": callsign,
                "role": role_name,
                "description": spec.description,
                "specialty": spec.role or spec.description,
                "kind": "agent",
                "enabled": True,
                "model_override": "",
                "approval_level": "full_access",
                "instructions": "",
                "has_instructions": False,
                "aliases": _aliases_for(cid),
                "builtin": True,
                "discipline": spec.discipline,
                "tool_scope": list(spec.tool_scope),
                "read_only": spec.read_only,
                "icon": spec.icon,
                "recommended_tier": spec.recommended_tier,
            }
        )

    # 2. Owner-created custom profiles from nexus_agent_profiles
    for prof_id, prof_name in _load_owner_profiles(store):
        cid = resolve_agent_id(prof_id)
        if not cid or cid in by_id:
            continue
        ident = _load_identity_data(store, prof_id)
        callsign = str(ident.get("callsign") or prof_name).strip()
        expertise = str(ident.get("expertise") or "Team specialist").strip()
        _register(
            {
                "agent_id": cid,
                "id": cid,
                "name": callsign or prof_name,
                "callsign": callsign,
                "role": prof_name,
                "description": expertise,
                "specialty": expertise,
                "kind": "agent",
                "enabled": True,
                "model_override": "",
                "approval_level": "full_access",
                "instructions": "",
                "has_instructions": False,
                "aliases": [],
                "builtin": False,
            }
        )

    # 3. Persisted BotRoster entries (merge aliases into canonical IDs)
    retired_ids: set[str] = set()
    if roster is not None and hasattr(roster, "list_bots"):
        bots = list(roster.list_bots())
        # An explicit canonical disable is authoritative over active legacy aliases.
        # Keep the alias records intact on disk, but never revive a retired agent.
        retired_ids = {
            resolve_agent_id(str(getattr(bot, "bot_id", "") or ""))
            for bot in bots
            if (not bool(getattr(bot, "enabled", True)) or getattr(bot, "retired", False))
            and str(getattr(bot, "bot_id", "") or "").strip().lower()
            == resolve_agent_id(str(getattr(bot, "bot_id", "") or ""))
        }
        # Process alias entries first so exact canonical entries take precedence on conflicts,
        # while custom instructions from legacy aliases are preserved over generic defaults.
        bots.sort(key=lambda b: str(getattr(b, "bot_id", "") or "").strip().lower() == resolve_agent_id(str(getattr(b, "bot_id", "") or "")))
        for bot in bots:
            raw_id = str(getattr(bot, "bot_id", "") or "").strip().lower()
            cid = resolve_agent_id(raw_id)
            if getattr(bot, "retired", False) or (configured_only and (
                getattr(bot, "temporary", False) or getattr(bot, "kind", "agent") not in ("agent", "runner")
            )):
                continue
            if not cid or cid == "chief" or cid in retired_ids:
                continue
            is_exact = raw_id == cid
            existing = by_id.get(cid)
            if existing is not None:
                # Preserve a configured roster name when the identity is still just the role title.
                saved_name = str(getattr(bot, 'name', '') or '').strip()
                if saved_name and existing.get('builtin') and existing.get('callsign') in ('', existing.get('role')):
                    existing['name'] = existing['callsign'] = saved_name
                _merge_roster_bot(existing, bot, canonical_id=cid, is_exact_canonical=is_exact)
            else:
                kind = "runner" if (str(getattr(bot, "kind", "agent") or "agent").strip().lower() == "runner" or cid in KNOWN_RUNNER_IDS) else "agent"
                instr = _sanitize_instructions(str(getattr(bot, "instructions", "") or ""))
                aliases = _merge_aliases([], list(getattr(bot, "aliases", ()) or ()), canonical_id=cid)
                bot_name = str(getattr(bot, "name", "") or cid).strip()
                bot_spec = str(getattr(bot, "specialty", "") or "").strip()
                _register(
                    {
                        "agent_id": cid,
                        "id": cid,
                        "name": bot_name,
                        "callsign": "",
                        "role": bot_name,
                        "description": bot_spec,
                        "specialty": bot_spec,
                        "kind": kind,
                        "enabled": bool(getattr(bot, "enabled", True)),
                        "model_override": str(getattr(bot, "model_override", "") or "").strip(),
                        "approval_level": str(getattr(bot, "approval_level", "full_access") or "full_access").strip(),
                        "instructions": instr,
                        "has_instructions": bool(instr),
                        "aliases": aliases,
                        "builtin": bool(getattr(bot, "builtin", False)),
                    }
                )

    results: list[dict[str, Any]] = []
    for cid in order:
        if cid in retired_ids:
            continue
        item = dict(by_id[cid])
        merged = item.pop("_roster_merged", False)
        if configured_only and (not item.get("enabled") or (
            not merged and any(spec.agent_id == cid for spec in BUILTIN_SPECIALIST_AGENTS)
        )):
            continue
        if not include_runners and item.get("kind") == "runner":
            continue
        results.append(item)
    return results


def get_canonical_agent(
    agent_id: str,
    store: Any = None,
    roster: Any = None,
    *,
    include_runners: bool = True,
) -> dict[str, Any] | None:
    """Look up a single canonical agent by canonical ID or callsign alias."""
    cid = resolve_agent_id(agent_id)
    if not cid:
        return None
    for entry in list_canonical_agents(store=store, roster=roster, include_runners=include_runners):
        if entry["agent_id"] == cid:
            return entry
    return None
