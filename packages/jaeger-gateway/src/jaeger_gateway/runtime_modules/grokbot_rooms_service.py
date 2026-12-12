"""Gateway runtime orchestration for Wave 2 Group Rooms, Context Channels & 1-file TEAM.md packs."""

from __future__ import annotations

import sys
import threading
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from jaeger_contracts import SandboxProfile
from jaeger_rooms import (
    Room,
    RoomMessage,
    TeamPack,
    install_team_pack,
    parse_team_pack,
    render_team_pack,
)

from .assignment_coordinator import enabled_specialist


def pick_room_bot_auto(rt: Any, room: Room, text: str) -> list[str]:
    """Fast deterministic router choosing the best member bot when nobody is @mentioned."""
    available = {bot.bot_id for bot in rt.bot_roster.list_bots(enabled_only=True)}
    members = [member for member in room.members if member in available]
    if not members:
        return []
    best = rt.bot_roster.pick_best_bot(text)
    if best is not None and best.bot_id in members:
        return [best.bot_id]
    return [room.lead_bot_id if room.lead_bot_id in members else members[0]]


def _invoke_bot_in_room(rt: Any, room: Room, bot_id: str, prompt: str, _round_num: int) -> str:
    """Execute one specialist bot turn synchronously inside a worker thread for RoomTurnRouter."""
    if bot_id not in room.members or enabled_specialist(rt, bot_id) is None:
        return "(pass)"
    if rt.governor.snapshot().get("estop_active"):
        return "(pass)"
    ws = Path(room.working_folder).expanduser().resolve() if room.working_folder else rt.workspace
    if not ws.is_dir():
        ws = rt.workspace
    profile = SandboxProfile(workspace=ws, allow_network=True, read_only_default=False)
    loop = rt._build_subagent_loop(
        child_id=f"room_{room.slug}_{bot_id}",
        role=bot_id,
        effective_profile=profile,
        is_autonomous=True,
    )
    res = loop.run_turn(prompt, max_steps=12)
    if isinstance(res, Mapping):
        return str(res.get("content") or res.get("error") or "").strip()
    return str(getattr(res, "content", "") or "").strip()


def post_room_message(
    rt: Any,
    room_id_or_slug: str,
    *,
    sender: str = "owner",
    text: str,
    sender_kind: str = "user",
    reply_to_id: str = "",
    async_turn: bool = False,
    sync_invoke: Callable[[Room, str, str, int], str | Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Post a message to a Group Room and coordinate multi-round `@mention` bot replies."""
    if getattr(rt, "rooms", None) is None or getattr(rt, "room_router", None) is None:
        return {"ok": False, "error": "Group rooms store unavailable"}

    def _emit_msg(msg: RoomMessage) -> None:
        rt.global_bus.publish(
            "room.message",
            {
                "room_id": msg.room_id,
                "entry_id": msg.entry_id,
                "author": msg.author,
                "author_kind": msg.author_kind,
                "round_num": msg.round_num,
                "preview": msg.content[:240],
            },
        )

    unavailable: list[str] = []

    def available(bot_id: str) -> bool:
        if enabled_specialist(rt, bot_id) is not None:
            return True
        if bot_id not in unavailable:
            unavailable.append(bot_id)
        return False

    def invoker(rm: Room, bid: str, prompt: str, round_num: int) -> str | Mapping[str, Any]:
        # Recheck on each round. A previous reply can mention a retired member.
        if not available(bid):
            return "(pass)"
        if sync_invoke is not None:
            return sync_invoke(rm, bid, prompt, round_num)
        return _invoke_bot_in_room(rt, rm, bid, prompt, round_num)


    auto_picker: Callable[[Room, str], Sequence[str]] = lambda rm, txt: pick_room_bot_auto(rt, rm, txt)

    if not async_turn:
        result = rt.room_router.run_turn(
            room_id_or_slug,
            sender=sender,
            text=text,
            sender_kind=sender_kind,
            reply_to_id=reply_to_id,
            invoke_bot=invoker,
            auto_picker=auto_picker,
            on_message=_emit_msg,
        )
        return {**result, "unavailable_targets": unavailable}

    room = rt.rooms.get(room_id_or_slug)
    if room is None:
        return {"ok": False, "error": f"Room not found: {room_id_or_slug}"}
    reply_author = ""
    if reply_to_id:
        quoted = rt.rooms.get_message(reply_to_id)
        if quoted is not None and quoted.room_id == room.room_id:
            reply_author = quoted.author
    user_msg = rt.rooms.append_message(
        room_id=room.room_id,
        author=sender,
        author_kind=sender_kind,
        content=text,
        reply_to_id=reply_to_id,
        round_num=0,
    )
    _emit_msg(user_msg)
    targets = rt.room_router.resolve_targets(
        room, text, sender=sender, reply_to_author=reply_author, auto_picker=auto_picker
    )

    targets = [bot_id for bot_id in targets if available(bot_id)]
    initially_unavailable = unavailable.copy()

    def _bg_worker() -> None:
        cur_targets = list(targets)
        replies_count = 0
        for round_num in range(1, room.max_rounds + 1):
            if not cur_targets:
                break
            next_targets: list[str] = []
            seen_next: set[str] = set()
            for bot_id in cur_targets:
                if replies_count >= room.max_replies:
                    return
                recent = rt.rooms.list_messages(room.room_id, limit=24)
                prompt = rt.room_router.build_bot_prompt(room, bot_id=bot_id, recent_messages=recent, round_num=round_num)
                try:
                    raw = invoker(room, bot_id, prompt, round_num)
                    content = (
                        str(raw.get("content") or raw.get("error") or "").strip()
                        if isinstance(raw, Mapping)
                        else str(raw or "").strip()
                    )
                except Exception as exc:  # noqa: BLE001
                    err_text = f"{type(exc).__name__}: {exc}"
                    print(f"[jaeger-rooms] bot {bot_id} failed in room {room.slug}: {err_text}", file=sys.stderr, flush=True)
                    rt.global_bus.publish(
                        "room.error",
                        {"room_id": room.room_id, "slug": room.slug, "bot_id": bot_id, "error": err_text[:300]},
                    )
                    content = ""
                if not content or content.strip().lower() == "(pass)":
                    continue
                msg = rt.rooms.append_message(
                    room_id=room.room_id, author=bot_id, author_kind="bot", content=content, round_num=round_num
                )
                replies_count += 1
                _emit_msg(msg)
                from jaeger_rooms import extract_mentions

                for nxt in extract_mentions(content, room.members, exclude=bot_id):
                    if nxt not in seen_next:
                        seen_next.add(nxt)
                        next_targets.append(nxt)
            cur_targets = next_targets

    if targets:
        threading.Thread(target=_bg_worker, name=f"jaeger-room-{room.slug[:16]}", daemon=True).start()
    return {
        "ok": True,
        "room_id": room.room_id,
        "slug": room.slug,
        "user_message": user_msg.to_dict(),
        "dispatched_targets": targets,
        "unavailable_targets": initially_unavailable,
        "async": True,
    }


def import_team_pack_markdown(rt: Any, markdown_text: str) -> dict[str, Any]:
    """Parse and idempotently install a 1-file TEAM.md pack into Jaeger's roster, rooms, routines & pages."""
    pack = parse_team_pack(markdown_text)

    def _upsert_bot(spec: Mapping[str, Any]) -> None:
        rt.bot_roster.upsert(
            bot_id=str(spec.get("bot_id") or ""),
            name=str(spec.get("name") or spec.get("bot_id") or "Specialist"),
            specialty=str(spec.get("specialty") or "Generalist specialist"),
            instructions=str(spec.get("system_prompt") or ""),
            approval_level=str(spec.get("approval_level") or "full_access"),
            send_policy=str(spec.get("send_policy") or "ask"),
            is_chief=bool(spec.get("is_chief", False)),
        )

    res = install_team_pack(
        pack,
        room_store=rt.rooms,
        bot_upserter=_upsert_bot,
        routine_store=getattr(rt, "routines", None),
        page_store=getattr(rt, "live_pages", None),
    )
    rt.global_bus.publish("team_pack.imported", {"name": pack.name, "rooms": len(res["rooms"]), "bots": len(res["bots"])})
    return res


def export_team_pack_markdown(rt: Any, *, name: str = "Jaeger Team", description: str = "") -> str:
    """Export current Jaeger specialist bots, rooms, routines & pages as a portable 1-file TEAM.md."""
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
    rooms = [
        {
            "name": r.name,
            "slug": r.slug,
            "kind": r.kind,
            "description": r.description,
            "members": r.members,
            "lead": r.lead_bot_id,
            "auto_route": r.auto_route,
            "pinned": r.pinned,
        }
        for r in (rt.rooms.list_rooms() if getattr(rt, "rooms", None) is not None else [])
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
        rooms=rooms,
        routines=routines,
    )
    return render_team_pack(pack)


__all__ = [
    "export_team_pack_markdown",
    "import_team_pack_markdown",
    "pick_room_bot_auto",
    "post_room_message",
]
