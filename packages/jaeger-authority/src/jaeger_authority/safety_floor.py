"""Hard non-overridable Safety Floor (OpenMausBot safety-floor + JaegerAI invariants).

Only truly catastrophic or governance-tampering operations belong here:
- Recursive deletion of root, home, or top-level system directories
- Disk formatting, raw device writes (`dd of=/dev/...`), diskutil erase, host shutdown/reboot
- Fork bombs
- Direct repository history/ref tampering (`git update-ref`, `git filter-branch`/`filter-repo`)
- Database drops (`DROP DATABASE`, `dropdb`) and remote-exec evasion (`curl | sh`)
"""

from __future__ import annotations

import os
import re
from typing import Any, Mapping

from .canonical import SHELL_TOOL_IDS, canonical_tool_id
from .destructive import evasion_reason

_CATASTROPHIC_RM_RE = re.compile(
    r"(?:^|[;&|\n]\s*)(?:sudo\s+|doas\s+|env\s+\S+\s+)*(?:\\?rm|/bin/rm|/usr/bin/rm)\s+"
    r"(?:-[a-zA-Z]*[rf][a-zA-Z]*\s+)+"
    r"['\"]?(?:/|/\*|~|~/\*|\$HOME|\$HOME/\*|/Users|/System|/Library|/Applications|/etc|/var|/usr|/bin|/sbin)(?:/\*?)?['\"]?(?:\s|$|[;&|])",
    re.IGNORECASE,
)
_CATASTROPHIC_DISK_RE = re.compile(
    r"(?:^|[;&|\n]\s*)(?:sudo\s+|doas\s+)?"
    r"(?:mkfs(?:\.[a-z0-9]+)?|wipefs|fdisk|sfdisk|parted|shred\s+.*\/dev\/|"
    r"diskutil\s+(?:erase|zero|secureErase|partition|reformat)\w*|"
    r"dd\b.*\bof=/dev/|"
    r"shutdown\b|reboot\b|halt\b|poweroff\b|"
    r"format-volume\b|clear-disk\b|diskpart\b|vssadmin\s+delete\b|bcdedit\b)",
    re.IGNORECASE,
)
_FORK_BOMB_RE = re.compile(r":\s*\(\s*\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:")
_GIT_GOVERNANCE_TAMPER_RE = re.compile(
    r"(?:^|[;&|\n]\s*)git\b(?:\s+-[Cc]\s+\S+)*\s+(?:update-ref|filter-branch|filter-repo)\b",
    re.IGNORECASE,
)
_DROP_DB_RE = re.compile(r"(?:^|[;&|\n]\s*)dropdb\b|\bDROP\s+DATABASE\b", re.IGNORECASE)
_CATASTROPHIC_SECRET_TARGET_RE = re.compile(
    r"(?:~|\$HOME|/Users/[^/\s]+|/home/[^/\s]+)/\.(?:ssh|aws|gnupg|kube)\b",
    re.IGNORECASE,
)


def catastrophic_reason(tool_name: str, arguments: Mapping[str, Any] | None = None) -> str | None:
    """Return a non-empty reason ONLY for hard-floor catastrophic or ref-tamper actions."""
    args = dict(arguments or {})
    tool = canonical_tool_id(tool_name)
    if tool in SHELL_TOOL_IDS:
        cmd = str(args.get("command") or args.get("cmd") or "").strip()
        if not cmd:
            return None
        ev = evasion_reason(cmd)
        if ev:
            return ev
        if _FORK_BOMB_RE.search(cmd):
            return "fork bomb is blocked by safety floor"
        if _CATASTROPHIC_RM_RE.search(cmd):
            return "recursive deletion of root, home, or system directory is blocked by safety floor"
        if _CATASTROPHIC_DISK_RE.search(cmd):
            return "disk format, raw device overwrite, or host shutdown is blocked by safety floor"
        if _GIT_GOVERNANCE_TAMPER_RE.search(cmd):
            return "direct git ref/history tamper requires explicit approval"
        if _DROP_DB_RE.search(cmd):
            return "database drop is blocked by safety floor"
        if _CATASTROPHIC_SECRET_TARGET_RE.search(cmd):
            return "accessing protected credential directory is blocked by safety floor"
        return None

    if tool == "delete_file":
        raw_path = str(args.get("path") or args.get("file_path") or args.get("TargetFile") or "").strip()
        if raw_path:
            expanded = os.path.realpath(os.path.expanduser(raw_path)).rstrip("/") or "/"
            home_real = os.path.realpath(os.path.expanduser("~")).rstrip("/")
            if expanded in {"/", home_real, "/Users", "/System", "/Library", "/Applications", "/etc"}:
                return f"deleting system or home root {expanded!r} is blocked by safety floor"
    if "drop_database" in tool or "wipe_disk" in tool:
        return f"{tool} is blocked by safety floor"
    return None


__all__ = ["catastrophic_reason"]
