"""Read-only incremental reader contract and primitives for knowledge intake.

Unified across KI-0 (SourceReader / SQLiteSnapshot / PollReport), KI-2 (Batch / Reader /
copy_with_wal / make_item), KI-3b (ScanResult / TreeScan / scan_tree), and KI-4
(Stats / Item / open_sqlite_readonly / walk_files).
"""

from __future__ import annotations

import abc
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
from bisect import bisect_right
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Protocol, Sequence
from urllib.parse import quote

from ..redact import content_hash
from ..store import CURSOR_KINDS, CommitResult, IntakeStore, SOURCE_STATUSES

READ_ONLY_FLAGS: int = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
from ._scan import (
    CREDENTIAL_NAMES,
    MAX_FILE_BYTES,
    MAX_ITEM_TEXT,
    MAX_LINE_BYTES,
    MAX_TEXT_BYTES,
    ROLES,
    Item,
    ScanResult,
    Stats,
    TreeScan,
    _CREDENTIAL_PATTERNS,
    _NUMERIC_TEXT,
    _SOURCE_ID,
    _looks_dataless,
    file_stamp,
    is_credential_name,
    iter_json_lines,
    permitted,
    read_bytes,
    read_json,
    scan_tree,
    stamp,
    text_of,
    valid_source_id,
    walk_files,
)

DIR_FLAGS: int = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
WRITE_MODE_CHARS = frozenset("wax+")
SQLITE_SIDECARS = ("-wal", "-shm")
_SOURCE_SUFFIXES = ("", *SQLITE_SIDECARS)
JUNK_FILE_NAMES: frozenset[str] = frozenset({".DS_Store", "Thumbs.db", "desktop.ini"})



class ReaderError(RuntimeError):
    """Base class for reader contract violations and source problems."""


class IntakeReaderError(ReaderError):
    """Base class for reader failures that are not a missing source."""


class ReadOnlyViolation(ReaderError):
    """A write mode, write flag or mutating SQLite handle was requested on a source."""


class PermissionDenied(ReaderError, PermissionError):
    """The source exists but this process may not read it (macOS TCC, ACL, mode bits)."""


class SourceUnavailable(IntakeReaderError, FileNotFoundError):
    """The source is missing, empty, unmounted, or not readable."""

    def __init__(self, reason: str = "", *, permission: bool = False) -> None:
        self.reason = reason or "source unavailable"
        self.permission = bool(permission)
        super().__init__(self.reason)


class ReaderState(str, Enum):
    """Outcome of a probe or poll. Only ``OK`` ever touches source bytes."""

    OK = "ok"
    NEEDS_PERMISSION = "needs_permission"
    UNAVAILABLE = "unavailable"
    DISABLED = "disabled"


def assert_readonly_mode(mode: str) -> str:
    """Reject any ``open()`` mode string that could write. Returns the mode when safe."""
    if not isinstance(mode, str) or not mode:
        raise ReadOnlyViolation("a read mode is required to open a source")
    bad = sorted(set(mode) & WRITE_MODE_CHARS)
    if bad:
        raise ReadOnlyViolation(f"write-capable mode {mode!r} rejected for a source")
    return mode


def open_readonly_fd(path: str | os.PathLike[str]) -> int:
    """Open a file read-only without following symlinks, returning the raw integer fd."""
    return os.open(str(path), READ_ONLY_FLAGS)


def open_readonly(path: str | os.PathLike[str], *, mode: str = "rb") -> io.BufferedIOBase:
    """Open a source file with ``O_RDONLY | O_NOFOLLOW | O_CLOEXEC``; returned handle cannot write."""
    assert_readonly_mode(mode)
    target = Path(path)
    try:
        fd = os.open(str(target), READ_ONLY_FLAGS)
    except FileNotFoundError as exc:
        raise SourceUnavailable(f"source file is missing: {target}") from exc
    except PermissionError as exc:
        raise PermissionDenied(f"source file is not readable: {target}") from exc
    try:
        handle = os.fdopen(fd, mode)
    except BaseException:
        os.close(fd)
        raise
    return handle


def read_bytes_readonly(path: Path | str) -> bytes:
    """Read a whole file through a read-only, no-follow descriptor."""
    fd = open_readonly_fd(path)
    try:
        chunks: list[bytes] = []
        while True:
            chunk = os.read(fd, 1 << 20)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def connect_readonly(
    path: str | os.PathLike[str],
    *,
    immutable: bool | None = None,
    _private_snapshot: bool = False,
) -> sqlite3.Connection:
    """Open a SQLite database read-only and return a handle that rejects every write."""
    target = Path(path)
    if not target.is_file():
        raise SourceUnavailable(f"source database is missing: {target}")
    if not os.access(target, os.R_OK):
        raise PermissionDenied(f"source database is not readable: {target}")
    if _private_snapshot:
        conn = sqlite3.connect(target, timeout=30.0, check_same_thread=False)
    else:
        if immutable is None:
            is_temp_copy = any(
                part.startswith(("intake-ro-", "jaeger-intake-snapshot-")) for part in target.parts
            )
            use_immutable = not is_temp_copy
        else:
            use_immutable = bool(immutable)
        uri = f"file:{quote(str(target))}?mode=ro"
        if use_immutable:
            uri += "&immutable=1"
        conn = sqlite3.connect(uri, uri=True, timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA query_only=ON")
    except sqlite3.Error as exc:
        conn.close()
        raise ReadOnlyViolation(f"could not pin {target} to read-only mode: {exc}") from exc
    return conn


class SQLiteSnapshot:
    """A private copy of a SQLite source and its sidecars, opened with ``mode=ro``."""

    def __init__(self, path: Path, tmpdir: Path) -> None:
        self.path = path
        self.tmpdir = tmpdir

    def connect_readonly(self) -> sqlite3.Connection:
        return connect_readonly(self.path, immutable=False)

    def cleanup(self) -> None:
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def __enter__(self) -> "SQLiteSnapshot":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.cleanup()


def snapshot_sqlite_source(source: str | os.PathLike[str]) -> SQLiteSnapshot:
    """Copy ``<db>``, ``<db>-wal`` and ``<db>-shm`` into a fresh private temp directory."""
    src = Path(source)
    if not src.is_file():
        raise SourceUnavailable(f"source database is missing: {src}")
    if not os.access(src, os.R_OK):
        raise PermissionDenied(f"source database is not readable: {src}")
    tmpdir = Path(tempfile.mkdtemp(prefix="jaeger-intake-snapshot-"))
    try:
        for suffix in _SOURCE_SUFFIXES:
            sidecar = src.with_name(src.name + suffix)
            if sidecar.exists():
                _copy_into_snapshot(sidecar, tmpdir / sidecar.name)
    except BaseException:
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise
    return SQLiteSnapshot(tmpdir / src.name, tmpdir)


def _copy_into_snapshot(src: Path, dst: Path) -> None:
    """The single sanctioned write in this package: ``dst`` lives in the private snapshot dir."""
    with open_readonly(src) as handle, dst.open("wb") as out:
        shutil.copyfileobj(handle, out)


def copy_with_wal(path: Path | str, dest_dir: Path | str | None = None) -> tuple[Path, contextlib.ExitStack]:
    """Copy ``db`` (+ ``-wal``/``-shm``) into a private temp dir (KI-2 helper)."""
    src = Path(path)
    if not src.exists():
        raise SourceUnavailable(f"missing database {src.name}")
    stack = contextlib.ExitStack()
    if dest_dir is None:
        tmp = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="intake-ro-")))
    else:
        tmp = Path(dest_dir)
        tmp.mkdir(parents=True, exist_ok=True)
    dest = tmp / src.name
    shutil.copy2(src, dest)
    for suffix in ("-wal", "-shm"):
        side = Path(str(src) + suffix)
        if side.exists():
            shutil.copy2(side, tmp / (src.name + suffix))
    return dest, stack


@contextmanager
def open_sqlite_readonly(path: Path) -> Iterator[sqlite3.Connection]:
    """Open a foreign app SQLite store read-only without creating -wal/-shm beside it (KI-4)."""
    target = Path(path)
    wal = target.with_name(target.name + "-wal")
    if wal.exists():
        with snapshot_sqlite_source(target) as snap:
            conn = connect_readonly(snap.path, _private_snapshot=True)
            try:
                yield conn
            finally:
                conn.close()
        return
    try:
        conn = connect_readonly(target)
    except (sqlite3.Error, ReaderError, OSError):
        with snapshot_sqlite_source(target) as snap:
            conn = connect_readonly(snap.path, _private_snapshot=True)
            try:
                yield conn
            finally:
                conn.close()
        return
    try:
        yield conn
    finally:
        conn.close()


def probe_path(root: str | os.PathLike[str]) -> ReaderState:
    """Default availability probe: missing -> unavailable, unreadable -> needs_permission."""
    target = Path(root)
    try:
        if not target.exists():
            return ReaderState.UNAVAILABLE
        st = target.stat()
    except PermissionError:
        return ReaderState.NEEDS_PERMISSION
    except OSError:
        return ReaderState.UNAVAILABLE
    try:
        readable = os.access(target, os.R_OK)
    except OSError:
        readable = False
    if not readable:
        return ReaderState.NEEDS_PERMISSION
    if target.is_dir():
        try:
            with os.scandir(target) as it:
                first = next(iter(it), None)
        except PermissionError:
            return ReaderState.NEEDS_PERMISSION
        except OSError:
            return ReaderState.UNAVAILABLE
        return ReaderState.OK if first is not None else ReaderState.UNAVAILABLE
    if not os.path.isfile(target) or st.st_size == 0:
        return ReaderState.UNAVAILABLE
    return ReaderState.OK


def file_digest(path: str | os.PathLike[str]) -> str:
    """sha256 of a source file bytes (fixture tests use it to prove nothing changed)."""
    digest = hashlib.sha256()
    with open_readonly(path) as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def lstat_entry(path: Path) -> os.stat_result:
    """``lstat`` a walk entry (never follows symlinks, never triggers a download)."""
    return os.lstat(str(path))


def file_link(path: Path, anchor: str = "") -> str:
    """Citation link back to the original on-disk file (``file://`` URL, optional anchor)."""
    try:
        uri = Path(path).absolute().as_uri()
    except ValueError:  # pragma: no cover - defensive
        uri = str(path)
    return f"{uri}#{anchor}" if anchor else uri


def is_junk_name(name: str) -> bool:
    """Finder/Windows metadata and AppleDouble sidecars carry no knowledge."""
    return name in JUNK_FILE_NAMES or name.startswith("._")


def _join_rel(dir_rel: str, name: str) -> str:
    return name if dir_rel == "." else f"{dir_rel}/{name}"


def source_snapshot(paths: Sequence[Path | str]) -> dict[str, tuple[int, int, int]]:
    """Read-only fingerprint (size, mtime_ns, mode) used to prove sources are untouched."""
    out: dict[str, tuple[int, int, int]] = {}
    for raw in paths:
        p = Path(raw)
        for candidate in (p, Path(str(p) + "-wal"), Path(str(p) + "-shm")):
            try:
                st = candidate.stat()
            except OSError:  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
                continue
            out[str(candidate)] = (st.st_size, st.st_mtime_ns, int(st.st_mode))
    return out


#: Sorted directory walk that never follows symlinks (no loops, no reads redirected
#: outside the source tree) and yields regular files only.
def walk_regular_files(root: Path) -> Iterator[Path]:
    pending = [root]
    while pending:
        directory = pending.pop()
        with os.scandir(directory) as entries:
            children = sorted(entries, key=lambda e: e.name)
        for entry in children:
            path = Path(entry.path)
            if entry.is_symlink():
                continue
            if entry.is_dir(follow_symlinks=False):
                pending.append(path)
            elif entry.is_file(follow_symlinks=False):
                yield path


def source_digest(root: str | os.PathLike[str]) -> str:
    """sha256 over a source tree: relative paths, sizes and file bytes, sorted."""
    base = Path(root)
    digest = hashlib.sha256()
    if base.is_file():
        return file_digest(base)
    for path in sorted(walk_regular_files(base)):
        rel = path.relative_to(base).as_posix()
        digest.update(rel.encode("utf-8"))
        digest.update(str(path.stat().st_size).encode("ascii"))
        with open_readonly(path) as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                digest.update(chunk)
    return digest.hexdigest()


def _check_regular(path: Path) -> None:
    """Refuse device/fifo/socket nodes: a reader only ever touches regular files."""
    mode = path.lstat().st_mode
    if stat.S_ISLNK(mode):
        raise SourceUnavailable(f"source is a symlink, not read: {path}")
    if not stat.S_ISREG(mode):
        raise SourceUnavailable(f"source is not a regular file: {path}")


@dataclass(frozen=True)
class Cursor:
    """A source cursor. ``kind`` is ``live`` or ``backfill``; ``value`` is opaque per reader."""

    kind: str
    value: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in CURSOR_KINDS:
            raise ValueError(f"cursor kind must be one of {CURSOR_KINDS}, got {self.kind!r}")


@dataclass(frozen=True)
class RawItem:
    """One item read from a source, before masking (the store masks on commit).

    Field names are the spec §4.1 item columns: ``source_id`` is the *native* id
    (message-id, ROWID+guid, path + content hash, conversation id).
    """

    source_id: str
    kind: str = "item"
    text: str = ""
    title: str | None = None
    ts: float | None = None
    thread_id: str | None = None
    people: list[Mapping[str, Any]] = field(default_factory=list)
    attachments: list[Mapping[str, Any]] = field(default_factory=list)
    link: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)

    def as_item(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "kind": self.kind,
            "text": self.text,
            "title": self.title,
            "ts": self.ts,
            "thread_id": self.thread_id,
            "people": [dict(p) for p in self.people],
            "attachments": [dict(a) for a in self.attachments],
            "link": self.link,
            "payload": dict(self.payload),
        }


@dataclass(frozen=True)
class PollReport:
    """What one poll did. ``state`` is the reader contract state, never an exception."""

    state: ReaderState
    cursor_kind: str
    added: int = 0
    duplicates: int = 0
    cursor: str | None = None
    reason: str | None = None

    @property
    def ok(self) -> bool:
        return self.state is ReaderState.OK


class SourceReader(abc.ABC):
    """Read-only incremental reader over one source.

    Subclasses implement :meth:`probe` (is the source readable?) and :meth:`iter_new`
    (yield items newer than ``cursor``). They must open bytes through
    :func:`open_readonly` / :func:`connect_readonly` / :func:`snapshot_sqlite_source`;
    the contract tests assert that no reader in this package opens a source any other way.
    """

    kind: str = "source"

    def __init__(self, source_id: str, root: str | os.PathLike[str]) -> None:
        if ":" not in source_id:
            raise ValueError("source_id must look like '<kind>:<account>'")
        self.source_id = source_id
        self.root = Path(root)

    # ------------------------------------------------------------------ contract
    def probe(self) -> ReaderState:
        """Default probe: path presence + readability. Subclasses may refine (TCC, schema)."""
        return probe_path(self.root)

    @abc.abstractmethod
    def iter_new(self, cursor: Cursor, *, limit: int) -> Iterator[RawItem]:
        """Yield items newer than ``cursor`` (at most ``limit``), oldest first."""
        raise NotImplementedError

    def live_cursor(self) -> Cursor:
        """Cursor for the fast poll of new items (independent of backfill progress)."""
        return Cursor("live")

    def backfill_cursor(self) -> Cursor:
        """Cursor for the throttled historical sweep (independent of the live poll)."""
        return Cursor("backfill")

    def next_cursor(self, cursor: Cursor, items: Sequence[RawItem]) -> str | None:
        """Cursor to persist after a successful batch; default is the last item's id."""
        if not items:
            return cursor.value
        return str(items[-1].source_id)

    def poll(
        self,
        store: IntakeStore,
        *,
        cursor_kind: str = "live",
        limit: int = 200,
    ) -> PollReport:
        """Read at most ``limit`` new items and commit them, advancing the watermark.

        Order matters: probe → read → ``commit_items`` (single transaction). A source that
        is switched off, unreadable or missing returns early with its state, records that
        state on ``sources.status`` and leaves the watermark untouched, so a permission
        grant or a retry replays the same window.

        A readable source with nothing new is a success, not a failure: the empty batch
        commits nothing, the report is ``OK`` with ``added=0``, and a watermark that was
        still unset (first poll of an empty-but-present store) stays unset. Only a
        switched-off, unreadable or failing source ever records ``unavailable``.
        """
        if cursor_kind not in CURSOR_KINDS:
            raise ValueError(f"cursor_kind must be one of {CURSOR_KINDS}, got {cursor_kind!r}")
        if not store.is_enabled(self.source_id):
            return PollReport(ReaderState.DISABLED, cursor_kind, reason="source switch is off")
        state = self.probe()
        if state is not ReaderState.OK:
            reason = f"probe: {state.value}"
            _record_state(store, self.source_id, state.value, reason)
            return PollReport(state, cursor_kind, reason=reason)
        current = Cursor(cursor_kind, store.watermark(self.source_id, cursor_kind))
        try:
            items = list(self.iter_new(current, limit=max(1, int(limit))))
            result: CommitResult = store.commit_items(
                self.source_id, cursor_kind, self.next_cursor(current, items), (i.as_item() for i in items)
            )
        except Exception as exc:  # noqa: BLE001 - surfaced as state, never a partial commit  # health: allow JH003 -- boundary handler returns structured error without crashing caller
            reason = f"read or commit failed: {exc}"
            _record_state(store, self.source_id, ReaderState.UNAVAILABLE.value, reason)
            return PollReport(ReaderState.UNAVAILABLE, cursor_kind, reason=reason)
        _record_state(store, self.source_id, ReaderState.OK.value, None)
        return PollReport(
            ReaderState.OK,
            cursor_kind,
            added=result.added,
            duplicates=result.duplicates,
            cursor=result.cursor,
        )

    # ------------------------------------------------------------------ helpers
    def open_readonly(self, path: str | os.PathLike[str], *, mode: str = "rb") -> io.BufferedIOBase:
        """Bound read-only opener: subclasses never call ``open()`` on a source directly."""
        return open_readonly(path, mode=mode)

    def connect_readonly(self, path: str | os.PathLike[str]) -> sqlite3.Connection:
        """Bound read-only SQLite opener for stores without live sidecars."""
        return connect_readonly(path)

    def snapshot_sqlite_source(self, path: str | os.PathLike[str] | None = None) -> SQLiteSnapshot:
        """Bound WAL-safe opener for ``chat.db``-style stores that may be mid-WAL."""
        return snapshot_sqlite_source(self.root if path is None else path)

    def iter_files(self, *, suffix: str = "") -> Iterator[Path]:
        """Yield regular files under ``root`` in stable name order (read-only scan).

        Symlinks are never followed (no loops, no reads redirected outside the source).
        """
        if not self.root.exists():
            raise SourceUnavailable(f"source directory is missing: {self.root}")
        for path in walk_regular_files(self.root):
            if suffix and not path.name.endswith(suffix):
                continue
            _check_regular(path)
            yield path

    def describe(self) -> dict[str, Any]:
        """Diagnostics for the Gateway: no source content, only identifiers and state."""
        state = self.probe()
        return {
            "source_id": self.source_id,
            "kind": self.kind,
            "root": str(self.root),
            "state": state.value,
        }


def _record_state(store: IntakeStore, source_id: str, status: str, error: str | None) -> None:
    """Persist a reader state on the source row. Diagnostic only: a failure here must never
    undo a committed batch or move a watermark, so database errors are swallowed."""
    if status not in SOURCE_STATUSES:
        return
    try:
        store.record_source_state(source_id, status, error=error)
    except sqlite3.Error:  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
        pass


def read_item_files(reader: SourceReader, *, suffix: str = "", limit: int = 500) -> list[RawItem]:
    """Convenience for fixture readers: read every file as one raw item, oldest name first."""
    out: list[RawItem] = []
    for path in reader.iter_files(suffix=suffix):
        with open_readonly(path) as handle:
            body = handle.read().decode("utf-8", errors="replace")
        rel = path.relative_to(reader.root).as_posix()
        stat_result = path.stat()
        out.append(
            RawItem(
                source_id=rel,
                kind="file",
                title=path.name,
                text=body,
                ts=stat_result.st_mtime,
                link=f"file://{path}",
                payload={"name": path.name, "size": stat_result.st_size},
            )
        )
        if len(out) >= limit:
            break
    return out



@dataclass
class Batch:
    """One read-only slice of a source: items plus the cursor that follows them."""

    source: str
    items: list[dict[str, Any]] = field(default_factory=list)
    next_cursor: Any = None
    has_more: bool = False
    status: str = "ok"
    note: str = ""

    def __post_init__(self) -> None:
        for item in self.items:
            item.setdefault("source", self.source)


class Reader(Protocol):
    """One read-only, incremental, idempotent source reader."""

    source: str

    def probe(self) -> str:
        """``ok`` | ``unavailable`` | ``needs_permission`` — never raises for missing sources."""

    def read(self, *, cursor: Any = None, lane: str = "live", limit: int = 200) -> Batch:
        """Return items after ``cursor`` for ``lane`` (live=newest, backfill=oldest)."""

    def init_cursor(self, lane: str) -> Any:
        """Cursor a fresh install starts from (live: now; backfill: beginning)."""


def make_item(
    *,
    source: str,
    source_id: str,
    text: str,
    title: str = "",
    ts: float = 0.0,
    thread_id: str = "",
    link: str = "",
    people: Sequence[Mapping[str, str]] | None = None,
    attachments: Sequence[Mapping[str, Any]] | None = None,
    lane: str = "live",
    content_hash: str = "",
) -> dict[str, Any]:
    """Build the common item record (spec 4.1).  ``text`` must already be redacted."""
    from ..redact import scrub_item_text

    clean = scrub_item_text(text)
    from ..store import content_hash as _hash

    return {
        "source": source,
        "source_id": source_id,
        "thread_id": thread_id,
        "ts": float(ts),
        "people": [dict(p) for p in (people or [])],
        "title": scrub_item_text(title),
        "text": clean,
        "content_hash": content_hash or _hash(clean),
        "link": link,
        "attachments": [dict(a) for a in (attachments or [])],
        "lane": lane,
    }



__all__ = [
    "Batch",
    "CREDENTIAL_NAMES",
    "CURSOR_KINDS",
    "CommitResult",
    "Cursor",
    "DIR_FLAGS",
    "IntakeReaderError",
    "Item",
    "JUNK_FILE_NAMES",
    "MAX_FILE_BYTES",
    "MAX_ITEM_TEXT",
    "MAX_LINE_BYTES",
    "MAX_TEXT_BYTES",
    "PermissionDenied",
    "PollReport",
    "READ_ONLY_FLAGS",
    "ROLES",
    "RawItem",
    "ReadOnlyViolation",
    "Reader",
    "ReaderError",
    "ReaderState",
    "SQLITE_SIDECARS",
    "SQLiteSnapshot",
    "ScanResult",
    "SourceReader",
    "SourceUnavailable",
    "Stats",
    "TreeScan",
    "WRITE_MODE_CHARS",
    "assert_readonly_mode",
    "connect_readonly",
    "content_hash",
    "copy_with_wal",
    "file_digest",
    "file_link",
    "file_stamp",
    "is_credential_name",
    "is_junk_name",
    "iter_json_lines",
    "lstat_entry",
    "make_item",
    "open_readonly",
    "open_readonly_fd",
    "open_sqlite_readonly",
    "permitted",
    "probe_path",
    "read_bytes",
    "read_bytes_readonly",
    "read_item_files",
    "read_json",
    "scan_tree",
    "snapshot_sqlite_source",
    "source_digest",
    "source_snapshot",
    "stamp",
    "text_of",
    "valid_source_id",
    "walk_files",
    "walk_regular_files",
]
