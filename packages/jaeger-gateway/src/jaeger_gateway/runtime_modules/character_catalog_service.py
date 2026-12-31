"""Character cards, specialist agents, office presets, and VRM/portrait attachments."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any, Mapping

from jaeger_cognition import (
    AVATAR_EMOTIONS,
    AVATAR_GESTURES,
    AVATAR_MOVES,
    BUILTIN_SPECIALIST_AGENTS,
    CharacterCard,
    SpecialistAgent,
    export_character_card_v3,
    parse_character_card_json,
    parse_character_card_png,
    slugify_character_id,
)

from ..agent_registry import list_canonical_agents, resolve_agent_id
from ..coordinator import ACTIVE_RUN_CONTEXT
from ..extensions import ExtensionUnavailable
from ..office_presets import inspect_office_asset, parse_preset
from ..office_state import build_office_state
import logging

logger = logging.getLogger(__name__)


class CharacterUnavailable(LookupError):
    """A selected character is missing. None is reserved for the base identity."""


def resolve_run_character_and_agent(
    rt: Any,
    *,
    character_id: str | None,
    agent_id: str | None,
) -> tuple[CharacterCard | None, SpecialistAgent | None]:
    ident = rt.identity.get()
    cid: str | None
    if character_id is not None:
        cleaned = str(character_id).strip()
        cid = None if cleaned.lower() in ("", "jaeger", "default", "none") else cleaned
    else:
        cid = ident.active_character_id

    char_card: CharacterCard | None = None
    if cid:
        char_card = rt.characters.get(cid)
        if char_card is None and cid in ident.characters:
            legacy = ident.characters[cid]
            char_card = CharacterCard.from_dict({
                "character_id": cid,
                "name": legacy.get("name") or cid,
                "mode": "companion",
                "style": legacy.get("style") or "",
                "voice_id": legacy.get("voice_id") or ident.voice_id,
            })

        if char_card is None:
            raise CharacterUnavailable

    spec_agent: SpecialistAgent | None = None
    if agent_id:
        clean_aid = resolve_agent_id(str(agent_id))
        from ..native_identity import for_turn
        spec_agent = for_turn(getattr(rt, 'store', None), clean_aid)
    return char_card, spec_agent


def list_characters_info(rt: Any) -> dict[str, Any]:
    ident = rt.identity.get()
    cards = [c.to_dict() for c in rt.characters.list_cards()]
    business = rt.business
    return {
        "ok": True,
        "active_character_id": ident.active_character_id,
        "identity": {
            "ai_name": ident.ai_name,
            "owner_name": ident.owner_name,
            "voice_id": ident.voice_id,
            "personality": ident.personality,
            "mission": ident.mission,
        },
        "characters": cards,
        "specialist_agents": [a.to_dict() for a in BUILTIN_SPECIALIST_AGENTS],
        "office_team": business.list_team(include_disabled=True) if business is not None else [],
        "moves": list(AVATAR_MOVES),
        "gestures": list(AVATAR_GESTURES),
        "emotions": list(AVATAR_EMOTIONS),
    }


def upsert_character_card(rt: Any, payload: Mapping[str, Any]) -> dict[str, Any]:
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValueError("name is required")
    existing_id = str(payload.get("character_id") or "").strip()
    existing = rt.characters.get(existing_id) if existing_id else None
    merged = {**(existing.to_dict() if existing else {}), **dict(payload)}
    if not merged.get("character_id"):
        merged["character_id"] = slugify_character_id(name)
    card = CharacterCard.from_dict(merged)
    saved = rt.characters.upsert(card)
    if bool(payload.get("activate")):
        rt.identity.set_active_character(saved.character_id, allow_external=True)
    return {"ok": True, "character": saved.to_dict(), "active_character_id": rt.identity.get().active_character_id}


def delete_character_card(rt: Any, character_id: str) -> dict[str, Any]:
    cid = slugify_character_id(character_id)
    deleted = rt.characters.delete(cid)
    ident = rt.identity.get()
    if ident.active_character_id == cid:
        rt.identity.set_active_character(None, allow_external=True)
    return {"ok": True, "deleted": deleted, "character_id": cid}


def import_character_card(rt: Any, payload: Mapping[str, Any]) -> dict[str, Any]:
    if payload.get("png_base64"):
        raw_b64 = str(payload["png_base64"]).strip()
        if "," in raw_b64 and raw_b64.startswith("data:"):
            raw_b64 = raw_b64.split(",", 1)[1]
        png_bytes = base64.b64decode(raw_b64)
        card = parse_character_card_png(png_bytes)
    elif payload.get("card_json") is not None:
        card = parse_character_card_json(payload["card_json"])
    elif payload.get("card") is not None:
        card = parse_character_card_json(payload["card"])
    else:
        raise ValueError("Provide either 'card_json' (V2/V3 JSON) or 'png_base64' (Character Card PNG).")
    if payload.get("mode") in ("companion", "roleplay"):
        card.mode = str(payload["mode"])
    if "share_owner_memory" in payload:
        card.share_owner_memory = bool(payload["share_owner_memory"])
    saved = rt.characters.upsert(card)
    if bool(payload.get("activate")):
        rt.identity.set_active_character(saved.character_id, allow_external=True)
    return {"ok": True, "character": saved.to_dict(), "active_character_id": rt.identity.get().active_character_id}


def export_character_card(rt: Any, character_id: str) -> dict[str, Any]:
    card = rt.characters.get(character_id)
    if card is None:
        raise KeyError(f"Unknown character: {character_id}")
    return {"ok": True, "card": export_character_card_v3(card)}


def activate_character_card(rt: Any, character_id: str | None) -> dict[str, Any]:
    clean = (character_id or "").strip()
    if not clean or clean.lower() in ("default", "jaeger", "none"):
        prof = rt.identity.set_active_character(None, allow_external=True)
        return {"ok": True, "active_character_id": prof.active_character_id}
    card = rt.characters.get(clean)
    if card is None and clean not in rt.identity.get().characters:
        raise KeyError(f"Unknown character: {clean}")
    prof = rt.identity.set_active_character(card.character_id if card else clean, allow_external=True)
    return {
        "ok": True,
        "active_character_id": prof.active_character_id,
        "character": card.to_dict() if card else None,
    }


def resolve_turn_agent_id(
    sid: str,
    metadata: Mapping[str, Any],
    run_ctx: Mapping[str, Any],
) -> tuple[str | None, bool]:
    """Resolve canonical agent_id for a session turn; returns (agent_id, ok)."""
    from ..agent_registry import resolve_agent_id

    saved_agent = str(metadata.get("agent_id") or "").strip().lower()
    if (
        saved_agent in ("jaeger", "default")
        and not metadata.get("bot_id")
        and metadata.get("kind") not in ("agent_chat", "bot_dm")
    ):
        saved_agent = ""
    saved_agents = {
        resolve_agent_id(str(v).strip().lower())
        for v in (metadata.get("bot_id"), saved_agent)
        if v and str(v).strip().lower() != "default"
    }
    if sid.startswith("sess_bot_"):
        saved_agents.add(resolve_agent_id(sid.removeprefix("sess_bot_")))
    if metadata.get("kind") in ("agent_chat", "bot_dm") and not saved_agents:
        return None, False
    raw_req = str(run_ctx.get("agent_id") or "").strip().lower()
    if raw_req in ("jaeger", "default") and not saved_agents:
        raw_req = ""
    if raw_req:
        saved_agents.add(resolve_agent_id(raw_req))
    if len(saved_agents) > 1 or "" in saved_agents:
        return None, False
    return next(iter(saved_agents), ""), True


def resolve_direct_roster_bot(rt: Any, agent_id: str) -> Any | None:
    if not agent_id or getattr(rt, "bot_roster", None) is None:
        return None
    bot = rt.bot_roster.get(agent_id)
    if bot is None and hasattr(rt.bot_roster, "list_bots"):
        from ..agent_registry import resolve_agent_id

        bot = next((b for b in rt.bot_roster.list_bots() if resolve_agent_id(b.bot_id) == agent_id), None)
    return bot


def list_specialist_agents(rt: Any) -> dict[str, Any]:
    business = rt.business
    canonical_by_id = {
        entry["agent_id"]: entry
        for entry in list_canonical_agents(
            store=getattr(rt, "store", None),
            roster=getattr(rt, "bot_roster", None),
            configured_only=getattr(rt, "bot_roster", None) is not None,
        )
    }
    agents: list[dict[str, Any]] = []
    builtin_ids = {a.agent_id for a in BUILTIN_SPECIALIST_AGENTS}
    for a in BUILTIN_SPECIALIST_AGENTS:
        item = a.to_dict()
        canon = canonical_by_id.get(a.agent_id)
        if not canon:
            continue
        item["callsign"] = canon.get("callsign") or ""
        item["role"] = canon.get("role") or item.get("role") or a.name
        agents.append(item)
    for cid, canon in canonical_by_id.items():
        if cid not in builtin_ids and canon.get("kind") != "runner":
            agents.append(dict(canon))
    return {
        "ok": True,
        "agents": agents,
        "templates": [a.to_dict() for a in BUILTIN_SPECIALIST_AGENTS],
        "office_team": business.list_team(include_disabled=True) if business is not None else [],
    }


def resolve_office_asset(rt: Any, filename: str) -> Path:
    return inspect_office_asset(rt.workspace, filename)


def draft_office_preset(rt: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    preset = parse_preset(args["preset"])
    for filename in set(preset["assets"].values()):
        resolve_office_asset(rt, filename)
    return {"active": False, "preset": rt.store.save_office_preset(args["id"], preset, draft_only=True)}


def upsert_office_agent(rt: Any, payload: Mapping[str, Any]) -> dict[str, Any]:
    business = rt.business
    if business is None:
        raise ExtensionUnavailable("The Business add-on is unavailable.")
    role = business.upsert_role(dict(payload))
    try:
        rt.global_bus.publish("office.team_updated", {"role_id": role.role_id, "action": "upsert"})
    except Exception:
        logger.debug("Suppressed exception", exc_info=True)
    return {
        "ok": True,
        "role": role.to_dict(),
        "office_team": business.list_team(include_disabled=True),
    }


def delete_office_agent(rt: Any, role_id: str) -> dict[str, Any]:
    business = rt.business
    if business is None:
        raise ExtensionUnavailable("The Business add-on is unavailable.")
    deleted = business.delete_role(role_id)
    try:
        rt.global_bus.publish("office.team_updated", {"role_id": role_id, "action": "delete"})
    except Exception:
        logger.debug("Suppressed exception", exc_info=True)
    return {
        "ok": True,
        "deleted": deleted,
        "role_id": role_id,
        "office_team": business.list_team(include_disabled=True),
    }


def attach_character_vrm(rt: Any, character_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    cid = slugify_character_id(character_id)
    card = rt.characters.get(cid)
    if card is None:
        raise KeyError(f"Unknown character: {character_id}")
    raw_b64 = str(payload.get("vrm_base64") or "").strip()
    if not raw_b64:
        raise ValueError("vrm_base64 is required")
    if "," in raw_b64 and raw_b64.startswith("data:"):
        raw_b64 = raw_b64.split(",", 1)[1]
    data = base64.b64decode(raw_b64)
    if len(data) > 80 * 1024 * 1024:
        raise ValueError("VRM file exceeds 80 MB limit")
    fname = Path(str(payload.get("filename") or f"{cid}.vrm")).name
    if not fname.lower().endswith((".vrm", ".glb")):
        fname = f"{cid}.vrm"
    dest_dir = rt.state_dir / "avatars" / cid
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_path = dest_dir / fname
    dest_path.write_bytes(data)
    card.avatar_kind = "vrm"
    card.avatar_pack = cid
    card.model_url = f"/avatars/{cid}/{fname}"
    saved = rt.characters.upsert(card)
    return {"ok": True, "character": saved.to_dict(), "vrm_path": str(dest_path), "model_url": card.model_url}


def attach_character_portrait(rt: Any, character_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    cid = slugify_character_id(character_id)
    card = rt.characters.get(cid)
    if card is None:
        raise KeyError(f"Unknown character: {character_id}")
    raw_b64 = str(payload.get("image_base64") or "").strip()
    if not raw_b64:
        raise ValueError("image_base64 is required")
    ext = ".png"
    if "," in raw_b64 and raw_b64.startswith("data:"):
        head, raw_b64 = raw_b64.split(",", 1)
        if "jpeg" in head or "jpg" in head:
            ext = ".jpg"
        elif "webp" in head:
            ext = ".webp"
    fname_hint = Path(str(payload.get("filename") or "")).suffix.lower()
    if fname_hint in (".png", ".jpg", ".jpeg", ".webp"):
        ext = ".jpg" if fname_hint == ".jpeg" else fname_hint
    data = base64.b64decode(raw_b64)
    if len(data) > 12 * 1024 * 1024:
        raise ValueError("Portrait image exceeds 12 MB limit")
    dest_dir = rt.state_dir / "avatars" / cid
    dest_dir.mkdir(parents=True, exist_ok=True)
    for old_ext in (".png", ".jpg", ".jpeg", ".webp"):
        old = dest_dir / f"portrait{old_ext}"
        if old.is_file() and old_ext != ext:
            old.unlink(missing_ok=True)
    dest_path = dest_dir / f"portrait{ext}"
    dest_path.write_bytes(data)
    card.avatar_kind = "image"
    card.portrait = f"/avatars/{cid}/portrait{ext}"
    saved = rt.characters.upsert(card)
    return {"ok": True, "character": saved.to_dict(), "portrait_url": card.portrait}


def switch_character_tool(rt: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    cid = str(args.get("character_id") or "").strip()
    try:
        res = activate_character_card(rt, cid or "default")
    except KeyError:
        low = cid.lower()
        match = next((c for c in rt.characters.list_cards() if c.name.lower() == low), None)
        if match is None:
            return {"ok": False, "error": f"Unknown character {cid!r}. Available: {[c.character_id for c in rt.characters.list_cards()]}"}
        res = activate_character_card(rt, match.character_id)
    run_ctx = ACTIVE_RUN_CONTEXT.get() or {}
    sid = str(run_ctx.get("session_id") or "")
    gen = int(run_ctx.get("generation") or 0)
    hub = run_ctx.get("hub") or rt.hub
    target_id = res.get("active_character_id") or "jaeger"
    if sid and hub is not None:
        try:
            if gen > 0:
                hub.publish(sid, "character.changed", {"character_id": target_id}, generation=gen)
            else:
                hub.publish(sid, "character.changed", {"character_id": target_id})
        except Exception:
            logger.debug("Suppressed exception", exc_info=True)
    return res


def office_state(rt: Any) -> dict[str, Any]:
    return build_office_state(rt)
