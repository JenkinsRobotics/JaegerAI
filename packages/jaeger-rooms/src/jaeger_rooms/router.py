"""Host-owned Group Room multi-round `@mention` router with round/reply brakes and silent `(pass)`."""

from __future__ import annotations

import re
from typing import Any, Callable, Mapping, Sequence

from .store import Room, RoomError, RoomMessage, RoomStore

__all__ = ["RoomTurnRouter", "extract_mentions"]

_MENTION_RE = re.compile(r"(?<![\w.])@([a-zA-Z0-9_-]{1,32})")
_PASS_RE = re.compile(r"^\s*\(\s*pass\s*\)\s*$", re.IGNORECASE)


def extract_mentions(text: str, valid_members: Sequence[str], *, exclude: str = "") -> list[str]:
    """Extract ordered, deduplicated valid `@member` mentions (and `@all` expansion) ignoring emails."""
    clean_members = [str(m).strip().lower() for m in valid_members if str(m).strip()]
    member_set = set(clean_members)
    skip = str(exclude or "").strip().lower()
    raw_hits = [m.group(1).lower() for m in _MENTION_RE.finditer(str(text or ""))]
    targets: list[str] = []
    seen: set[str] = set()
    for hit in raw_hits:
        if hit == "all":
            for member in clean_members:
                if member != skip and member not in seen:
                    seen.add(member)
                    targets.append(member)
        elif hit in member_set and hit != skip and hit not in seen:
            seen.add(hit)
            targets.append(hit)
    return targets


class RoomTurnRouter:
    """Coordinates bounded multi-round turns inside Group Rooms and Context Channels."""

    def __init__(self, store: RoomStore) -> None:
        self._store = store

    def resolve_targets(
        self,
        room: Room,
        text: str,
        *,
        sender: str = "owner",
        reply_to_author: str = "",
        auto_picker: Callable[[Room, str], Sequence[str]] | None = None,
    ) -> list[str]:
        clean_sender = str(sender or "").strip().lower()
        explicit = extract_mentions(text, room.members, exclude=clean_sender)
        if explicit:
            return explicit
        quoted = str(reply_to_author or "").strip().lower()
        if quoted and quoted in room.members and quoted != clean_sender:
            return [quoted]
        if not room.auto_route:
            return []
        if auto_picker is not None:
            picked = [
                str(b).strip().lower()
                for b in (auto_picker(room, text) or ())
                if str(b).strip().lower() in room.members and str(b).strip().lower() != clean_sender
            ]
            if picked:
                return list(dict.fromkeys(picked))
        if room.lead_bot_id and room.lead_bot_id in room.members and room.lead_bot_id != clean_sender:
            return [room.lead_bot_id]
        for m in room.members:
            if m != clean_sender:
                return [m]
        return []

    def build_bot_prompt(
        self,
        room: Room,
        *,
        bot_id: str,
        recent_messages: Sequence[RoomMessage],
        round_num: int,
    ) -> str:
        header = [
            f"[GROUP ROOM: #{room.slug} — {room.name} ({room.kind})]",
            f"You are @{bot_id}. Members in this room: {', '.join('@' + m for m in room.members)}.",
        ]
        if room.working_folder:
            header.append(f"Shared working folder: {room.working_folder}")
        if room.shared_instructions:
            header.append(f"Room instructions:\n{room.shared_instructions}")
        header.append(
            f"Round {round_num}/{room.max_rounds}. Mention another member with @name only if you need their input; "
            "reply literally `(pass)` if you have nothing to add."
        )
        transcript_lines = []
        for m in recent_messages[-18:]:
            quote = f" (replying to: {m.reply_to_preview[:120]})" if m.reply_to_preview else ""
            transcript_lines.append(f"@{m.author}{quote}: {m.content}")
        return "\n".join(header) + "\n\nRecent transcript:\n" + "\n".join(transcript_lines)

    def run_turn(
        self,
        room_id_or_slug: str,
        *,
        sender: str,
        text: str,
        sender_kind: str = "user",
        reply_to_id: str = "",
        invoke_bot: Callable[[Room, str, str, int], str | Mapping[str, Any]],
        auto_picker: Callable[[Room, str], Sequence[str]] | None = None,
        on_message: Callable[[RoomMessage], None] | None = None,
    ) -> dict[str, Any]:
        room = self._store.get(room_id_or_slug)
        if room is None:
            raise RoomError("not_found", f"Room not found: {room_id_or_slug}", status=404)

        reply_author = ""
        if reply_to_id:
            quoted = self._store.get_message(reply_to_id)
            if quoted is not None and quoted.room_id == room.room_id:
                reply_author = quoted.author

        user_msg = self._store.append_message(
            room_id=room.room_id,
            author=sender,
            author_kind=sender_kind,
            content=text,
            reply_to_id=reply_to_id,
            round_num=0,
        )
        if on_message is not None:
            on_message(user_msg)

        targets = self.resolve_targets(
            room,
            text,
            sender=sender,
            reply_to_author=reply_author,
            auto_picker=auto_picker,
        )
        replies: list[RoomMessage] = []
        limited = False
        rounds_executed = 0

        for round_num in range(1, room.max_rounds + 1):
            if not targets:
                break
            rounds_executed = round_num
            next_targets: list[str] = []
            seen_next: set[str] = set()
            for bot_id in targets:
                if len(replies) >= room.max_replies:
                    limited = True
                    break
                recent = self._store.list_messages(room.room_id, limit=24)
                prompt = self.build_bot_prompt(room, bot_id=bot_id, recent_messages=recent, round_num=round_num)
                raw_out = invoke_bot(room, bot_id, prompt, round_num)
                content = (
                    str(raw_out.get("content") or raw_out.get("error") or "").strip()
                    if isinstance(raw_out, Mapping)
                    else str(raw_out or "").strip()
                )
                if not content or _PASS_RE.match(content):
                    continue
                msg = self._store.append_message(
                    room_id=room.room_id,
                    author=bot_id,
                    author_kind="bot",
                    content=content,
                    round_num=round_num,
                )
                replies.append(msg)
                if on_message is not None:
                    on_message(msg)
                for nxt in extract_mentions(content, room.members, exclude=bot_id):
                    if nxt not in seen_next:
                        seen_next.add(nxt)
                        next_targets.append(nxt)
            if limited:
                break
            if next_targets and round_num == room.max_rounds:
                limited = True
                break
            targets = next_targets

        return {
            "ok": True,
            "room_id": room.room_id,
            "slug": room.slug,
            "user_message": user_msg.to_dict(),
            "replies": [r.to_dict() for r in replies],
            "rounds_executed": rounds_executed,
            "group_turn_limited": limited,
        }
