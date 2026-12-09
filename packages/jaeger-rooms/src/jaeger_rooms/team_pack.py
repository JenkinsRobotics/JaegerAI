"""1-File `TEAM.md` YAML-frontmatter + Markdown Team Pack parser, renderer, and idempotent installer."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any

from .store import RoomError, RoomStore

__all__ = ["TeamPack", "install_team_pack", "parse_team_pack", "render_team_pack"]

_FRONTMATTER_RE = re.compile(r"^\s*---\s*\n(.*?)\n---\s*\n?(.*)$", re.DOTALL)


@dataclass
class TeamPack:
    name: str
    description: str = ""
    lead: str = ""
    bots: list[dict[str, Any]] = field(default_factory=list)
    rooms: list[dict[str, Any]] = field(default_factory=list)
    routines: list[dict[str, Any]] = field(default_factory=list)
    pages: list[dict[str, Any]] = field(default_factory=list)
    playbook: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _safe_load_frontmatter(raw: str) -> dict[str, Any]:
    text = str(raw or "").strip()
    if not text:
        return {}
    if text.startswith("{"):
        parsed = json.loads(text)
    else:
        try:
            import yaml  # type: ignore[import-untyped]

            parsed = yaml.safe_load(text)
        except ImportError as exc:
            raise RoomError("yaml_missing", "PyYAML is required for YAML TEAM.md frontmatter; JSON frontmatter also supported.") from exc
    if not isinstance(parsed, dict):
        raise RoomError("invalid_team_pack", "TEAM.md frontmatter must be a mapping/object.")
    return parsed


def parse_team_pack(markdown_text: str) -> TeamPack:
    """Parse a 1-file TEAM.md pack (YAML or JSON frontmatter + Markdown playbook body)."""
    m = _FRONTMATTER_RE.match(str(markdown_text or ""))
    if not m:
        raise RoomError("invalid_team_pack", "TEAM.md must begin with `---` frontmatter block.")
    meta = _safe_load_frontmatter(m.group(1))
    body = m.group(2).strip()
    name = " ".join(str(meta.get("name") or "").split()).strip()[:100]
    if not name:
        raise RoomError("invalid_team_pack", "TEAM.md frontmatter requires a non-empty `name`.")

    def _dict_list(key: str) -> list[dict[str, Any]]:
        val = meta.get(key)
        if val is None:
            return []
        if not isinstance(val, list) or not all(isinstance(x, dict) for x in val):
            raise RoomError("invalid_team_pack", f"TEAM.md `{key}` must be a list of objects.")
        return [dict(x) for x in val]

    return TeamPack(
        name=name,
        description=str(meta.get("description") or "").strip()[:400],
        lead=str(meta.get("lead") or "").strip().lower().lstrip("@"),
        bots=_dict_list("bots"),
        rooms=_dict_list("rooms"),
        routines=_dict_list("routines"),
        pages=_dict_list("pages"),
        playbook=body,
    )


def render_team_pack(pack: TeamPack) -> str:
    """Export a TeamPack back to portable 1-file `TEAM.md` format."""
    meta = {
        "name": pack.name,
        "description": pack.description,
        "lead": pack.lead,
        "bots": pack.bots,
        "rooms": pack.rooms,
        "routines": pack.routines,
        "pages": pack.pages,
    }
    try:
        import yaml  # type: ignore[import-untyped]

        fm = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    except ImportError:
        fm = json.dumps(meta, indent=2, ensure_ascii=False)
    body = pack.playbook.strip() or f"# {pack.name}\n\n{pack.description}\n"
    return f"---\n{fm}\n---\n\n{body}\n"


def install_team_pack(
    pack: TeamPack,
    *,
    room_store: RoomStore,
    bot_upserter: Any = None,
    routine_store: Any = None,
    page_store: Any = None,
) -> dict[str, Any]:
    """Idempotently install bots, rooms, routines, and starter Live Pages from a TeamPack."""
    installed_bots: list[str] = []
    installed_rooms: list[dict[str, Any]] = []
    installed_routines: list[dict[str, Any]] = []
    installed_pages: list[dict[str, Any]] = []

    if bot_upserter is not None:
        for b in pack.bots:
            bid = str(b.get("id") or b.get("bot_id") or "").strip().lower()
            if not bid:
                continue
            bot_upserter(
                {
                    "bot_id": bid,
                    "name": str(b.get("name") or bid.title()),
                    "specialty": str(b.get("specialty") or b.get("role") or ""),
                    "system_prompt": str(b.get("system_prompt") or pack.playbook[:2000]),
                    "approval_level": str(b.get("approval_level") or "full_access"),
                    "send_policy": str(b.get("send_policy") or "ask"),
                    "is_chief": bool(b.get("is_chief", bid == pack.lead)),
                }
            )
            installed_bots.append(bid)

    default_members = [str(b.get("id") or b.get("bot_id") or "").strip().lower() for b in pack.bots if b.get("id") or b.get("bot_id")]
    for rm in pack.rooms:
        members = rm.get("members") or default_members
        shared_instr = str(rm.get("shared_instructions") or pack.playbook or "")
        created = room_store.upsert_room(
            name=str(rm.get("name") or pack.name),
            slug=str(rm.get("slug") or ""),
            kind=str(rm.get("kind") or "group"),
            description=str(rm.get("description") or pack.description),
            working_folder=str(rm.get("working_folder") or ""),
            shared_instructions=shared_instr,
            members=members,
            lead_bot_id=str(rm.get("lead") or rm.get("lead_bot_id") or pack.lead),
            auto_route=bool(rm.get("auto_route", True)),
            max_rounds=int(rm.get("max_rounds") or 3),
            max_replies=int(rm.get("max_replies") or 10),
            pinned=bool(rm.get("pinned", False)),
        )
        installed_rooms.append(created.to_dict())

    if routine_store is not None:
        for rt_spec in pack.routines:
            r = routine_store.save_routine(
                bot_id=str(rt_spec.get("bot_id") or pack.lead or "chief"),
                name=str(rt_spec.get("name") or "Team Routine"),
                instruction=str(rt_spec.get("instruction") or ""),
                trigger_type=str(rt_spec.get("trigger_type") or "cron"),
                cron_expr=str(rt_spec.get("cron_expr") or ""),
                interval_s=rt_spec.get("interval_s"),
                folder=str(rt_spec.get("folder") or ""),
                enabled=bool(rt_spec.get("enabled", True)),
            )
            installed_routines.append(r.to_dict())

    if page_store is not None:
        for pg in pack.pages:
            p = page_store.upsert_page(
                title=str(pg.get("title") or pack.name),
                content=str(pg.get("content") or pack.playbook or f"# {pack.name}"),
                slug=str(pg.get("slug") or ""),
                bot_id=str(pg.get("bot_id") or pack.lead or "chief"),
                fmt=str(pg.get("format") or "markdown"),
                summary=str(pg.get("summary") or pack.description),
                pinned=bool(pg.get("pinned", False)),
            )
            installed_pages.append(p.to_dict())

    return {
        "ok": True,
        "pack_name": pack.name,
        "bots": installed_bots,
        "rooms": installed_rooms,
        "routines": installed_routines,
        "pages": installed_pages,
    }
