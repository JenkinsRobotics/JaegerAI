"""KI-4: old local AI chat histories, read-only, normalized once, cited back to the original chat.

Every tool adapter yields a ``RawChat`` in the tool's own shape (``ai_chat_tools``: file stores,
``ai_chat_dbs``: SQLite stores). ``build_mapping`` turns it into the ChatGPT-export ``mapping``
shape and the Gateway's existing normalizer (``jaeger_gateway.conversation_archive.ChatGPTZip.normalize``)
produces the canonical conversation: title, created/updated timestamps and the ordered message graph.
Nothing here writes to a source, opens a credential file, or talks to a network; one bad file is
counted on ``Stats`` and skipped, never fatal.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Callable

from ..redact import redact
from .ai_chat_dbs import DB_TOOLS
from .ai_chat_model import ChatSource, RawChat, ScanContext, ScanResult, build_mapping, default_normalizer
from .ai_chat_tools import FILE_TOOLS
from .base import Item, Stats, file_link, stamp, valid_source_id

MAX_TEXT = 512 * 1024


class AIChatReader:
    """Reads one AI tool's local history into intake items. Sources: ``ai_<tool>`` for each registry key."""

    SOURCES: dict[str, ChatSource] = {
        **{name: ChatSource(name, evidence, read) for name, evidence, read in FILE_TOOLS},
        **{name: ChatSource(name, evidence, read) for name, evidence, read in DB_TOOLS},
    }

    def __init__(self, home: Path, *, normalizer: Callable[[dict], Any] | None = None,
                 redactor: Callable[[str], str] = redact) -> None:
        self.home = Path(home)
        self.normalize = normalizer
        self.redact = redactor

    def item(self, tool: str, raw: RawChat, *, lane: str = "backfill") -> Item | None:
        chat = build_mapping(raw)
        extra: dict[str, Any] = {"tool": tool, "kind": raw.kind, **raw.extra}
        if chat is None:
            title, text, created = raw.title or raw.external_id, "", stamp(raw.created)
        else:
            if self.normalize is None:
                self.normalize = default_normalizer()
            conv = self.normalize(chat)
            text = "\n".join(f"{role}: {body}" for _, _, role, _, body, _ in conv.messages if body)
            if len(text) > MAX_TEXT:
                text = text[:MAX_TEXT] + "\n[truncated]"
            title, created = conv.title, conv.created or conv.updated
            extra.update({"updated": conv.updated, "messages": len(conv.messages),
                          "active": sum(m[5] for m in conv.messages)})
        if raw.path is not None:
            extra["path"] = str(raw.path)
        link = raw.link or (file_link(raw.path, raw.external_id) if raw.path is not None else "")
        return Item(source=f"ai_{tool}", source_id=raw.external_id, title=self.redact(title)[:1000],
                    text=self.redact(text), ts=created or stamp(raw.extra.get("mtime")), thread_id=raw.external_id,
                    link=link, lane=lane, extra=extra)

    def scan(self, tool: str, cursor: dict | None = None) -> ScanResult:
        """Parse a tool's stores into items; the same conversation id twice keeps the fuller copy."""
        source = self.SOURCES[tool]
        stats = Stats()
        ctx = ScanContext(self.home, stats, cursor)
        chats: dict[str, RawChat] = {}
        for raw in source.read(ctx):
            if valid_source_id(raw.external_id) is None:
                stats.skipped("invalid_ids")
                continue
            prior = chats.get(raw.external_id)
            if prior is not None and len(prior.records) >= len(raw.records):
                stats["duplicates"] += 1
                continue
            chats[raw.external_id] = raw
        items = [item for item in (self.item(tool, raw) for raw in chats.values()) if item is not None]
        return ScanResult(items=items, cursor=ctx.fresh, stats=stats, source=source.item_source)

    def ingest(self, store, tool: str, *, lane: str = "backfill") -> dict:
        """Scan one tool, commit the batch, then advance its watermark; a source error never raises."""
        source = self.SOURCES[tool]
        try:
            result = self.scan(tool, store.watermark(source.item_source))
        except (OSError, ValueError, sqlite3.Error, KeyError) as err:
            message = f"{type(err).__name__}: {err}"[:500]
            store.set_source(source.item_source, status="error", error=message)
            return {"source": source.item_source, "status": "error", "error": message, "conversations": 0}
        counts = store.upsert(result.items, lane=lane)
        store.set_watermark(source.item_source, result.cursor)
        store.set_source(source.item_source, status="ok", error=None)
        return {"source": source.item_source, "status": "ok", "conversations": len(result.items),
                "evidence": source.evidence, **counts, "stats": dict(result.stats)}


__all__ = ["AIChatReader", "ChatSource", "RawChat", "ScanContext", "ScanResult", "build_mapping"]
