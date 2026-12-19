"""Shared shapes for the AI-chat readers: tool-native chats, the scan cursor, and the mapping builder."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

from .base import ROLES, Stats, file_stamp, stamp

NODE = re.compile(r"[A-Za-z0-9_-]{1,120}")


@dataclass
class Record:
    """One message in a tool-native transcript; ``at`` is the native timestamp (epoch s/ms or ISO text)."""

    id: str | None
    parent: str | None
    role: str
    at: Any
    text: str


@dataclass
class RawChat:
    external_id: str
    title: str = ""
    created: Any = None
    updated: Any = None
    records: list[Record] = field(default_factory=list)
    link: str = ""
    path: Path | None = None
    kind: str = "transcript"
    extra: dict = field(default_factory=dict)


@dataclass
class ScanResult:
    items: list
    cursor: dict
    stats: Stats
    source: str


class ScanContext:
    """One scan's read-only state: home root, error counters and the incremental cursor."""

    def __init__(self, home: Path, stats: Stats, cursor: dict | None) -> None:
        self.home = home
        self.stats = stats
        self.cursor = dict(cursor or {})
        self.fresh: dict[str, list] = {}

    def rel(self, path: Path) -> str:
        try:
            return path.relative_to(self.home).as_posix()
        except ValueError:
            return path.as_posix()

    def use(self, path: Path) -> bool:
        """True when the file is new or changed since the cursor; always records its fresh stamp."""
        key = self.rel(path)
        mark = file_stamp(path)
        if mark is None:
            self.stats.skipped("unreadable")
            return False
        self.fresh[key] = mark
        if self.cursor.get(key) == mark:
            self.stats["unchanged_files"] += 1
            return False
        return True

    def use_db(self, path: Path) -> bool:
        """Like ``use`` for a SQLite store: the db file and its -wal sidecar are stamped together."""
        key = self.rel(path)
        mark = file_stamp(path)
        if mark is None:
            self.stats.skipped("unreadable")
            return False
        wal = path.with_name(path.name + "-wal")
        mark += file_stamp(wal) or [0, 0]
        self.fresh[key] = mark
        if self.cursor.get(key) == mark:
            self.stats["unchanged_files"] += 1
            return False
        return True


@dataclass(frozen=True)
class ChatSource:
    name: str
    evidence: str
    read: Callable[[ScanContext], Iterator[RawChat]]

    @property
    def item_source(self) -> str:
        return f"ai_{self.name}"


def build_mapping(raw: RawChat) -> dict | None:
    """ChatGPT-export ``mapping`` shape (what the Gateway normalizer consumes) or None when empty.

    Mirrors scripts/collect_local_ai_history.py: roles are normalized, tool/meta rows without text are
    dropped, nodes keep their native ids, and an untitled chat falls back to its first user line.
    """
    mapping: dict[str, dict] = {}
    aliases: dict[str, str | None] = {}
    parent: str | None = None
    first = last = None
    for record in raw.records:
        if record.parent is not None:
            parent = aliases.get(record.parent)
        role = ROLES.get(record.role.lower()) if isinstance(record.role, str) else None
        if role is None or not record.text.strip():
            if isinstance(record.id, str) and NODE.fullmatch(record.id):
                aliases[record.id] = parent
            continue
        when = stamp(record.at)
        if when is not None:
            first = min(first or when, when)
            last = max(last or when, when)
        node = record.id if isinstance(record.id, str) and NODE.fullmatch(record.id) else str(len(mapping) + 1)
        if node in mapping:
            continue
        mapping[node] = {"parent": parent, "children": [], "message": {
            "author": {"role": role}, "create_time": when, "content": {"parts": [record.text]}}}
        if parent is not None:
            mapping[parent]["children"].append(node)
        if isinstance(record.id, str):
            aliases[record.id] = node
        parent = node
    if not mapping:
        return None
    title = raw.title.strip()[:180] if isinstance(raw.title, str) else ""
    if not title:
        title = next((m["message"]["content"]["parts"][0].strip().split("\n", 1)[0][:120] for m in mapping.values()
                       if m["message"]["author"]["role"] == "user"), f"conversation {raw.external_id[:40]}")
    return {"id": raw.external_id, "title": title, "create_time": stamp(raw.created) or first,
            "update_time": stamp(raw.updated) or last, "current_node": next(reversed(mapping)), "mapping": mapping}


@dataclass(frozen=True)
class NormalizedChat:
    """Pure normalized conversation produced from a ChatGPT-export ``mapping`` dict."""

    title: str
    created: float | None
    updated: float | None
    messages: tuple[tuple[str, str | None, str, float | None, str, int], ...]


def normalize_chat_mapping(chat: dict) -> NormalizedChat:
    """Normalize a ChatGPT-export ``mapping`` dict without depending on ``jaeger_gateway``."""
    if not isinstance(chat, dict) or not isinstance(chat.get("mapping"), dict):
        raise ValueError("A conversation has no valid message tree.")
    mapping: dict[str, Any] = chat["mapping"]
    current = chat.get("current_node")
    current = current if isinstance(current, str) else None
    active: set[str] = set()
    cursor = current
    while cursor in mapping and cursor not in active:
        active.add(cursor)
        node = mapping[cursor]
        cursor = node.get("parent") if isinstance(node, dict) else None
        if not isinstance(cursor, str):
            break
    messages: list[tuple[str, str | None, str, float | None, str, int]] = []
    for node_id, node in mapping.items():
        if not isinstance(node, dict):
            raise ValueError("Invalid conversation tree node.")
        msg = node.get("message")
        if not isinstance(msg, dict):
            continue
        author = msg.get("author")
        role = str(author.get("role") or "").strip().lower() if isinstance(author, dict) else ""
        content = msg.get("content")
        parts = content.get("parts") if isinstance(content, dict) else None
        text = "\n".join(str(part) for part in parts if isinstance(part, str) and part).strip() if isinstance(parts, list) else ""
        if not role or not text:
            continue
        parent = node.get("parent") if isinstance(node.get("parent"), str) else None
        create_time = stamp(msg.get("create_time"))
        messages.append((str(node_id), parent, role, create_time, text, 1 if node_id in active else 0))
    title = str(chat.get("title") or "").strip() or str(chat.get("id") or "conversation")
    return NormalizedChat(
        title=title,
        created=stamp(chat.get("create_time")),
        updated=stamp(chat.get("update_time")),
        messages=tuple(messages),
    )


def default_normalizer() -> Callable[[dict], Any]:
    """Return the pure in-package conversation normalizer (callers may still inject a custom normalizer)."""
    return normalize_chat_mapping


__all__ = [
    "ChatSource",
    "NormalizedChat",
    "RawChat",
    "Record",
    "ScanContext",
    "ScanResult",
    "build_mapping",
    "default_normalizer",
    "normalize_chat_mapping",
]
