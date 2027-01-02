"""Tree scanning, credential filtering, and item-parsing helpers for intake readers."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Sequence

from ..redact import content_hash


def _base_helpers():
    from . import base as _b
    return _b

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
        # Stored directory cursors can be stale or malformed. Never follow a
        # parked directory replaced by a symlink between two scheduler ticks.
        relative = Path(dir_rel)
        if relative.is_absolute() or ".." in relative.parts or root.is_symlink():
            raise PermissionError("Unsafe intake scan root or cursor")
        dir_abs = root
        for part in relative.parts:
            dir_abs = dir_abs / part
            if dir_abs.is_symlink():
                raise PermissionError("Intake cursor crosses a symbolic link")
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
            raise _base_helpers().SourceUnavailable(f"source root disappeared during walk: {dir_abs}") from exc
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
                    rel = _base_helpers()._join_rel(dir_rel, entry.name)
                    stack.insert(0, (dir_rel, entry.name))
                    stack.insert(0, (rel, None))
                    break
                if not entry.is_file(follow_symlinks=False):
                    continue
            except OSError:  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
                continue
            if _base_helpers().is_junk_name(entry.name):
                continue
            item = visit(root_idx, dir_abs / entry.name, _base_helpers()._join_rel(dir_rel, entry.name))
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
        with _base_helpers().open_readonly(path) as stream:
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
        with _base_helpers().open_readonly(path) as stream:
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



