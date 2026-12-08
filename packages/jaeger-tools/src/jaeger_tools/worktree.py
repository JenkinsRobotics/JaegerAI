"""Isolated Git worktree manager for Coder subagents (zero in-repo junk, Win/Mac/Linux).

Creates isolated branches under ``~/.cache/jaeger/worktrees/<repo>/<task>`` so
coding subagents can edit, build, and test changes without dirtying the owner's
active working tree.
"""

from __future__ import annotations

import os
import re
import subprocess
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

_SLUG_RE = re.compile(r"[^a-zA-Z0-9_-]+")


@dataclass(frozen=True)
class WorktreeInfo:
    worktree_id: str
    branch: str
    path: str
    repo_root: str
    base_ref: str = "HEAD"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _git(args: list[str], *, cwd: Path, timeout_s: float = 30.0) -> subprocess.CompletedProcess[str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("PYTHONHOME", "__PYVENV_LAUNCHER__")
    }
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
        env=env,
    )


def _resolve_repo_root(path: Path) -> Path:
    proc = _git(["rev-parse", "--show-toplevel"], cwd=path)
    if proc.returncode != 0 or not proc.stdout.strip():
        raise RuntimeError(f"Not a git repository: {path} ({(proc.stderr or '').strip()})")
    return Path(proc.stdout.strip()).resolve()


class WorktreeManager:
    """Manages external git worktrees outside the repository checkout."""

    def __init__(self, *, base_dir: Path | None = None) -> None:
        self._base_dir = (
            base_dir.expanduser().resolve()
            if base_dir is not None
            else (Path.home() / ".cache" / "jaeger" / "worktrees").resolve()
        )

    @property
    def base_dir(self) -> Path:
        return self._base_dir

    def create(
        self,
        repo_path: Path,
        *,
        task_name: str = "",
        base_ref: str = "HEAD",
    ) -> WorktreeInfo:
        repo_root = _resolve_repo_root(repo_path)
        slug = _SLUG_RE.sub("-", (task_name or "task").strip().lower()).strip("-")[:32] or "task"
        suffix = uuid.uuid4().hex[:8]
        wt_id = f"{slug}-{suffix}"
        branch = f"jaeger/wt-{wt_id}"
        target_dir = self._base_dir / repo_root.name / wt_id
        target_dir.parent.mkdir(parents=True, exist_ok=True)
        proc = _git(["worktree", "add", "-b", branch, str(target_dir), base_ref or "HEAD"], cwd=repo_root)
        if proc.returncode != 0:
            raise RuntimeError(f"git worktree add failed: {(proc.stderr or proc.stdout).strip()}")
        return WorktreeInfo(
            worktree_id=wt_id,
            branch=branch,
            path=str(target_dir.resolve()),
            repo_root=str(repo_root),
            base_ref=base_ref or "HEAD",
        )

    def list_worktrees(self, repo_path: Path) -> list[dict[str, Any]]:
        repo_root = _resolve_repo_root(repo_path)
        proc = _git(["worktree", "list", "--porcelain"], cwd=repo_root)
        if proc.returncode != 0:
            raise RuntimeError(f"git worktree list failed: {(proc.stderr or proc.stdout).strip()}")
        entries: list[dict[str, Any]] = []
        current: dict[str, Any] = {}
        for line in proc.stdout.splitlines():
            if not line.strip():
                if current:
                    entries.append(current)
                    current = {}
                continue
            key, _, val = line.partition(" ")
            current[key] = val.strip()
        if current:
            entries.append(current)
        return entries

    def diff(self, worktree_path: Path, *, max_chars: int = 16_000) -> dict[str, Any]:
        wt = worktree_path.expanduser().resolve()
        if not wt.is_dir():
            raise RuntimeError(f"Worktree directory does not exist: {wt}")
        status = _git(["status", "--short"], cwd=wt)
        diff_proc = _git(["diff", "HEAD"], cwd=wt)
        diff_text = diff_proc.stdout or ""
        truncated = len(diff_text) > max_chars
        if truncated:
            diff_text = diff_text[:max_chars] + f"\n... [truncated {len(diff_proc.stdout) - max_chars} chars]"
        return {
            "path": str(wt),
            "status": (status.stdout or "").strip(),
            "diff": diff_text,
            "truncated": truncated,
        }

    def remove(self, repo_path: Path, worktree_path: Path, *, delete_branch: bool = False) -> dict[str, Any]:
        repo_root = _resolve_repo_root(repo_path)
        wt = worktree_path.expanduser().resolve()
        if wt == repo_root:
            raise ValueError("Refusing to remove the primary repository checkout.")
        branch_name = ""
        for entry in self.list_worktrees(repo_root):
            if Path(entry.get("worktree") or "").resolve() == wt:
                ref = str(entry.get("branch") or "")
                if ref.startswith("refs/heads/"):
                    branch_name = ref.removeprefix("refs/heads/")
                break
        proc = _git(["worktree", "remove", "--force", str(wt)], cwd=repo_root)
        if proc.returncode != 0:
            raise RuntimeError(f"git worktree remove failed: {(proc.stderr or proc.stdout).strip()}")
        _git(["worktree", "prune"], cwd=repo_root)
        branch_deleted = False
        if delete_branch and branch_name and branch_name.startswith("jaeger/wt-"):
            del_proc = _git(["branch", "-D", branch_name], cwd=repo_root)
            branch_deleted = del_proc.returncode == 0
        return {
            "ok": True,
            "removed": str(wt),
            "branch": branch_name,
            "branch_deleted": branch_deleted,
        }


__all__ = ["WorktreeInfo", "WorktreeManager"]
