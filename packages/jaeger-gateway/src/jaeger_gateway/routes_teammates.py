"""Owner-scoped Teammate CRUD, permissions, and retirement routes.

Mounted from ``routes_agent_profiles.py`` over ``agent_registry.py`` and the existing
``BotRoster`` / ``GatewayStore`` storage — no parallel registry or table is created.
"""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path
from typing import Any, Mapping

from aiohttp import web

from jaeger_orchestration.roster import (
    BotRoster,
    VALID_APPROVAL_LEVELS,
    VALID_SEND_POLICIES,
)

from .agent_registry import (
    get_canonical_agent,
    list_canonical_agents,
    resolve_agent_id,
)
from .routes_helpers import SCOPES_KEY, emit_global, is_owner_actor, optional_json_body
from .store import GatewayStore

logger = logging.getLogger(__name__)

_SLUG_RE = re.compile(r"[^a-z0-9_-]+")


def _require_owner(request: web.Request) -> None:
    if not is_owner_actor(request) or "*" not in request.get(SCOPES_KEY, ()):
        raise web.HTTPForbidden(reason="Owner scope required")


def _resolve_runtime(app: web.Application) -> Any:
    for key in app:
        key_str = str(key)
        if "stability_runtime" in key_str or "phone_runtime" in key_str:
            rt = app.get(key)
            if rt is not None and hasattr(rt, "bot_roster"):
                return rt
    return None


def _resolve_roster(app: web.Application, store: GatewayStore) -> BotRoster:
    rt = _resolve_runtime(app)
    if rt is not None and getattr(rt, "bot_roster", None) is not None:
        return rt.bot_roster
    state_dir = store.db_path.parent if getattr(store, "db_path", None) is not None else Path.home() / ".jaeger"
    return BotRoster(state_dir)


def _resolve_global_bus(app: web.Application) -> Any:
    rt = _resolve_runtime(app)
    return getattr(rt, "global_bus", None) if rt is not None else None


def _normalize_teammate(entry: Mapping[str, Any], bot: Any | None = None) -> dict[str, Any]:
    agent_id = str(entry.get("agent_id") or entry.get("id") or "").strip()
    is_lead = agent_id in ("jaeger", "chief") or bool(getattr(bot, "is_chief", False))
    enabled = bool(entry.get("enabled", getattr(bot, "enabled", True)))
    approval_level = str(
        getattr(bot, "approval_level", None)
        or entry.get("approval_level")
        or "ask_on_write"
    ).strip()
    disabled_tools = list(getattr(bot, "disabled_tools", None) or entry.get("disabled_tools") or [])
    send_policy = str(getattr(bot, "send_policy", None) or entry.get("send_policy") or "ask").strip()
    spending_limit = getattr(bot, "spending_limit_usd", entry.get("spending_limit_usd"))
    return {
        "teammate_id": agent_id,
        "agent_id": agent_id,
        "id": agent_id,
        "name": str(entry.get("name") or getattr(bot, "name", "") or agent_id).strip(),
        "callsign": str(entry.get("callsign") or "").strip(),
        "role": str(getattr(bot, "specialty", "") or entry.get("specialty") or entry.get("role") or "").strip(),
        "specialty": str(entry.get("specialty") or getattr(bot, "specialty", "") or "").strip(),
        "description": str(entry.get("description") or "").strip(),
        "instructions": str(entry.get("instructions") or getattr(bot, "instructions", "") or "").strip(),
        "model_override": str(entry.get("model_override") or getattr(bot, "model_override", "") or "").strip(),
        "kind": str(entry.get("kind") or getattr(bot, "kind", "agent") or "agent").strip(),
        "level": "lead" if is_lead else "teammate",
        "enabled": enabled,
        "retired": not enabled,
        "builtin": bool(entry.get("builtin", getattr(bot, "builtin", False))),
        "aliases": list(entry.get("aliases") or getattr(bot, "aliases", ()) or ()),
        "approval_level": approval_level,
        "send_policy": send_policy,
        "spending_limit_usd": spending_limit,
        "disabled_tools": disabled_tools,
        "backend": str(getattr(bot, "backend", "jaeger_loop") or "jaeger_loop"),
        "acp_agent": str(getattr(bot, "acp_agent", "") or ""),
        "use_worktree": bool(getattr(bot, "use_worktree", True)),
    }


def _find_roster_bot(roster: BotRoster, raw_id: str) -> Any | None:
    canonical = resolve_agent_id(raw_id)
    bot = roster.get(canonical) or roster.get(raw_id)
    if bot is None:
        for item in roster.list_bots(enabled_only=False):
            if resolve_agent_id(item.bot_id) == canonical:
                return item
    return bot


def _slugify(name: str) -> str:
    slug = _SLUG_RE.sub("_", name.strip().lower()).strip("_-")
    return slug or "teammate"


def register_teammate_routes(
    app: web.Application,
    store: GatewayStore,
    *,
    roster: BotRoster | None = None,
    global_bus: Any = None,
) -> None:
    """Register /v1/teammates CRUD, permissions, and retirement routes."""

    def _get_roster() -> BotRoster:
        return roster if roster is not None else _resolve_roster(app, store)

    def _get_bus() -> Any:
        return global_bus if global_bus is not None else _resolve_global_bus(app)

    async def list_teammates(request: web.Request) -> web.Response:
        include_runners = str(request.query.get("include_runners") or "").lower() in ("1", "true", "yes")
        include_retired = str(request.query.get("include_retired") or "").lower() in ("1", "true", "yes")

        def _load() -> list[dict[str, Any]]:
            active_roster = _get_roster()
            canonical = list_canonical_agents(
                store=store,
                roster=active_roster,
                include_runners=include_runners,
                configured_only=not include_retired,
            )
            seen: set[str] = set()
            out: list[dict[str, Any]] = []
            for entry in canonical:
                cid = str(entry.get("agent_id") or "").strip()
                if not cid:
                    continue
                seen.add(cid)
                bot = _find_roster_bot(active_roster, cid)
                item = _normalize_teammate(entry, bot)
                if not include_retired and item["retired"]:
                    continue
                out.append(item)
            if include_retired:
                for bot in active_roster.list_bots(enabled_only=False):
                    cid = resolve_agent_id(bot.bot_id)
                    if not cid or cid == "chief" or cid in seen:
                        continue
                    if not include_runners and getattr(bot, "kind", "agent") == "runner":
                        continue
                    seen.add(cid)
                    out.append(
                        _normalize_teammate(
                            {
                                "agent_id": cid,
                                "name": bot.name,
                                "role": bot.specialty or bot.name,
                                "specialty": bot.specialty,
                                "instructions": bot.instructions,
                                "model_override": bot.model_override,
                                "kind": bot.kind,
                                "enabled": bot.enabled,
                                "builtin": bot.builtin,
                                "aliases": list(bot.aliases),
                            },
                            bot,
                        )
                    )
            return out

        teammates = await asyncio.to_thread(_load)
        return web.json_response(
            {"ok": True, "teammates": teammates, "count": len(teammates)},
            headers={"Cache-Control": "private, no-store"},
        )

    async def create_teammate(request: web.Request) -> web.Response:
        _require_owner(request)
        body = await optional_json_body(request)
        name = str(body.get("name") or "").strip()
        if not name or len(name) > 80 or not name.isprintable():
            return web.json_response({"ok": False, "error": "name is required (1-80 printable chars)"}, status=400)
        raw_id = str(body.get("teammate_id") or body.get("agent_id") or body.get("id") or "").strip().lower()
        teammate_id = resolve_agent_id(raw_id) if raw_id else _slugify(name)
        role = str(body.get("role") or body.get("specialty") or name).strip()
        instructions = str(body.get("instructions") or "").strip()
        model_override = str(body.get("model") or body.get("model_override") or "").strip()
        approval_level = body.get("approval_level")
        send_policy = body.get("send_policy")
        disabled_tools = body.get("disabled_tools")
        spending_limit = body.get("spending_limit_usd")
        backend = body.get("backend")
        acp_agent = body.get("acp_agent")

        def _create() -> dict[str, Any]:
            active_roster = _get_roster()
            bot = active_roster.upsert(
                bot_id=teammate_id,
                name=name,
                specialty=role or name,
                instructions=instructions,
                model_override=model_override,
                enabled=True,
                approval_level=approval_level,
                send_policy=send_policy,
                spending_limit_usd=spending_limit,
                disabled_tools=disabled_tools if isinstance(disabled_tools, list) else None,
                backend=backend,
                acp_agent=acp_agent,
            )
            entry = get_canonical_agent(bot.bot_id, store=store, roster=active_roster) or {
                "agent_id": bot.bot_id,
                "name": bot.name,
                "role": bot.specialty,
                "specialty": bot.specialty,
                "instructions": bot.instructions,
                "model_override": bot.model_override,
                "enabled": bot.enabled,
                "builtin": bot.builtin,
            }
            return _normalize_teammate(entry, bot)

        try:
            teammate = await asyncio.to_thread(_create)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        emit_global(_get_bus(), "teammate.created", {"teammate_id": teammate["teammate_id"], "name": teammate["name"]})
        return web.json_response(
            {"ok": True, "teammate": teammate},
            status=201,
            headers={"Cache-Control": "private, no-store"},
        )

    async def patch_teammate(request: web.Request) -> web.Response:
        _require_owner(request)
        raw_id = request.match_info["teammate_id"]
        body = await optional_json_body(request)

        def _patch() -> dict[str, Any] | None:
            active_roster = _get_roster()
            cid = resolve_agent_id(raw_id)
            existing_canonical = get_canonical_agent(cid, store=store, roster=active_roster)
            existing_bot = _find_roster_bot(active_roster, cid)
            if existing_canonical is None and existing_bot is None:
                return None

            base_name = str(
                (existing_bot.name if existing_bot else None)
                or (existing_canonical.get("name") if existing_canonical else None)
                or cid
            )
            base_role = str(
                (existing_bot.specialty if existing_bot else None)
                or (existing_canonical.get("specialty") if existing_canonical else None)
                or (existing_canonical.get("role") if existing_canonical else None)
                or base_name
            )
            base_instructions = str(
                (existing_bot.instructions if existing_bot else None)
                or (existing_canonical.get("instructions") if existing_canonical else "")
                or ""
            )
            name = str(body.get("name")).strip() if "name" in body and body.get("name") is not None else base_name
            if not name:
                raise ValueError("name cannot be empty")
            role_val = body.get("role") if "role" in body else body.get("specialty")
            role = str(role_val).strip() if role_val is not None else base_role
            instructions = str(body.get("instructions")).strip() if "instructions" in body and body.get("instructions") is not None else base_instructions
            model_key_present = "model" in body or "model_override" in body
            model_override = (
                str(body.get("model") if "model" in body else body.get("model_override") or "").strip()
                if model_key_present
                else None
            )
            enabled = bool(body["enabled"]) if "enabled" in body else (existing_bot.enabled if existing_bot else True)
            bot = active_roster.upsert(
                bot_id=existing_bot.bot_id if existing_bot else cid,
                name=name,
                specialty=role or name,
                instructions=instructions,
                model_override=model_override,
                enabled=enabled,
            )
            updated = get_canonical_agent(bot.bot_id, store=store, roster=active_roster) or {
                "agent_id": bot.bot_id,
                "name": bot.name,
                "role": bot.specialty,
                "specialty": bot.specialty,
                "instructions": bot.instructions,
                "model_override": bot.model_override,
                "enabled": bot.enabled,
            }
            return _normalize_teammate(updated, bot)

        try:
            teammate = await asyncio.to_thread(_patch)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        if teammate is None:
            return web.json_response({"ok": False, "error": f"Unknown teammate '{raw_id}'"}, status=404)
        emit_global(_get_bus(), "teammate.updated", {"teammate_id": teammate["teammate_id"]})
        return web.json_response({"ok": True, "teammate": teammate}, headers={"Cache-Control": "private, no-store"})

    app.router.add_get("/v1/teammates", list_teammates, allow_head=False)
    app.router.add_post("/v1/teammates", create_teammate)
    app.router.add_patch("/v1/teammates/{teammate_id}", patch_teammate)
    _register_teammate_policy_routes(app, store, get_roster=_get_roster, get_bus=_get_bus)


def _register_teammate_policy_routes(
    app: web.Application,
    store: GatewayStore,
    *,
    get_roster: Any,
    get_bus: Any,
) -> None:
    async def update_permissions(request: web.Request) -> web.Response:
        _require_owner(request)
        raw_id = request.match_info["teammate_id"]
        body = await optional_json_body(request)

        if "approval_level" in body and body["approval_level"] is not None:
            lvl = str(body["approval_level"]).strip().lower()
            if lvl not in VALID_APPROVAL_LEVELS:
                return web.json_response(
                    {"ok": False, "error": f"Invalid approval_level '{lvl}'"},
                    status=400,
                )
        if "send_policy" in body and body["send_policy"] is not None:
            sp = str(body["send_policy"]).strip().lower()
            if sp not in VALID_SEND_POLICIES:
                return web.json_response(
                    {"ok": False, "error": f"Invalid send_policy '{sp}'"},
                    status=400,
                )
        if "disabled_tools" in body and body["disabled_tools"] is not None and not isinstance(body["disabled_tools"], list):
            return web.json_response({"ok": False, "error": "disabled_tools must be a list"}, status=400)

        def _save_perms() -> dict[str, Any] | None:
            active_roster = get_roster()
            cid = resolve_agent_id(raw_id)
            existing_canonical = get_canonical_agent(cid, store=store, roster=active_roster)
            existing_bot = _find_roster_bot(active_roster, cid)
            if existing_canonical is None and existing_bot is None:
                return None

            base_name = str(
                (existing_bot.name if existing_bot else None)
                or (existing_canonical.get("name") if existing_canonical else None)
                or cid
            )
            base_role = str(
                (existing_bot.specialty if existing_bot else None)
                or (existing_canonical.get("specialty") if existing_canonical else None)
                or base_name
            )
            base_instructions = str(
                (existing_bot.instructions if existing_bot else None)
                or (existing_canonical.get("instructions") if existing_canonical else "")
                or ""
            )
            bot = active_roster.upsert(
                bot_id=existing_bot.bot_id if existing_bot else cid,
                name=base_name,
                specialty=base_role,
                instructions=base_instructions,
                enabled=existing_bot.enabled if existing_bot else True,
                approval_level=body.get("approval_level") if "approval_level" in body else None,
                send_policy=body.get("send_policy") if "send_policy" in body else None,
                spending_limit_usd=body.get("spending_limit_usd") if "spending_limit_usd" in body else None,
                disabled_tools=body.get("disabled_tools") if "disabled_tools" in body else None,
            )
            updated = get_canonical_agent(bot.bot_id, store=store, roster=active_roster) or {
                "agent_id": bot.bot_id,
                "name": bot.name,
                "role": bot.specialty,
                "specialty": bot.specialty,
                "instructions": bot.instructions,
                "model_override": bot.model_override,
                "enabled": bot.enabled,
            }
            return _normalize_teammate(updated, bot)

        teammate = await asyncio.to_thread(_save_perms)
        if teammate is None:
            return web.json_response({"ok": False, "error": f"Unknown teammate '{raw_id}'"}, status=404)
        emit_global(
            get_bus(),
            "teammate.permissions_updated",
            {"teammate_id": teammate["teammate_id"], "approval_level": teammate["approval_level"]},
        )
        return web.json_response(
            {
                "ok": True,
                "teammate": teammate,
                "permissions": {
                    "approval_level": teammate["approval_level"],
                    "send_policy": teammate["send_policy"],
                    "spending_limit_usd": teammate["spending_limit_usd"],
                    "disabled_tools": teammate["disabled_tools"],
                },
            },
            headers={"Cache-Control": "private, no-store"},
        )

    async def retire_teammate(request: web.Request) -> web.Response:
        _require_owner(request)
        raw_id = request.match_info["teammate_id"]
        cid = resolve_agent_id(raw_id)
        if cid in ("jaeger", "chief"):
            return web.json_response({"ok": False, "error": "Cannot retire the Lead agent"}, status=400)

        def _retire() -> dict[str, Any] | None:
            active_roster = get_roster()
            existing_canonical = get_canonical_agent(cid, store=store, roster=active_roster)
            existing_bot = _find_roster_bot(active_roster, cid)
            if existing_canonical is None and existing_bot is None:
                return None
            base_name = str(
                (existing_bot.name if existing_bot else None)
                or (existing_canonical.get("name") if existing_canonical else None)
                or cid
            )
            base_role = str(
                (existing_bot.specialty if existing_bot else None)
                or (existing_canonical.get("specialty") if existing_canonical else None)
                or base_name
            )
            base_instructions = str(
                (existing_bot.instructions if existing_bot else None)
                or (existing_canonical.get("instructions") if existing_canonical else "")
                or ""
            )
            # Soft-retire by disabling the canonical entry; preserves history, memory, and DMs.
            bot = active_roster.upsert(
                bot_id=cid,
                name=base_name,
                specialty=base_role,
                instructions=base_instructions,
                enabled=False,
            )
            return _normalize_teammate(
                {
                    "agent_id": cid,
                    "name": bot.name,
                    "role": bot.specialty,
                    "specialty": bot.specialty,
                    "instructions": bot.instructions,
                    "model_override": bot.model_override,
                    "enabled": False,
                    "builtin": bot.builtin,
                    "aliases": list(bot.aliases),
                },
                bot,
            )

        teammate = await asyncio.to_thread(_retire)
        if teammate is None:
            return web.json_response({"ok": False, "error": f"Unknown teammate '{raw_id}'"}, status=404)
        emit_global(get_bus(), "teammate.retired", {"teammate_id": teammate["teammate_id"]})
        return web.json_response(
            {"ok": True, "retired": True, "teammate": teammate},
            headers={"Cache-Control": "private, no-store"},
        )

    app.router.add_put("/v1/teammates/{teammate_id}/permissions", update_permissions)
    app.router.add_post("/v1/teammates/{teammate_id}/retire", retire_teammate)
