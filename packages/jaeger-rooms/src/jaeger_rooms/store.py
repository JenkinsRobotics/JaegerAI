"""SQLite WAL persistence for Group Rooms, Context Channels, quote-replies, and emoji reactions."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Sequence

__all__ = ["MAX_REACTIONS_PER_MESSAGE", "Room", "RoomError", "RoomMessage", "RoomStore"]

MAX_REACTIONS_PER_MESSAGE = 8
MAX_REPLY_PREVIEW_BYTES = 500
_SLUG_RE = re.compile(r"[^a-z0-9-]+")


class RoomError(ValueError):
    def __init__(self, code: str, message: str, *, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


def _slugify(text: str) -> str:
    clean = _SLUG_RE.sub("-", str(text or "").strip().lower()).strip("-")
    return clean[:64] or f"room-{uuid.uuid4().hex[:6]}"


def _trim_utf8(text: str, max_bytes: int) -> str:
    raw = str(text or "").strip().encode("utf-8")
    if len(raw) <= max_bytes:
        return raw.decode("utf-8")
    return raw[:max_bytes].decode("utf-8", errors="ignore").rstrip() + "…"


@dataclass
class Room:
    room_id: str
    slug: str
    name: str
    kind: str = "group"  # group | channel
    description: str = ""
    working_folder: str = ""
    shared_instructions: str = ""
    members: list[str] = None  # type: ignore[assignment]
    lead_bot_id: str = ""
    auto_route: bool = True
    max_rounds: int = 3
    max_replies: int = 10
    pinned: bool = False
    created_at: float = 0.0
    updated_at: float = 0.0

    def __post_init__(self) -> None:
        if self.members is None:
            self.members = []

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RoomMessage:
    entry_id: str
    room_id: str
    author: str
    author_kind: str  # user | bot | system
    content: str
    reply_to_id: str = ""
    reply_to_preview: str = ""
    reactions: dict[str, list[str]] = None  # type: ignore[assignment]
    round_num: int = 0
    created_at: float = 0.0

    def __post_init__(self) -> None:
        if self.reactions is None:
            self.reactions = {}

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class RoomStore:
    """Thread-safe SQLite WAL store for Group Rooms & Context Channels."""

    def __init__(self, state_dir: Path | str) -> None:
        self._dir = Path(state_dir).expanduser().resolve()
        self._dir.mkdir(parents=True, exist_ok=True)
        self._db = self._dir / "rooms.sqlite3"
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS rooms (
                    room_id TEXT PRIMARY KEY,
                    slug TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'group',
                    description TEXT NOT NULL DEFAULT '',
                    working_folder TEXT NOT NULL DEFAULT '',
                    shared_instructions TEXT NOT NULL DEFAULT '',
                    members_json TEXT NOT NULL DEFAULT '[]',
                    lead_bot_id TEXT NOT NULL DEFAULT '',
                    auto_route INTEGER NOT NULL DEFAULT 1,
                    max_rounds INTEGER NOT NULL DEFAULT 3,
                    max_replies INTEGER NOT NULL DEFAULT 10,
                    pinned INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS room_messages (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    entry_id TEXT NOT NULL UNIQUE,
                    room_id TEXT NOT NULL,
                    author TEXT NOT NULL,
                    author_kind TEXT NOT NULL DEFAULT 'user',
                    content TEXT NOT NULL,
                    reply_to_id TEXT NOT NULL DEFAULT '',
                    reply_to_preview TEXT NOT NULL DEFAULT '',
                    reactions_json TEXT NOT NULL DEFAULT '{}',
                    round_num INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_room_messages_room ON room_messages(room_id, seq);
                """
            )

    @staticmethod
    def _clean_members(members: Sequence[str] | None) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for m in members or ():
            clean = str(m or "").strip().lower().lstrip("@")
            if clean and clean not in seen:
                seen.add(clean)
                out.append(clean)
        return out

    @staticmethod
    def _row_to_room(row: sqlite3.Row) -> Room:
        try:
            members = json.loads(str(row["members_json"] or "[]"))
            if not isinstance(members, list):
                members = []
        except Exception:  # noqa: BLE001
            members = []
        return Room(
            room_id=str(row["room_id"]),
            slug=str(row["slug"]),
            name=str(row["name"]),
            kind=str(row["kind"]),
            description=str(row["description"]),
            working_folder=str(row["working_folder"]),
            shared_instructions=str(row["shared_instructions"]),
            members=[str(m) for m in members],
            lead_bot_id=str(row["lead_bot_id"]),
            auto_route=bool(row["auto_route"]),
            max_rounds=int(row["max_rounds"]),
            max_replies=int(row["max_replies"]),
            pinned=bool(row["pinned"]),
            created_at=float(row["created_at"]),
            updated_at=float(row["updated_at"]),
        )

    @staticmethod
    def _row_to_message(row: sqlite3.Row) -> RoomMessage:
        try:
            rx = json.loads(str(row["reactions_json"] or "{}"))
            if not isinstance(rx, dict):
                rx = {}
        except Exception:  # noqa: BLE001
            rx = {}
        return RoomMessage(
            entry_id=str(row["entry_id"]),
            room_id=str(row["room_id"]),
            author=str(row["author"]),
            author_kind=str(row["author_kind"]),
            content=str(row["content"]),
            reply_to_id=str(row["reply_to_id"]),
            reply_to_preview=str(row["reply_to_preview"]),
            reactions={str(k): [str(u) for u in v] for k, v in rx.items() if isinstance(v, list)},
            round_num=int(row["round_num"]),
            created_at=float(row["created_at"]),
        )

    def upsert_room(
        self,
        *,
        name: str,
        members: Sequence[str] = (),
        slug: str = "",
        kind: str = "group",
        description: str = "",
        working_folder: str = "",
        shared_instructions: str = "",
        lead_bot_id: str = "",
        auto_route: bool = True,
        max_rounds: int = 3,
        max_replies: int = 10,
        pinned: bool = False,
        room_id: str = "",
    ) -> Room:
        clean_name = " ".join(str(name or "").split()).strip()[:100]
        if not clean_name:
            raise RoomError("bad_input", "Room name is required.")
        clean_kind = "channel" if str(kind or "group").strip().lower() == "channel" else "group"
        clean_slug = _slugify(slug or clean_name)
        clean_members = self._clean_members(members)
        clean_lead = str(lead_bot_id or "").strip().lower().lstrip("@")
        if clean_lead and clean_lead not in clean_members:
            clean_members.insert(0, clean_lead)
        if not clean_lead and clean_members:
            clean_lead = clean_members[0]
        rounds = max(1, min(int(max_rounds), 6))
        replies = max(1, min(int(max_replies), 24))
        now = time.time()

        with self._lock, self._connect() as conn:
            existing = None
            if room_id:
                existing = conn.execute("SELECT * FROM rooms WHERE room_id = ?", (str(room_id),)).fetchone()
            if existing is None:
                existing = conn.execute("SELECT * FROM rooms WHERE slug = ?", (clean_slug,)).fetchone()
            if existing is None:
                rid = str(room_id or "").strip() or f"rm_{uuid.uuid4().hex[:10]}"
                conn.execute(
                    """INSERT INTO rooms(
                           room_id, slug, name, kind, description, working_folder, shared_instructions,
                           members_json, lead_bot_id, auto_route, max_rounds, max_replies, pinned, created_at, updated_at
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        rid, clean_slug, clean_name, clean_kind,
                        str(description or "").strip()[:400],
                        str(working_folder or "").strip()[:400],
                        str(shared_instructions or "").strip()[:6000],
                        json.dumps(clean_members), clean_lead,
                        1 if auto_route else 0, rounds, replies, 1 if pinned else 0, now, now,
                    ),
                )
            else:
                rid = str(existing["room_id"])
                conn.execute(
                    """UPDATE rooms
                       SET name = ?, kind = ?, description = ?, working_folder = ?, shared_instructions = ?,
                           members_json = ?, lead_bot_id = ?, auto_route = ?, max_rounds = ?, max_replies = ?,
                           pinned = ?, updated_at = ?
                       WHERE room_id = ?""",
                    (
                        clean_name, clean_kind,
                        str(description or "").strip()[:400],
                        str(working_folder or "").strip()[:400],
                        str(shared_instructions or "").strip()[:6000],
                        json.dumps(clean_members), clean_lead,
                        1 if auto_route else 0, rounds, replies, 1 if pinned else 0, now, rid,
                    ),
                )
            row = conn.execute("SELECT * FROM rooms WHERE room_id = ?", (rid,)).fetchone()
        return self._row_to_room(row)

    def get(self, room_id_or_slug: str) -> Room | None:
        key = str(room_id_or_slug or "").strip()
        if not key:
            return None
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM rooms WHERE room_id = ? OR slug = ? LIMIT 1",
                (key, key.lower()),
            ).fetchone()
        return self._row_to_room(row) if row is not None else None

    def list_rooms(self, *, kind: str | None = None) -> list[Room]:
        with self._lock, self._connect() as conn:
            if kind:
                rows = conn.execute(
                    "SELECT * FROM rooms WHERE kind = ? ORDER BY pinned DESC, updated_at DESC",
                    (str(kind).strip().lower(),),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM rooms ORDER BY pinned DESC, updated_at DESC").fetchall()
        return [self._row_to_room(r) for r in rows]

    def delete_room(self, room_id_or_slug: str) -> bool:
        room = self.get(room_id_or_slug)
        if room is None:
            return False
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM room_messages WHERE room_id = ?", (room.room_id,))
            cur = conn.execute("DELETE FROM rooms WHERE room_id = ?", (room.room_id,))
        return cur.rowcount > 0

    def append_message(
        self,
        *,
        room_id: str,
        author: str,
        content: str,
        author_kind: str = "user",
        reply_to_id: str = "",
        round_num: int = 0,
    ) -> RoomMessage:
        room = self.get(room_id)
        if room is None:
            raise RoomError("not_found", f"Room not found: {room_id}", status=404)
        body = str(content or "").strip()
        if not body:
            raise RoomError("bad_input", "Message content is required.")
        if len(body.encode("utf-8")) > 32000:
            raise RoomError("too_large", "Room message exceeds 32,000 byte limit.")
        kind = author_kind if author_kind in ("user", "bot", "system") else "user"
        eid = f"msg_{uuid.uuid4().hex[:12]}"
        now = time.time()
        clean_reply_id = str(reply_to_id or "").strip()
        preview = ""

        with self._lock, self._connect() as conn:
            if clean_reply_id:
                parent = conn.execute(
                    "SELECT author, content FROM room_messages WHERE entry_id = ? AND room_id = ?",
                    (clean_reply_id, room.room_id),
                ).fetchone()
                if parent is None:
                    raise RoomError("bad_reply", f"Quoted message {clean_reply_id} not found in room.", status=404)
                preview = _trim_utf8(f"{parent['author']}: {parent['content']}", MAX_REPLY_PREVIEW_BYTES)
            conn.execute(
                """INSERT INTO room_messages(
                       entry_id, room_id, author, author_kind, content, reply_to_id, reply_to_preview,
                       reactions_json, round_num, created_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, '{}', ?, ?)""",
                (eid, room.room_id, str(author or "owner").strip()[:64], kind, body, clean_reply_id, preview, int(round_num), now),
            )
            conn.execute("UPDATE rooms SET updated_at = ? WHERE room_id = ?", (now, room.room_id))
            row = conn.execute("SELECT * FROM room_messages WHERE entry_id = ?", (eid,)).fetchone()
        return self._row_to_message(row)

    def get_message(self, entry_id: str) -> RoomMessage | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM room_messages WHERE entry_id = ?", (str(entry_id),)).fetchone()
        return self._row_to_message(row) if row is not None else None

    def list_messages(self, room_id_or_slug: str, *, limit: int = 100) -> list[RoomMessage]:
        room = self.get(room_id_or_slug)
        if room is None:
            return []
        cap = max(1, min(int(limit), 300))
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM (SELECT * FROM room_messages WHERE room_id = ? ORDER BY seq DESC LIMIT ?) ORDER BY seq ASC",
                (room.room_id, cap),
            ).fetchall()
        return [self._row_to_message(r) for r in rows]

    def toggle_reaction(self, room_id_or_slug: str, entry_id: str, *, emoji: str, actor: str) -> RoomMessage:
        room = self.get(room_id_or_slug)
        if room is None:
            raise RoomError("not_found", f"Room not found: {room_id_or_slug}", status=404)
        em = str(emoji or "").strip()[:16]
        who = str(actor or "owner").strip()[:64]
        if not em:
            raise RoomError("bad_input", "emoji is required.")
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM room_messages WHERE entry_id = ? AND room_id = ?",
                (str(entry_id), room.room_id),
            ).fetchone()
            if row is None:
                raise RoomError("not_found", f"Message not found: {entry_id}", status=404)
            msg = self._row_to_message(row)
            rx = {k: list(v) for k, v in msg.reactions.items()}
            users = rx.get(em, [])
            if who in users:
                users.remove(who)
                if users:
                    rx[em] = users
                else:
                    rx.pop(em, None)
            else:
                if em not in rx and len(rx) >= MAX_REACTIONS_PER_MESSAGE:
                    raise RoomError(
                        "reaction_limit",
                        f"Message already has {MAX_REACTIONS_PER_MESSAGE} unique reactions.",
                    )
                users.append(who)
                rx[em] = users
            conn.execute(
                "UPDATE room_messages SET reactions_json = ? WHERE entry_id = ?",
                (json.dumps(rx, ensure_ascii=False), msg.entry_id),
            )
            updated = conn.execute("SELECT * FROM room_messages WHERE entry_id = ?", (msg.entry_id,)).fetchone()
        return self._row_to_message(updated)
