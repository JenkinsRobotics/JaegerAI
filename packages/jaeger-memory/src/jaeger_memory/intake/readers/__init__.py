"""Read-only source readers for knowledge intake."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .ai_chats import AIChatReader, ScheduledChatReader
from .base import (
    SQLITE_SIDECARS,
    Batch,
    Cursor,
    IntakeReaderError,
    Item,
    PermissionDenied,
    PollReport,
    RawItem,
    Reader,
    ReaderError,
    ReaderState,
    ReadOnlyViolation,
    ScanResult,
    SourceReader,
    SourceUnavailable,
    SQLiteSnapshot,
    Stats,
    assert_readonly_mode,
    connect_readonly,
    copy_with_wal,
    file_digest,
    make_item,
    open_readonly,
    open_readonly_fd,
    probe_path,
    read_bytes_readonly,
    read_item_files,
    snapshot_sqlite_source,
    source_digest,
    source_snapshot,
)
from .calendar import CalendarReader
from .cloud import CLOUD_SOURCE_ROOTS, CloudReader, expand_cloud_roots
from .desktop_code import DesktopCodeReader
from .files import (
    FileExtraction,
    FileReader,
    extract_file,
    file_item,
    is_placeholder,
    is_secret_name,
)
from .mail import MailReader
from .messages import MessagesReader
from .nas import NAS_SOURCES, NasReader
from .notes import NotesReader
from .reminders import RemindersReader


class ScheduledTreeReader:
    def __init__(self, scanner: Any):
        source = getattr(scanner, "source", None)
        if not isinstance(source, str) or not source.strip():
            raise ValueError("Invalid scanner source")
        self._scanner = scanner
        self._source = source

    @property
    def source(self) -> str:
        return self._source

    def probe(self) -> str:
        try:
            if self._scanner.source != self.source:
                return "unavailable"
            return "ok" if self._scanner.available() else "unavailable"
        except PermissionError:
            return "needs_permission"
        except (SourceUnavailable, OSError):
            return "unavailable"

    def init_cursor(self, lane: str) -> dict:
        return {}

    def read(
        self, *, cursor: Any = None, lane: str = "live", limit: int = 200
    ) -> Batch:
        from copy import deepcopy

        from ..redact import content_hash, redact

        if type(limit) is not int or limit < 1:
            raise ValueError("limit must be a positive integer")
        if cursor is not None and not isinstance(cursor, dict):
            raise ValueError("Invalid cursor")

        def failure(status: str, note: str) -> Batch:
            return Batch(
                source=self.source,
                items=[],
                next_cursor=cursor,
                has_more=False,
                status=status,
                note=note,
            )

        status = self.probe()
        if status != "ok":
            return failure(status, "Source not accessible")

        try:
            checkpoint = self.init_cursor(lane) if cursor is None else deepcopy(cursor)
            result = self._scanner.scan(checkpoint, limit=limit)

            if (
                self._scanner.source != self.source
                or result.source != self.source
                or not isinstance(result.items, list)
                or len(result.items) > limit
                or not isinstance(result.cursor, dict)
                or not isinstance(result.complete, bool)
            ):
                return failure("unavailable", "Invalid scan result")

            items = []
            for item in result.items:
                if (
                    not isinstance(item, dict)
                    or item.get("source") != self.source
                    or not isinstance(item.get("text"), str)
                ):
                    return failure("unavailable", "Invalid source item")
                text = redact(item["text"])
                items.append({**item, "lane": lane, "text": text, "content_hash": content_hash(text)})

            return Batch(
                source=self.source,
                items=items,
                next_cursor=deepcopy(result.cursor),
                has_more=not result.complete,
                status="ok",
            )
        except PermissionError:
            return failure("needs_permission", "Source permission required")
        except (SourceUnavailable, OSError):
            return failure("unavailable", "Source unavailable")
        except (TypeError, ValueError, KeyError):
            return failure("unavailable", "Source processing failed")


def default_readers() -> dict[str, Reader]:
    """Every built-in local reader with its standard macOS source path."""
    readers: dict[str, Reader] = {
        "mail": MailReader(),
        "messages": MessagesReader(),
        "calendar": CalendarReader(),
        "notes": NotesReader(),
        "reminders": RemindersReader(),
        "documents": FileReader(source="documents"),
        "desktop": FileReader(source="desktop"),
        "downloads": FileReader(source="downloads"),
    }

    # Explicit local roots only. Do not discover mounts or enumerate private
    # directories when constructing a disabled source.
    for source in (*NAS_SOURCES, *CLOUD_SOURCE_ROOTS):
        root = Path(os.environ.get(f"JAEGER_INTAKE_{source.upper()}_ROOT", ""))
        if root.is_absolute():
            scanner = NasReader(source, root) if source in NAS_SOURCES else CloudReader(source, [root])
            readers[source] = ScheduledTreeReader(scanner)
    archive = Path(os.environ.get("JAEGER_INTAKE_CHAT_ROOT", ""))
    tool = os.environ.get("JAEGER_INTAKE_CHAT_TOOL", "")
    if archive.is_absolute() and tool in AIChatReader.SOURCES:
        readers["ai_chats"] = ScheduledChatReader(archive, tool)
    return readers


__all__ = [
    "CLOUD_SOURCE_ROOTS",
    "NAS_SOURCES",
    "SQLITE_SIDECARS",
    "AIChatReader",
    "Batch",
    "CalendarReader",
    "CloudReader",
    "Cursor",
    "DesktopCodeReader",
    "FileExtraction",
    "FileReader",
    "IntakeReaderError",
    "Item",
    "MailReader",
    "MessagesReader",
    "NasReader",
    "NotesReader",
    "PermissionDenied",
    "PollReport",
    "RawItem",
    "ReadOnlyViolation",
    "Reader",
    "ReaderError",
    "ReaderState",
    "RemindersReader",
    "SQLiteSnapshot",
    "ScanResult",
    "ScheduledTreeReader",
    "SourceReader",
    "SourceUnavailable",
    "Stats",
    "assert_readonly_mode",
    "connect_readonly",
    "copy_with_wal",
    "default_readers",
    "expand_cloud_roots",
    "extract_file",
    "file_digest",
    "file_item",
    "is_placeholder",
    "is_secret_name",
    "make_item",
    "open_readonly",
    "open_readonly_fd",
    "probe_path",
    "read_bytes_readonly",
    "read_item_files",
    "snapshot_sqlite_source",
    "source_digest",
    "source_snapshot",
]
