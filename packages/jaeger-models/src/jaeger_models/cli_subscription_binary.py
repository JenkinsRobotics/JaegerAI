"""Locate installed subscription CLI binaries on PATH and common install directories."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

_EXTRA_BIN_DIRS: tuple[str, ...] = (
    "/opt/homebrew/bin",
    "/usr/local/bin",
    "~/.local/bin",
    "~/.grok/bin",
    "~/.npm-global/bin",
    "~/.bun/bin",
)


def _find_binary(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for raw_dir in _EXTRA_BIN_DIRS:
        candidate = Path(raw_dir).expanduser() / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None
