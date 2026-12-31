"""SQLite WAL repository and safety guards for native JaegerAI GroupChat (`/v1/groups`).

Independent of `compat/hermes`: provides durable group, member, and monotonic message
storage with fail-closed E-Stop checking, hop-count bounds, relay-chain cycle detection,
and idempotency conflict protection.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import threading
import time
import uuid
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .routes_helpers import governor_estop_active

logger = logging.getLogger(__name__)

GROUP_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}$")
MEMBER_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,95}$")
MENTION_RE = re.compile(r"@([a-zA-Z0-9][a-zA-Z0-9_.-]{0,63})")
VALID_GROUP_STATUSES = frozenset({"active", "stopped", "archived"})
VALID_MEMBER_KINDS = frozenset({"human", "agent", "peer"})
VALID_MEMBER_ROLES = frozenset({"owner", "member", "observer"})
DEFAULT_MAX_HOPS, MIN_HOPS, MAX_HOPS_CAP, MAX_CONTENT_LEN = 4, 1, 8, 32_000

_GROUPS_SCHEMA = """
CREATE TABLE IF NOT EXISTS core_groups (
    group_id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active', max_hops INTEGER NOT NULL DEFAULT 4,
    metadata_json TEXT NOT NULL DEFAULT '{}', created_at REAL NOT NULL, updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS core_group_members (
    group_id TEXT NOT NULL REFERENCES core_groups(group_id) ON DELETE CASCADE,
    member_id TEXT NOT NULL, display_name TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'agent',
    role TEXT NOT NULL DEFAULT 'member', joined_at REAL NOT NULL,
    PRIMARY KEY (group_id, member_id)
);
CREATE TABLE IF NOT EXISTS core_group_messages (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, message_id TEXT UNIQUE NOT NULL,
    group_id TEXT NOT NULL REFERENCES core_groups(group_id) ON DELETE CASCADE,
    sender_id TEXT NOT NULL, sender_kind TEXT NOT NULL DEFAULT 'human', content TEXT NOT NULL,
    mentions_json TEXT NOT NULL DEFAULT '[]', hop_count INTEGER NOT NULL DEFAULT 0,
    relay_chain_json TEXT NOT NULL DEFAULT '[]', origin_message_id TEXT NOT NULL DEFAULT '',
    idempotency_key TEXT NOT NULL DEFAULT '', payload_digest TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}', created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_core_group_messages_group_seq ON core_group_messages(group_id, seq);
CREATE UNIQUE INDEX IF NOT EXISTS idx_core_group_messages_idemp
    ON core_group_messages(group_id, idempotency_key) WHERE idempotency_key != '';
"""


class GroupRelayGuardError(ValueError):
    """Structured error raised when a group relay or mutation violates a safety guard."""

    def __init__(self, message: str, *, code: str, status: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


def is_group_estop_active(state_dir: Path | None = None, governor: Any = None) -> bool:
    """Fail-closed E-Stop check against governor and persisted lock/JSON state files."""
    if governor is not None:
        if governor_estop_active(governor):
            return True
        fn = getattr(governor, "is_estop_active", None)
        if callable(fn) and bool(fn()):
            return True
    if state_dir is None:
        return False
    for cand in (state_dir / "droid" / "estop.lock", state_dir / "estop.json", state_dir / "hardware_estop.json"):
        if not cand.is_file():
            continue
        try:
            raw = json.loads(cand.read_text(encoding="utf-8"))
            if isinstance(raw, Mapping) and bool(raw.get("engaged") or raw.get("active") or raw.get("latched")):
                return True
        except (OSError, ValueError):
            logger.warning("Unreadable/corrupt E-Stop file %s; failing closed for group relay", cand, exc_info=True)
            return True
    return False


def _normalize_id(raw: Any, pattern: re.Pattern[str], label: str, *, prefix: str | None = None) -> str:
    if (raw is None or raw == "") and prefix is not None:
        return f"{prefix}_{uuid.uuid4().hex[:12]}"
    if not isinstance(raw, str) or not raw.strip() or not pattern.match(raw.strip()):
        raise ValueError(f"{label} must be a valid non-empty identifier")
    return raw.strip()


def _normalize_max_hops(raw: Any) -> int:
    if raw is None:
        return DEFAULT_MAX_HOPS
    if isinstance(raw, bool) or not isinstance(raw, int) or not (MIN_HOPS <= raw <= MAX_HOPS_CAP):
        raise ValueError(f"max_hops must be an integer between {MIN_HOPS} and {MAX_HOPS_CAP}")
    return raw


def _payload_digest(sender_id: str, content: str, relay_chain: Sequence[str], hop_count: int) -> str:
    raw = json.dumps(
        {"sender_id": sender_id, "content": content, "relay_chain": list(relay_chain), "hop_count": hop_count},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _extract_mentions(content: str, explicit: Any = None) -> list[str]:
    found: list[str] = []
    for item in (explicit if isinstance(explicit, list) else []):
        clean = str(item or "").strip().lstrip("@")
        if clean and clean not in found:
            found.append(clean)
    for match in MENTION_RE.findall(content):
        if match not in found:
            found.append(match)
    return found


class CoreGroupStore:
    """SQLite WAL repository for native JaegerAI GroupChat rooms, members, and message logs."""

    def __init__(self, store_or_path: Any) -> None:
        if hasattr(store_or_path, "_connect"):
            self._store, self._db_path = store_or_path, Path(store_or_path.db_path)
        else:
            self._store, self._db_path = None, Path(store_or_path).expanduser().resolve()
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with self._connect() as conn:
            conn.executescript(_GROUPS_SCHEMA)

    @property
    def db_path(self) -> Path:
        return self._db_path

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        if self._store is not None:
            with self._store._connect() as conn:
                yield conn
            return
        with self._lock:
            conn = sqlite3.connect(str(self._db_path), timeout=15.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            conn.execute("PRAGMA busy_timeout=5000;")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _format_group(self, conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        gid = str(row["group_id"])
        mrows = conn.execute(
            "SELECT member_id, display_name, kind, role, joined_at FROM core_group_members "
            "WHERE group_id = ? ORDER BY joined_at ASC, member_id ASC",
            (gid,),
        ).fetchall()
        cnt = conn.execute(
            "SELECT COUNT(*) AS c, COALESCE(MAX(seq), 0) AS s FROM core_group_messages WHERE group_id = ?", (gid,)
        ).fetchone()
        return {
            "group_id": gid, "name": str(row["name"]), "description": str(row["description"]),
            "status": str(row["status"]), "max_hops": int(row["max_hops"]),
            "metadata": json.loads(str(row["metadata_json"] or "{}")),
            "members": [
                {"member_id": str(m["member_id"]), "display_name": str(m["display_name"]),
                 "kind": str(m["kind"]), "role": str(m["role"]), "joined_at": float(m["joined_at"])}
                for m in mrows
            ],
            "message_count": int(cnt["c"]) if cnt else 0, "last_seq": int(cnt["s"]) if cnt else 0,
            "created_at": float(row["created_at"]), "updated_at": float(row["updated_at"]),
        }

    @staticmethod
    def _format_message(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "seq": int(row["seq"]), "message_id": str(row["message_id"]), "group_id": str(row["group_id"]),
            "sender_id": str(row["sender_id"]), "sender_kind": str(row["sender_kind"]), "content": str(row["content"]),
            "mentions": json.loads(str(row["mentions_json"] or "[]")), "hop_count": int(row["hop_count"]),
            "relay_chain": json.loads(str(row["relay_chain_json"] or "[]")),
            "origin_message_id": str(row["origin_message_id"]), "idempotency_key": str(row["idempotency_key"]),
            "metadata": json.loads(str(row["metadata_json"] or "{}")), "created_at": float(row["created_at"]),
        }

    @staticmethod
    def _upsert_member_row(conn: sqlite3.Connection, gid: str, m: Mapping[str, Any], now: float) -> None:
        mid = _normalize_id(m.get("member_id"), MEMBER_ID_RE, "member_id")
        dname = str(m.get("display_name") or mid).strip()[:120]
        kind, role = str(m.get("kind") or "agent").strip().lower(), str(m.get("role") or "member").strip().lower()
        if kind not in VALID_MEMBER_KINDS or role not in VALID_MEMBER_ROLES:
            raise ValueError("Invalid member kind or role")
        conn.execute(
            "INSERT INTO core_group_members VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(group_id, member_id) DO UPDATE SET "
            "display_name=excluded.display_name, kind=excluded.kind, role=excluded.role",
            (gid, mid, dname, kind, role, now),
        )

    def list_groups(self, *, include_archived: bool = False, limit: int = 100) -> list[dict[str, Any]]:
        cap = max(1, min(int(limit), 500))
        sql = (
            "SELECT * FROM core_groups"
            + ("" if include_archived else " WHERE status != 'archived'")
            + " ORDER BY updated_at DESC, group_id ASC LIMIT ?"
        )
        with self._connect() as conn:
            return [self._format_group(conn, r) for r in conn.execute(sql, (cap,)).fetchall()]

    def get_group(self, group_id: str) -> dict[str, Any] | None:
        gid = str(group_id or "").strip()
        if not gid:
            return None
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM core_groups WHERE group_id = ?", (gid,)).fetchone()
            return self._format_group(conn, row) if row is not None else None

    def create_group(
        self, *, name: str, description: str = "", group_id: str | None = None,
        max_hops: int | None = None, members: Sequence[Mapping[str, Any]] | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        gid = _normalize_id(group_id, GROUP_ID_RE, "group_id", prefix="grp")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("name must be a non-empty string")
        hops, now = _normalize_max_hops(max_hops), time.time()
        with self._connect() as conn:
            if conn.execute("SELECT 1 FROM core_groups WHERE group_id = ?", (gid,)).fetchone():
                raise FileExistsError(f"Group {gid!r} already exists")
            conn.execute(
                "INSERT INTO core_groups VALUES (?, ?, ?, 'active', ?, ?, ?, ?)",
                (gid, name.strip()[:160], str(description or "").strip()[:2000], hops, json.dumps(dict(metadata or {})), now, now),
            )
            for idx, m in enumerate(members or ()):
                self._upsert_member_row(conn, gid, m, now + idx * 1e-4)
            return self._format_group(conn, conn.execute("SELECT * FROM core_groups WHERE group_id = ?", (gid,)).fetchone())

    def update_group(self, group_id: str, patch: Mapping[str, Any]) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM core_groups WHERE group_id = ?", (group_id,)).fetchone()
            if row is None:
                return None
            name = str(patch["name"]).strip()[:160] if "name" in patch else str(row["name"])
            if not name:
                raise ValueError("name must be a non-empty string")
            desc = str(patch.get("description", row["description"]) or "").strip()[:2000]
            status = str(patch.get("status", row["status"])).strip().lower()
            if status not in VALID_GROUP_STATUSES:
                raise ValueError(f"status must be one of {sorted(VALID_GROUP_STATUSES)}")
            hops = _normalize_max_hops(patch["max_hops"]) if "max_hops" in patch else int(row["max_hops"])
            meta = dict(patch["metadata"]) if isinstance(patch.get("metadata"), Mapping) else json.loads(str(row["metadata_json"] or "{}"))
            conn.execute(
                "UPDATE core_groups SET name=?, description=?, status=?, max_hops=?, metadata_json=?, updated_at=? WHERE group_id=?",
                (name, desc, status, hops, json.dumps(meta), time.time(), group_id),
            )
            return self._format_group(conn, conn.execute("SELECT * FROM core_groups WHERE group_id = ?", (group_id,)).fetchone())

    def delete_group(self, group_id: str) -> bool:
        with self._connect() as conn:
            return conn.execute("DELETE FROM core_groups WHERE group_id = ?", (group_id,)).rowcount > 0

    def upsert_member(self, group_id: str, member: Mapping[str, Any]) -> dict[str, Any] | None:
        with self._connect() as conn:
            if not conn.execute("SELECT 1 FROM core_groups WHERE group_id = ?", (group_id,)).fetchone():
                return None
            now = time.time()
            self._upsert_member_row(conn, group_id, member, now)
            conn.execute("UPDATE core_groups SET updated_at = ? WHERE group_id = ?", (now, group_id))
            return self._format_group(conn, conn.execute("SELECT * FROM core_groups WHERE group_id = ?", (group_id,)).fetchone())

    def remove_member(self, group_id: str, member_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            if not conn.execute("SELECT 1 FROM core_groups WHERE group_id = ?", (group_id,)).fetchone():
                return None
            conn.execute("DELETE FROM core_group_members WHERE group_id = ? AND member_id = ?", (group_id, member_id))
            conn.execute("UPDATE core_groups SET updated_at = ? WHERE group_id = ?", (time.time(), group_id))
            return self._format_group(conn, conn.execute("SELECT * FROM core_groups WHERE group_id = ?", (group_id,)).fetchone())

    def list_messages(
        self,
        group_id: str,
        *,
        after_seq: int = 0,
        limit: int = 100,
        requester_member_id: str | None = None,
        since_joined: bool = False,
    ) -> list[dict[str, Any]] | None:
        cap = max(1, min(int(limit), 500))
        with self._connect() as conn:
            if not conn.execute("SELECT 1 FROM core_groups WHERE group_id = ?", (group_id,)).fetchone():
                return None
            min_created_at: float | None = None
            if requester_member_id is not None:
                clean_req = _normalize_id(requester_member_id, MEMBER_ID_RE, "requester_member_id")
                mrow = conn.execute(
                    "SELECT joined_at FROM core_group_members WHERE group_id = ? AND member_id = ?",
                    (group_id, clean_req),
                ).fetchone()
                if mrow is None:
                    raise GroupRelayGuardError(
                        f"Member {clean_req!r} is not a member of group {group_id!r}",
                        code="not_a_member",
                        status=403,
                    )
                if since_joined:
                    min_created_at = float(mrow["joined_at"])
            if min_created_at is not None:
                rows = conn.execute(
                    "SELECT * FROM core_group_messages WHERE group_id = ? AND seq > ? AND created_at >= ? "
                    "ORDER BY seq ASC LIMIT ?",
                    (group_id, max(0, int(after_seq)), min_created_at, cap),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM core_group_messages WHERE group_id = ? AND seq > ? ORDER BY seq ASC LIMIT ?",
                    (group_id, max(0, int(after_seq)), cap),
                ).fetchall()
            return [self._format_message(r) for r in rows]

    def append_message(
        self, group_id: str, *, sender_id: str, content: str, sender_kind: str = "human",
        hop_count: int = 0, relay_chain: Sequence[str] = (), origin_message_id: str = "",
        idempotency_key: str = "", mentions: Sequence[str] | None = None,
        metadata: Mapping[str, Any] | None = None, is_relay: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        """Append a group message with hop-loop, cycle, status, and idempotency guards."""
        if is_relay and metadata is not None:
            if not isinstance(metadata, Mapping):
                raise ValueError("relay metadata must be an object")
            if any(metadata.get(key, False) is not False for key in ("private", "restricted", "internal")):
                raise GroupRelayGuardError(
                    "Private messages cannot be relayed to a group", code="private_relay", status=403,
                )
        clean_sender = _normalize_id(sender_id, MEMBER_ID_RE, "sender_id")
        if not isinstance(content, str) or not content.strip() or len(content) > MAX_CONTENT_LEN:
            raise ValueError(f"content must be a non-empty string up to {MAX_CONTENT_LEN} chars")
        clean_kind = str(sender_kind or "human").strip().lower()
        if clean_kind not in VALID_MEMBER_KINDS:
            raise ValueError(f"sender_kind must be one of {sorted(VALID_MEMBER_KINDS)}")
        if isinstance(hop_count, bool) or not isinstance(hop_count, int) or hop_count < 0:
            raise ValueError("hop_count must be a non-negative integer")
        chain = [str(x).strip() for x in relay_chain if str(x).strip()]
        idemp = str(idempotency_key or "").strip()[:128]
        digest = _payload_digest(clean_sender, content, chain, hop_count)
        with self._connect() as conn:
            grp = conn.execute("SELECT * FROM core_groups WHERE group_id = ?", (group_id,)).fetchone()
            if grp is None:
                raise GroupRelayGuardError(f"Group {group_id!r} not found", code="not_found", status=404)
            if str(grp["status"]) != "active":
                raise GroupRelayGuardError(f"Group {group_id!r} is {grp['status']}", code="group_not_active", status=409)
            grp_meta = json.loads(str(grp["metadata_json"] or "{}"))
            if bool(grp_meta.get("restrict_to_members")) and clean_kind != "human":
                mrow = conn.execute(
                    "SELECT 1 FROM core_group_members WHERE group_id = ? AND member_id = ?",
                    (group_id, clean_sender),
                ).fetchone()
                if mrow is None:
                    raise GroupRelayGuardError(
                        f"Sender {clean_sender!r} is not a member of restricted group {group_id!r}",
                        code="not_a_member",
                        status=403,
                    )
            if idemp:
                ex = conn.execute("SELECT * FROM core_group_messages WHERE group_id=? AND idempotency_key=?", (group_id, idemp)).fetchone()
                if ex is not None:
                    if str(ex["payload_digest"]) != digest:
                        raise GroupRelayGuardError("Idempotency key reused with conflicting payload", code="idempotency_conflict", status=409)
                    return self._format_message(ex), True
            next_hop = hop_count + 1 if is_relay else hop_count
            if next_hop > int(grp["max_hops"]):
                raise GroupRelayGuardError(f"Relay hop limit exceeded ({next_hop} > {grp['max_hops']})", code="hop_limit_exceeded", status=409)
            if is_relay and clean_sender in chain:
                raise GroupRelayGuardError(f"Relay loop detected: {clean_sender!r} already in relay_chain", code="relay_loop_detected", status=409)
            new_chain = [*chain, clean_sender] if (is_relay or chain) else [clean_sender]
            msg_id, now = f"gmsg_{uuid.uuid4().hex[:12]}", time.time()
            conn.execute(
                "INSERT INTO core_group_messages (message_id, group_id, sender_id, sender_kind, content, mentions_json, "
                "hop_count, relay_chain_json, origin_message_id, idempotency_key, payload_digest, metadata_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (msg_id, group_id, clean_sender, clean_kind, content, json.dumps(_extract_mentions(content, list(mentions) if mentions else None)),
                 next_hop, json.dumps(new_chain), str(origin_message_id or msg_id), idemp, digest, json.dumps(dict(metadata or {})), now),
            )
            conn.execute("UPDATE core_groups SET updated_at = ? WHERE group_id = ?", (now, group_id))
            return self._format_message(conn.execute("SELECT * FROM core_group_messages WHERE message_id = ?", (msg_id,)).fetchone()), False

    def toggle_reaction(
        self,
        group_id: str,
        message_id: str,
        *,
        emoji: str,
        actor_id: str,
        actor_name: str = "",
        mode: str = "toggle",
    ) -> dict[str, Any] | None:
        """Add, remove, or toggle an attributed emoji reaction on a group message."""
        clean_emoji = str(emoji or "").strip()[:16]
        clean_actor = str(actor_id or "owner").strip()[:96]
        if not clean_emoji or not clean_actor:
            raise ValueError("emoji and actor_id are required")
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM core_group_messages WHERE group_id = ? AND message_id = ?",
                (group_id, message_id),
            ).fetchone()
            if row is None:
                return None
            meta = json.loads(str(row["metadata_json"] or "{}"))
            reactions = list(meta.get("reactions") or []) if isinstance(meta.get("reactions"), list) else []
            updated: list[dict[str, Any]] = []
            matched = False
            for entry in reactions:
                if not isinstance(entry, Mapping) or str(entry.get("emoji") or "") != clean_emoji:
                    if isinstance(entry, Mapping):
                        updated.append(dict(entry))
                    continue
                matched = True
                actors = [dict(a) for a in (entry.get("actors") or []) if isinstance(a, Mapping)]
                has_actor = any(str(a.get("id") or "") == clean_actor for a in actors)
                if has_actor and mode in ("toggle", "remove"):
                    actors = [a for a in actors if str(a.get("id") or "") != clean_actor]
                elif not has_actor and mode in ("toggle", "add"):
                    actors.append({"id": clean_actor, "name": str(actor_name or clean_actor)[:80]})
                if actors:
                    updated.append({"emoji": clean_emoji, "actors": actors, "count": len(actors)})
            if not matched and mode in ("toggle", "add"):
                updated.append({
                    "emoji": clean_emoji,
                    "actors": [{"id": clean_actor, "name": str(actor_name or clean_actor)[:80]}],
                    "count": 1,
                })
            meta["reactions"] = updated
            conn.execute(
                "UPDATE core_group_messages SET metadata_json = ? WHERE group_id = ? AND message_id = ?",
                (json.dumps(meta), group_id, message_id),
            )
            return self._format_message(
                conn.execute(
                    "SELECT * FROM core_group_messages WHERE group_id = ? AND message_id = ?",
                    (group_id, message_id),
                ).fetchone()
            )


__all__ = [
    "CoreGroupStore",
    "GroupRelayGuardError",
    "is_group_estop_active",
]
