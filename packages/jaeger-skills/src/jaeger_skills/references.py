"""Safe companion reference discovery and bounded loading for skill directories."""

from __future__ import annotations

import logging
import os
import stat
from pathlib import Path, PurePosixPath

logger = logging.getLogger(__name__)

MAX_COMPANION_FILES = 32
DEFAULT_MAX_REF_BYTES = 48_000
_COMPANION_SUBDIRS = ("references", "scripts", "assets")


def discover_skill_references(skill_dir: Path, *, allow_symlinks: bool = False) -> list[str]:
    """Safely enumerate companion files under references/, scripts/, assets/ (max 32)."""
    base = Path(skill_dir)
    if (not allow_symlinks and base.is_symlink()) or not base.is_dir():
        return []
    try:
        base_resolved = base.resolve()
    except OSError:
        logger.debug("Could not resolve skill_dir %s", base, exc_info=True)
        return []

    found: list[str] = []
    for sub in _COMPANION_SUBDIRS:
        sub_dir = base / sub
        if (not allow_symlinks and sub_dir.is_symlink()) or not sub_dir.is_dir():
            continue
        for cur_root, dirs, files in os.walk(sub_dir, followlinks=allow_symlinks):
            cur_path = Path(cur_root)
            dirs[:] = sorted(
                d for d in dirs
                if not d.startswith(".") and d != "__pycache__"
                and (allow_symlinks or not (cur_path / d).is_symlink())
            )
            for fname in sorted(files):
                if fname.startswith("."):
                    continue
                cand = cur_path / fname
                if (not allow_symlinks and cand.is_symlink()) or not cand.is_file():
                    continue
                try:
                    resolved = cand.resolve()
                except OSError:
                    logger.debug("Skipping unresolvable companion %s", cand, exc_info=True)
                    continue
                if not resolved.is_relative_to(base_resolved):
                    continue
                found.append(resolved.relative_to(base_resolved).as_posix())
                if len(found) >= MAX_COMPANION_FILES:
                    return sorted(found)
    return sorted(found)


def load_skill_reference(
    skill_dir: Path,
    reference_path: str,
    *,
    allow_symlinks: bool = False,
    max_bytes: int = DEFAULT_MAX_REF_BYTES,
) -> str:
    """Safely load a single companion reference file inside ``skill_dir``."""
    raw_ref = str(reference_path or "").strip()
    if not raw_ref or "\x00" in raw_ref or "\\" in raw_ref:
        raise ValueError("Invalid reference_path")
    posix = PurePosixPath(raw_ref)
    if posix.is_absolute() or Path(raw_ref).is_absolute():
        raise ValueError("Absolute reference_path is not allowed")
    parts = posix.parts
    if not parts or any(p in ("", ".", "..") for p in parts):
        raise ValueError("Path traversal in reference_path is not allowed")

    base = Path(skill_dir)
    if (not allow_symlinks and base.is_symlink()) or not base.is_dir():
        raise FileNotFoundError(f"Skill directory not found: {skill_dir}")
    base_resolved = base.resolve()

    cur = base
    for part in parts:
        cur = cur / part
        if not allow_symlinks and cur.is_symlink():
            raise ValueError(f"Symlink reference_path is not allowed: {raw_ref!r}")

    target_resolved = cur.resolve()
    if target_resolved == base_resolved or not target_resolved.is_relative_to(base_resolved):
        raise ValueError(f"reference_path escapes skill directory: {raw_ref!r}")
    if not target_resolved.is_file():
        raise FileNotFoundError(f"Companion reference not found: {raw_ref}")

    limit = max(1, int(max_bytes))
    flags = os.O_RDONLY | (0 if allow_symlinks else getattr(os, "O_NOFOLLOW", 0))
    owned_fd: int | None = os.open(cur, flags)
    try:
        if not stat.S_ISREG(os.fstat(owned_fd).st_mode):
            raise ValueError(f"reference_path is not a regular file: {raw_ref!r}")
        fh = os.fdopen(owned_fd, "rb")
        owned_fd = None
        with fh:
            data = fh.read(limit + 1)
    finally:
        if owned_fd is not None:
            try:
                os.close(owned_fd)
            except OSError:
                logger.debug("fd already closed", exc_info=True)

    if len(data) > limit:
        raise ValueError(f"Companion reference exceeds {limit} bytes")
    if b"\x00" in data:
        raise ValueError("Binary companion reference files are not supported")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(f"Companion reference is not valid UTF-8: {exc}") from exc


__all__ = [
    "DEFAULT_MAX_REF_BYTES",
    "MAX_COMPANION_FILES",
    "discover_skill_references",
    "load_skill_reference",
]
