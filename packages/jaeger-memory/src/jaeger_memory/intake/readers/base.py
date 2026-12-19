# health: allow JH009 -- merged 0.0.9-dev intake module; follow-up split tracked separately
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
DIR_FLAGS: int = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
WRITE_MODE_CHARS = frozenset("wax+")
SQLITE_SIDECARS = ("-wal", "-shm")
_SOURCE_SUFFIXES = ("", *SQLITE_SIDECARS)
JUNK_FILE_NAMES: frozenset[str] = frozenset({".DS_Store", "Thumbs.db", "desktop.ini"})

MAX_FILE_BYTES = 128 * 1024**2
MAX_LINE_BYTES = 16 * 1024**2
MAX_TEXT_BYTES = 2 * 1024**2
MAX_ITEM_TEXT = 512 * 1024

CREDENTIAL_NAMES = frozenset({
    "auth.json", ".credentials.json", "credentials.json", "oauth_creds.json", "cookies",
    ".codex-global-state.json", "local state", ".env", "secrets.env", "gateway.json",
    "token.json", "id_ed25519", "id_rsa", ".netrc", ".npmrc", ".pypirc", ".git-credentials",
    "local storage leveldb", "session.json", "storage.json", "web data", "login data",
})
_CREDENTIAL_PATTERNS = (
    r"^id_(?:rsa|ed25519|ecdsa|dsa)(?:\.pub)?$",
    r"\.(?:pem|key|p12|pfx|keychain|keystore)$",
    r"^.*(?:credentials?|secret|token|password)s?\.(?:json|txt|ya?ml|db|sqlite3?)$",
    r"^.*\.(?:kdbx)$",
)
ROLES = {
    "user": "user", "human": "user", "assistant": "assistant", "gemini": "assistant",
    "model": "assistant", "ai": "assistant", "artifact": "artifact",
}
_SOURCE_ID = re.compile(r"[A-Za-z0-9_.:#/-]{1,240}")
_NUMERIC_TEXT = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")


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



@dataclass(frozen=True)
class ScanResult:
    """One batch of items plus the cursor that resumes the walk after it."""

    source: str
    items: list[dict[str, Any]]
    cursor: dict[str, Any]
    complete: bool


@dataclass(frozen=True)
class TreeScan:
    """Raw result of :func:`scan_tree` before a reader labels it."""

    items: list[dict[str, Any]] = field(default_factory=list)
    state: dict[str, Any] = field(default_factory=dict)
    complete: bool = False



def scan_tree(
    roots: Sequence[Path],
    state: Mapping[str, Any] | None,
    *,
    limit: int,
    visit: Callable[[int, Path, str], dict[str, Any] | None],
    missing_roots: str = "unavailable",
) -> TreeScan:
    """Deterministic, resumable, read-only walk over one or more roots.

    ``state`` is a JSON-safe cursor: ``{"root": <index into roots>, "stack":
    [[dir_relpath, last_done_name_or_null], ...]}``. The stack is the exact
    depth-first position, so a resumed scan continues without re-walking or
    re-reading finished entries. When a pass finishes the cursor resets, so the
    next scan starts a fresh pass and picks up new or changed files.

    ``missing_roots``: ``"unavailable"`` raises :class:`SourceUnavailable` when the
    **source root** vanishes mid-walk (unmounted NAS share, detached drive);
    ``"skip"`` drops a missing root and keeps walking (local cloud-provider
    folders). In both modes a *nested* directory that vanished while the
    cursor was parked inside it (deleted, renamed or moved by its owner) is
    skipped like any unreadable directory, so the walk continues and the
    cursor advances past it instead of parking on a path that no longer exists.
    """
    if limit <= 0:
        raise ValueError("limit must be a positive integer")
    if not roots:
        return TreeScan(items=[], state={"root": 0, "stack": []}, complete=True)

    cursor_state = dict(state or {})
    root_idx = int(cursor_state.get("root", 0) or 0)
    if root_idx < 0 or root_idx >= len(roots):
        root_idx = 0
        stack: list[tuple[str, str | None]] = [(".", None)]
    else:
        stack = [
            (str(d), str(a) if a is not None else None)
            for d, a in (cursor_state.get("stack") or [[".", None]])  # type: ignore[union-attr]
        ]
        if not stack:
            root_idx = 0
            stack = [(".", None)]

    items: list[dict[str, Any]] = []
    paused = False
    while True:
        if not stack:
            root_idx += 1
            if root_idx >= len(roots):
                break
            stack = [(".", None)]
        if len(items) >= limit:
            paused = True
            break
        root = roots[root_idx]
        dir_rel, after = stack.pop(0)
        dir_abs = root if dir_rel == "." else root / dir_rel
        try:
            with os.scandir(dir_abs) as it:
                entries = sorted(it, key=lambda e: e.name)
        except (FileNotFoundError, NotADirectoryError) as exc:
            # Only the source root itself going missing means the share or
            # drive vanished. A nested directory that disappeared under a
            # parked cursor is an ordinary change on a live share: skip it,
            # keep walking and let the cursor advance past it.
            if missing_roots == "skip" or dir_rel != ".":
                continue
            raise SourceUnavailable(f"source root disappeared during walk: {dir_abs}") from exc
        except OSError:  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
            continue  # unreadable directory (permissions, I/O): skip it, keep walking
        names = [e.name for e in entries]
        idx = 0 if after is None else bisect_right(names, after)
        while idx < len(entries):
            if len(items) >= limit:
                last = entries[idx - 1].name if idx else after
                stack.insert(0, (dir_rel, last))
                paused = True
                break
            entry = entries[idx]
            idx += 1
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    rel = _join_rel(dir_rel, entry.name)
                    stack.insert(0, (dir_rel, entry.name))
                    stack.insert(0, (rel, None))
                    break
                if not entry.is_file(follow_symlinks=False):
                    continue
            except OSError:  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
                continue
            if is_junk_name(entry.name):
                continue
            item = visit(root_idx, dir_abs / entry.name, _join_rel(dir_rel, entry.name))
            if item is not None:
                items.append(item)

    if paused:
        new_state: dict[str, Any] = {"root": root_idx, "stack": [[d, a] for d, a in stack]}
    else:
        # A finished pass resets the cursor: the next scan starts a new pass.
        new_state = {"root": 0, "stack": []}
    return TreeScan(items=items, state=new_state, complete=not paused)


class Stats(Counter):
    """Per-scan counters: files_seen, unreadable, invalid_rows, redactions, credential_skipped ..."""

    def skipped(self, reason: str, amount: int = 1) -> None:
        self[reason] += amount


@dataclass
class Item:
    """The common intake record (knowledge-intake spec 4.1) every reader yields.

    ``text`` must already be redacted; ``content_hash`` is sha256 of the whitespace-normalized
    text and drives cross-source dedupe; ``link`` points back at the original item.
    """

    source: str
    source_id: str
    title: str = ""
    text: str = ""
    ts: float | None = None
    thread_id: str | None = None
    people: list | None = None
    link: str = ""
    attachments: list | None = None
    lane: str = "backfill"
    triage_state: str = "pending"
    triage_model: str | None = None
    triage_json: dict | None = None
    extra: dict | None = None

    def content_hash(self) -> str:
        return content_hash(self.text)

    def item_id(self) -> str:
        return hashlib.sha256(f"{self.source}\x1f{self.source_id}".encode()).hexdigest()[:32]



def is_credential_name(name: str) -> bool:
    """True for auth/credential file names that intake must never open."""
    lowered = name.strip().lower()
    if lowered in CREDENTIAL_NAMES:
        return True
    return any(re.match(pattern, lowered) for pattern in _CREDENTIAL_PATTERNS)


def permitted(root: Path, path: Path, stats: Stats | None = None) -> bool:
    """A regular file, not a symlink, resolved inside ``root`` (no symlink escapes).

    A listed path that vanishes or cannot be stat'ed before the open is counted ``unreadable``.
    """
    try:
        if path.is_symlink() or not path.is_file():
            return False
        return path.resolve().is_relative_to(root.resolve())
    except OSError:
        if stats is not None:
            stats.skipped("unreadable")
        return False



def _looks_dataless(info: os.stat_result) -> bool:
    # Cloud placeholders: non-zero size but no allocated blocks (APFS / SMB dataless files).
    return info.st_size > 0 and info.st_blocks == 0 and not stat.S_ISLNK(info.st_mode)


def read_bytes(path: Path, stats: Stats | None = None, cap: int = MAX_FILE_BYTES) -> bytes | None:
    try:
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) or _looks_dataless(info):
            if stats is not None:
                stats.skipped("dataless_or_symlink_skipped")
            return None
        if info.st_size > cap:
            if stats is not None:
                stats.skipped("files_too_large")
            return None
        with open_readonly(path) as stream:
            data = stream.read(cap + 1)
        if len(data) > cap:
            if stats is not None:
                stats.skipped("files_too_large")
            return None
        return data
    except OSError:
        if stats is not None:
            stats.skipped("unreadable")
        return None


def iter_json_lines(path: Path, stats: Stats | None = None) -> Iterator[dict]:
    """Yield one JSON object per line; oversized or invalid lines are counted and skipped."""
    try:
        with open_readonly(path) as stream:
            while line := stream.readline(MAX_LINE_BYTES + 1):
                if len(line) > MAX_LINE_BYTES:
                    if stats is not None:
                        stats.skipped("oversized_rows")
                    while line and not line.endswith(b"\n"):
                        line = stream.readline(MAX_LINE_BYTES + 1)
                    continue
                try:
                    row = json.loads(line)
                except (ValueError, UnicodeError, RecursionError):
                    if stats is not None:
                        stats.skipped("invalid_rows")
                    continue
                if isinstance(row, dict):
                    yield row
    except OSError:
        if stats is not None:
            stats.skipped("unreadable")


def read_json(path: Path, stats: Stats | None = None) -> Any:
    data = read_bytes(path, stats)
    if data is None:
        return None
    try:
        return json.loads(data)
    except (ValueError, UnicodeError, RecursionError):
        if stats is not None:
            stats.skipped("invalid_rows")
        return None


def walk_files(root: Path, pattern: str, stats: Stats) -> Iterator[Path]:
    """Yield files matching a glob under ``root`` that are permitted and not credentials.

    Credential-named files are counted (``credential_skipped``) and never yielded,
    so no reader can open them by accident of a broad glob.
    """
    try:
        candidates = sorted(root.glob(pattern))
    except (OSError, ValueError):
        stats.skipped("unreadable")
        return
    for path in candidates:
        if is_credential_name(path.name):
            stats.skipped("credential_skipped")
            continue
        if not permitted(root, path, stats):
            continue
        stats["files_seen"] += 1
        yield path


def stamp(value: Any) -> float | None:
    """Normalize a tool-native timestamp (epoch s, epoch ms, ISO-8601 text) to epoch seconds."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        if value <= 0 or value != value or value in (float("inf"), float("-inf")):
            return None
        return value / 1000 if value > 10**11 else float(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if _NUMERIC_TEXT.fullmatch(text):
            return stamp(float(text))
        try:
            return datetime.fromisoformat(text.replace("Z", "+00:00").replace("z", "+00:00")).timestamp()
        except (ValueError, OverflowError, OSError):  # health: allow JH001 -- an unparseable tool-native timestamp is this lenient normalizer's defined None result (the chat still ingests, ts NULL), not a swallowed failure; no Stats is in scope here
            return None
    return None


def text_of(value: Any) -> str:
    """Plain text from a content field: a string, a list of parts, or a {text|value} object."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        pieces = []
        for part in value:
            if isinstance(part, str):
                pieces.append(part)
            elif isinstance(part, dict) and isinstance(part.get("text"), str) and part.get("type", "text") in (
                    "text", "input_text", "output_text"):
                pieces.append(part["text"])
        return "\n".join(pieces)
    if isinstance(value, dict):
        for key in ("text", "value"):
            if isinstance(value.get(key), str):
                return value[key]
    return ""


def valid_source_id(value: Any) -> str | None:
    if isinstance(value, str) and _SOURCE_ID.fullmatch(value):
        return value
    return None



def file_stamp(path: Path) -> list[int] | None:
    try:
        info = path.lstat()
    except OSError:  # health: allow JH001 -- None is the API for a path that cannot be stat'ed; ScanContext.use/use_db count it as unreadable, while the optional -wal sidecar must stay uncounted
        return None
    return [info.st_size, info.st_mtime_ns]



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
