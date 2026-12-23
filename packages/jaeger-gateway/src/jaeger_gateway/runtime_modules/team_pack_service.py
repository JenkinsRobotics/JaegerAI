"""Gateway runtime service for 1-file TEAM.md team packs (import into the roster, export from it)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..team_pack import TeamPack, install_team_pack, parse_team_pack, render_team_pack


def import_team_pack_markdown(rt: Any, markdown_text: str) -> dict[str, Any]:
    """Parse and idempotently install a 1-file TEAM.md pack into Jaeger's roster, routines and pages."""
    pack = parse_team_pack(markdown_text)

    def _upsert_bot(spec: Mapping[str, Any]) -> None:
        rt.bot_roster.upsert(
            bot_id=str(spec.get("bot_id") or ""),
            name=str(spec.get("name") or spec.get("bot_id") or "Specialist"),
            specialty=str(spec.get("specialty") or "Generalist specialist"),
            instructions=str(spec.get("system_prompt") or ""),
            approval_level=str(spec.get("approval_level") or "ask_on_write"),
            send_policy=str(spec.get("send_policy") or "ask"),
            is_chief=bool(spec.get("is_chief", False)),
        )

    res = install_team_pack(
        pack,
        bot_upserter=_upsert_bot,
        routine_store=getattr(rt, "routines", None),
        page_store=getattr(rt, "live_pages", None),
    )
    rt.global_bus.publish("team_pack.imported", {"name": pack.name, "bots": len(res["bots"])})
    return res


def export_team_pack_markdown(rt: Any, *, name: str = "Jaeger Team", description: str = "") -> str:
    """Export current Jaeger specialist bots and routines as a portable 1-file TEAM.md."""
    bots = [
        {
            "id": b.bot_id,
            "name": b.name,
            "specialty": b.specialty,
            "approval_level": b.approval_level,
            "send_policy": b.send_policy,
            "is_chief": b.is_chief,
        }
        for b in rt.bot_roster.list_bots(enabled_only=True)
    ]
    routines = [
        {
            "bot_id": r.bot_id,
            "name": r.name,
            "trigger_type": r.trigger_type,
            "cron_expr": r.cron_expr,
            "interval_s": r.interval_s,
            "instruction": r.instruction,
        }
        for r in (rt.routines.list_routines(enabled_only=True) if getattr(rt, "routines", None) is not None else [])
    ]
    lead = next((b["id"] for b in bots if b.get("is_chief")), bots[0]["id"] if bots else "coder")
    pack = TeamPack(
        name=name,
        description=description or "Exported JaegerAI specialist team pack",
        lead=lead,
        bots=bots,
        routines=routines,
    )
    return render_team_pack(pack)


__all__ = ["export_team_pack_markdown", "import_team_pack_markdown"]
