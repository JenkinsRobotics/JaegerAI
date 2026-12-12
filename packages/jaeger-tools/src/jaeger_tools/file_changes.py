"""Bounded workspace change previews and authorized whole-file writes."""

from __future__ import annotations

import logging
import os
import stat
from difflib import unified_diff
from pathlib import Path
from typing import Any

from jaeger_authority import redact_text
from jaeger_contracts import ToolResult

logger = logging.getLogger(__name__)
_PREVIEW_LIMIT = 65_536


def _identical_write(path: Path, content: str) -> bool:
    """Compare the bytes write_text would produce, independently of the bounded diff."""
    try:
        before = path.stat(follow_symlinks=False)
    except FileNotFoundError:
        logger.debug("No existing file for write comparison")
        return False
    if not stat.S_ISREG(before.st_mode) or not len(content) <= before.st_size <= 4 * len(content):
        return False
    # Require write access without truncating. A write-only file still follows
    # the ordinary write path, without exposing its previous contents.
    flags = os.O_RDWR | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(path, flags)
    except PermissionError:
        logger.debug("No read-write access for comparison, checking normal write access")
        return False
    with os.fdopen(fd, "rb") as stream:
        if not os.path.samestat(before, os.fstat(fd)):
            raise OSError("File was replaced before comparison. Nothing written.")
        # At most 64 KiB of UTF-8 per chunk. Text-mode reads would conflate
        # CRLF and LF, even when the next write would produce different bytes.
        chunk = 16_384
        identical = True
        for start in range(0, len(content), chunk):
            expected = content[start:start + chunk].replace("\n", os.linesep).encode("utf-8")
            if stream.read(len(expected)) != expected:
                identical = False
                break
        if identical:
            identical = not stream.read(1)
        after = path.stat(follow_symlinks=False)
        if not os.path.samestat(before, after) or (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
            after.st_size, after.st_mtime_ns, after.st_ctime_ns
        ):
            raise OSError("File changed during comparison. Nothing written.")
    return identical


def change_snapshot(path: Path, workspace: Path) -> tuple[bool, str] | None:
    """Best-effort bounded capture for local workspace text edits."""
    if not path.is_relative_to(workspace):
        return None
    try:
        if not path.exists():
            return False, ""
        if path.is_symlink() or not path.is_file():
            return None
        with path.open("rb") as stream:
            raw = stream.read(_PREVIEW_LIMIT + 1)
        if len(raw) <= _PREVIEW_LIMIT and b"\0" not in raw:
            return True, raw.decode("utf-8")
    except (OSError, UnicodeError) as exc:
        logger.debug("Change preview unavailable (%s)", type(exc).__name__)
    return None


def file_change(path: Path, workspace: Path, baseline: tuple[bool, str] | None) -> dict[str, Any]:
    return _diff(path, workspace, baseline, change_snapshot(path, workspace)) if baseline is not None else {}


def _diff(path, workspace, baseline, current) -> dict[str, Any]:
    if baseline is None or current is None or baseline == current:
        return {}
    existed, before = baseline
    exists, after = current
    name = path.relative_to(workspace).as_posix()
    lines = list(unified_diff(
        before.splitlines(keepends=True), after.splitlines(keepends=True),
        fromfile=f"a/{name}" if existed else "/dev/null",
        tofile=f"b/{name}" if exists else "/dev/null", n=0,
    ))
    diff = "".join(line if line.endswith("\n") else line + "\n" for line in lines)
    # A partial hunk cannot safely show a line removed from a private key block.
    sensitive = any("PRIVATE KEY-----" in text or redact_text(text) != text for text in (before, after))
    limit = 12_000
    return {"file_change": {
        "path": name,
        "added": sum(line.startswith("+") for line in lines[2:]),
        "removed": sum(line.startswith("-") for line in lines[2:]),
        "diff": "" if sensitive else diff[:limit],
        "truncated": not sensitive and len(diff) > limit,
    }}


def write_text_file(target: Path, workspace: Path, content: str) -> ToolResult:
    """Write the authorized target. A byte match alone says nothing about behavior."""
    if _identical_write(target, content):
        return ToolResult(
            "write_file", True, output="Unchanged. File already contains the requested text.",
            metadata={"changed": False},
        )
    before = change_snapshot(target, workspace)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    display = target.relative_to(workspace) if target.is_relative_to(workspace) else target
    output = f"Wrote {len(content)} chars to {display}"
    current = change_snapshot(target, workspace)
    metadata = {}
    # Reuse the exact bounded read already needed for the change preview.
    # Files outside the workspace or preview budget get no verification claim.
    local_text = target.is_relative_to(workspace) and len(content) <= _PREVIEW_LIMIT and "\0" not in content
    expected = content.replace("\n", os.linesep) if local_text else None
    if expected is not None and len(expected.encode("utf-8")) <= _PREVIEW_LIMIT:
        if current != (True, expected):
            return ToolResult(
                "write_file", False,
                error="Could not verify the write. Inspect the current file before making further changes.",
            )
        output += ". Saved bytes verified."
        metadata["write_verified"] = True
    metadata.update(_diff(target, workspace, before, current))
    return ToolResult("write_file", True, output=output, metadata=metadata)
