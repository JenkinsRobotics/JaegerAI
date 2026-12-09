"""Per-thread git worktree isolation for parallel ACP coding agents (stored outside repo under ~/.cache/jaeger)."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

__all__ = ["AcpWorktreeManager"]

_SAFE_ID_RE = re.compile(r"[^a-zA-Z0-9._-]+")


class AcpWorktreeManager:
    """Creates and cleans up detached git worktrees under `~/.cache/jaeger/acp-worktrees/`."""

    def __init__(self, base_dir: Path | str | None = None) -> None:
        default_root = Path.home() / ".cache" / "jaeger" / "acp-worktrees"
        self._root = Path(base_dir).expanduser().resolve() if base_dir is not None else default_root.resolve()
        self._root.mkdir(parents=True, exist_ok=True)

    @property
    def root(self) -> Path:
        return self._root

    @staticmethod
    def _is_git_repo(repo_root: Path) -> bool:
        try:
            proc = subprocess.run(
                ["git", "-C", str(repo_root), "rev-parse", "--is-inside-work-tree"],
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
            return proc.returncode == 0 and proc.stdout.strip().lower() == "true"
        except Exception:  # noqa: BLE001
            return False

    def acquire(self, repo_root: Path | str, thread_id: str) -> tuple[Path, bool]:
        """Acquire an isolated git worktree for `thread_id`. Returns `(path, isolated)`."""
        repo = Path(repo_root).expanduser().resolve()
        if not repo.is_dir() or not self._is_git_repo(repo):
            return repo, False
        safe = _SAFE_ID_RE.sub("_", str(thread_id or "default")).strip("._-")[:64] or "default"
        wt_path = self._root / safe
        if (wt_path / ".git").exists():
            return wt_path, True
        if wt_path.exists():
            shutil.rmtree(wt_path, ignore_errors=True)
        proc = subprocess.run(
            ["git", "-C", str(repo), "worktree", "add", "--detach", str(wt_path), "HEAD"],
            capture_output=True,
            text=True,
            timeout=15.0,
            check=False,
        )
        if proc.returncode != 0:
            return repo, False
        return wt_path, True

    def release(self, repo_root: Path | str, worktree_path: Path | str) -> bool:
        repo = Path(repo_root).expanduser().resolve()
        wt = Path(worktree_path).expanduser().resolve()
        if self._root not in wt.parents:
            return False
        subprocess.run(
            ["git", "-C", str(repo), "worktree", "remove", "--force", str(wt)],
            capture_output=True,
            text=True,
            timeout=10.0,
            check=False,
        )
        if wt.exists():
            shutil.rmtree(wt, ignore_errors=True)
        subprocess.run(
            ["git", "-C", str(repo), "worktree", "prune"],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
        return not wt.exists()

    def list_worktrees(self) -> list[dict[str, Any]]:
        if not self._root.is_dir():
            return []
        out: list[dict[str, Any]] = []
        for child in sorted(self._root.iterdir()):
            if child.is_dir():
                out.append({"thread_id": child.name, "path": str(child), "is_git": (child / ".git").exists()})
        return out
