"""Read-only source readers for knowledge intake."""

from __future__ import annotations

from .ai_chats import AIChatReader
from .base import (
    SQLITE_SIDECARS,
    Batch,
    Cursor,
    IntakeReaderError,
    Item,
    PermissionDenied,
    PollReport,
    RawItem,
    ReadOnlyViolation,
    Reader,
    ReaderError,
    ReaderState,
    SQLiteSnapshot,
    ScanResult,
    SourceReader,
    SourceUnavailable,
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


def default_readers() -> dict[str, Reader]:
    """Every built-in local reader with its standard macOS source path."""
    return {
        "mail": MailReader(),
        "messages": MessagesReader(),
        "calendar": CalendarReader(),
        "notes": NotesReader(),
        "reminders": RemindersReader(),
        "documents": FileReader(source="documents"),
        "desktop": FileReader(source="desktop"),
        "downloads": FileReader(source="downloads"),
    }


__all__ = [
    "AIChatReader",
    "Batch",
    "CLOUD_SOURCE_ROOTS",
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
    "NAS_SOURCES",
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
    "SQLITE_SIDECARS",
    "SQLiteSnapshot",
    "ScanResult",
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
