"""Data models and git/path helpers for WorktreePool (split from worktree_pool.py)."""

from __future__ import annotations

import logging
import os
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

logger = logging.getLogger(__name__)

class WorktreePoolError(RuntimeError):
    """Structured error raised by WorktreePool operations."""

    def __init__(self, message: str, *, code: str = "worktree_pool_error") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class WorktreeLease:
    lease_id: str
    repo: str
    path: str
    branch: str
    base_sha: str
    owner_run: str
    created_at: float
    heartbeat_at: float
    state: str = "active"
    snapshot_ref: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ProvisionResult:
    lease_id: str
    copied: tuple[str, ...] = ()
    skipped: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "lease_id": self.lease_id,
            "copied": list(self.copied),
            "skipped": list(self.skipped),
        }


@dataclass(frozen=True)
class MergeResult:
    ok: bool
    strategy: str
    applied_commits: tuple[str, ...] = ()
    conflicts: tuple[str, ...] = ()
    patch_preview: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "strategy": self.strategy,
            "applied_commits": list(self.applied_commits),
            "conflicts": list(self.conflicts),
            "patch_preview": self.patch_preview,
            "error": self.error,
        }


@dataclass(frozen=True)
class ReleaseOutcome:
    lease_id: str
    removed: bool
    preserved: bool
    snapshot_ref: str | None = None
    branch: str = ""
    branch_deleted: bool = False
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _git_ext(
    args: list[str],
    *,
    cwd: Path,
    extra_env: dict[str, str] | None = None,
    input_text: str | None = None,
    accepted: tuple[int, ...] = (0,),
) -> subprocess.CompletedProcess[str]:
    """Run hardened git subprocess with optional extra env vars and stdin."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_OPTIONAL_LOCKS="0",
        GIT_NO_LAZY_FETCH="1",
        GIT_TERMINAL_PROMPT="0",
    )
    if extra_env:
        env.update(extra_env)
    cmd = [
        "git",
        "-c",
        f"core.hooksPath={os.devnull}",
        "-c",
        "core.fsmonitor=false",
        "-c",
        "submodule.recurse=false",
        "-c",
        "protocol.allow=never",
        *args,
    ]
    try:
        proc = subprocess.run(
            cmd,
            cwd=cwd,
            input=input_text,
            capture_output=True,
            check=False,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise WorktreePoolError(
            f"git {args[0]} timed out.", code="git_timeout"
        ) from exc
    if proc.returncode not in accepted:
        detail = (proc.stderr or proc.stdout).strip()[:1000]
        raise WorktreePoolError(f"git {args[0]} failed: {detail}", code="git_failed")
    return proc


def _is_worktree_locked(repo: Path, wt_path: Path) -> bool:
    admin = repo / ".git" / "worktrees" / wt_path.name
    return (admin / "locked").exists()


def _parse_worktreeinclude(repo: Path) -> list[str]:
    candidates = [repo / ".jaeger" / "worktreeinclude", repo / ".worktreeinclude"]
    for candidate in candidates:
        if candidate.is_file() and not candidate.is_symlink():
            lines: list[str] = []
            for raw in candidate.read_text(encoding="utf-8", errors="replace").splitlines():
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                lines.append(line)
            return lines
    return []


def _safe_rel_path(pattern: str) -> Path | None:
    if pattern.startswith("/") or pattern.startswith("\\") or pattern.startswith("~"):
        return None
    rel = Path(pattern)
    if rel.is_absolute():
        return None
    parts = rel.parts
    if not parts or ".." in parts or ".git" in parts:
        return None
    return rel


