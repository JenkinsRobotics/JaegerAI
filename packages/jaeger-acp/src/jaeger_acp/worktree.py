"""Per-thread fail-closed git worktree isolation for ACP coding agents (stored outside repo under ~/.cache/jaeger)."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
from pathlib import Path
from typing import Any

from .registry import build_provider_subprocess_env

__all__ = ["AcpWorktreeError", "AcpWorktreeManager"]

logger = logging.getLogger(__name__)

_SAFE_ID_RE = re.compile(r"[^a-zA-Z0-9._-]+")
_GIT_HARDENING_FLAGS = (
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "core.fsmonitor=false",
    "-c",
    "core.autocrlf=false",
)


class AcpWorktreeError(RuntimeError):
    """Raised when requested git worktree isolation cannot be established safely."""

    def __init__(self, message: str, *, code: str = "worktree_isolation_failed") -> None:
        super().__init__(message)
        self.code = code


class AcpWorktreeManager:
    """Creates, inspects, and safely releases isolated git worktrees under `~/.cache/jaeger/acp-worktrees/`."""

    def __init__(self, base_dir: Path | str | None = None) -> None:
        default_root = Path.home() / ".cache" / "jaeger" / "acp-worktrees"
        self._root = Path(base_dir).expanduser().resolve() if base_dir is not None else default_root.resolve()
        self._root.mkdir(parents=True, exist_ok=True)

    @property
    def root(self) -> Path:
        return self._root

    @staticmethod
    def _git_env() -> dict[str, str]:
        return build_provider_subprocess_env(
            (),
            extra_env={
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_ASKPASS": "true",
                "GIT_CONFIG_NOSYSTEM": "1",
            },
        )

    @classmethod
    def _run_git(cls, args: list[str], *, cwd: Path, timeout_s: float = 15.0) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *_GIT_HARDENING_FLAGS, *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=timeout_s,
            env=cls._git_env(),
            check=False,
        )

    @classmethod
    def resolve_repo_root(cls, path: Path | str) -> Path | None:
        candidate = Path(path).expanduser().resolve()
        if not candidate.is_dir():
            return None
        try:
            proc = cls._run_git(["rev-parse", "--show-toplevel"], cwd=candidate, timeout_s=5.0)
        except (OSError, subprocess.SubprocessError):
            return None
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        return Path(proc.stdout.strip()).resolve()

    @classmethod
    def _is_git_repo(cls, repo_root: Path) -> bool:
        return cls.resolve_repo_root(repo_root) is not None

    def _meta_path(self, safe_id: str) -> Path:
        return self._root / f".{safe_id}.meta.json"

    def _write_meta(self, safe_id: str, payload: dict[str, Any]) -> None:
        try:
            self._meta_path(safe_id).write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")
        except OSError as exc:
            logger.debug("Failed writing worktree metadata for %s: %s", safe_id, exc)

    def _read_meta(self, safe_id: str) -> dict[str, Any]:
        meta_file = self._meta_path(safe_id)
        if not meta_file.is_file():
            return {}
        try:
            raw = json.loads(meta_file.read_text(encoding="utf-8"))
            return dict(raw) if isinstance(raw, dict) else {}
        except (OSError, ValueError) as exc:
            logger.debug("Could not read worktree metadata for %s: %s", safe_id, exc)
            return {}

    def _safe_id(self, thread_id: str) -> str:
        return _SAFE_ID_RE.sub("_", str(thread_id or "default")).strip("._-")[:64] or "default"

    def resume(self, repo_root: Path, thread_id: str, saved_path: Path) -> Path:
        expected = self._root / self._safe_id(thread_id)
        try:
            if expected.is_symlink() or expected != saved_path or self.resolve_repo_root(expected) != expected:
                raise AcpWorktreeError("The saved ACP worktree no longer exists at its original location.")
            common = [self._run_git(["rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=path, timeout_s=5.0)
                      for path in (repo_root, expected)]
            if any(probe.returncode != 0 for probe in common) or common[0].stdout.strip() != common[1].stdout.strip():
                raise AcpWorktreeError("The saved ACP worktree belongs to another repository.")
        except (OSError, subprocess.SubprocessError) as exc:
            raise AcpWorktreeError("Could not verify the saved ACP worktree.") from exc
        return expected

    def acquire(
        self,
        repo_root: Path | str,
        thread_id: str,
        *,
        require_isolation: bool = True,
    ) -> tuple[Path, bool]:
        """Acquire an isolated git worktree for `thread_id`.

        Fails closed (raises `AcpWorktreeError`) when `require_isolation=True` and a real git worktree
        cannot be created — NEVER silently continues inside the original checkout.
        """
        resolved_repo = self.resolve_repo_root(repo_root)
        if resolved_repo is None:
            if require_isolation:
                raise AcpWorktreeError(
                    f"Worktree isolation required, but '{repo_root}' is not inside a git repository.",
                    code="not_a_git_repo",
                )
            return Path(repo_root).expanduser().resolve(), False

        safe = self._safe_id(thread_id)
        wt_path = self._root / safe
        branch = f"jaeger-acp/{safe}"

        def _same_git_repo(candidate: Path) -> bool:
            c1 = self._run_git(["rev-parse", "--git-common-dir"], cwd=candidate, timeout_s=5.0)
            c2 = self._run_git(["rev-parse", "--git-common-dir"], cwd=resolved_repo, timeout_s=5.0)
            if c1.returncode != 0 or c2.returncode != 0:
                return False
            p1 = (candidate / c1.stdout.strip()).resolve() if not Path(c1.stdout.strip()).is_absolute() else Path(c1.stdout.strip()).resolve()
            p2 = (resolved_repo / c2.stdout.strip()).resolve() if not Path(c2.stdout.strip()).is_absolute() else Path(c2.stdout.strip()).resolve()
            return p1 == p2

        if (wt_path / ".git").exists():
            wt_top = self.resolve_repo_root(wt_path)
            if wt_top == wt_path.resolve():
                if _same_git_repo(wt_path):
                    return wt_path, True
                # Thread switched repositories: allocate a repo-scoped worktree instead of reusing another repo's checkout!
                repo_tag = hashlib.sha256(str(resolved_repo).encode("utf-8")).hexdigest()[:8]
                safe = f"{safe[:72]}_{repo_tag}"
                wt_path = self._root / safe
                branch = f"jaeger-acp/{safe}"
                if (wt_path / ".git").exists() and self.resolve_repo_root(wt_path) == wt_path.resolve() and _same_git_repo(wt_path):
                    return wt_path, True
            else:
                if require_isolation:
                    raise AcpWorktreeError(
                        f"Existing worktree directory '{wt_path}' is corrupted or points to another checkout.",
                        code="worktree_corrupted",
                    )
                return resolved_repo, False

        if wt_path.exists():
            if require_isolation:
                raise AcpWorktreeError(
                    f"Refusing to overwrite non-worktree path '{wt_path}' during worktree acquisition.",
                    code="worktree_path_conflict",
                )
            return resolved_repo, False

        head_proc = self._run_git(["rev-parse", "HEAD"], cwd=resolved_repo, timeout_s=5.0)
        if head_proc.returncode != 0 or not head_proc.stdout.strip():
            msg = (head_proc.stderr or head_proc.stdout or "repository has no HEAD commit").strip()
            if require_isolation:
                raise AcpWorktreeError(f"Worktree isolation failed (no valid HEAD): {msg}", code="no_head_commit")
            return resolved_repo, False
        base_commit = head_proc.stdout.strip()

        # Check whether the branch already exists (e.g. preserved from a prior turn).
        branch_exists = self._run_git(["show-ref", "--verify", "--quiet", f"refs/heads/{branch}"], cwd=resolved_repo)
        if branch_exists.returncode == 0:
            add_cmd = ["worktree", "add", str(wt_path), branch]
        else:
            add_cmd = ["worktree", "add", "-b", branch, str(wt_path), base_commit]

        proc = self._run_git(add_cmd, cwd=resolved_repo, timeout_s=15.0)
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or f"git exit {proc.returncode}").strip()
            if require_isolation:
                raise AcpWorktreeError(f"Failed to create isolated git worktree: {detail}", code="worktree_add_failed")
            return resolved_repo, False

        self._write_meta(
            safe,
            {
                "thread_id": safe,
                "repo_root": str(resolved_repo),
                "path": str(wt_path),
                "branch": branch,
                "base_commit": base_commit,
            },
        )
        return wt_path, True

    def inspect(self, worktree_path: Path | str, *, base_commit: str = "") -> dict[str, Any]:
        """Inspect a worktree for uncommitted changes, untracked files, and new commits (fail-closed)."""
        wt = Path(worktree_path).expanduser().resolve()
        meta = self._read_meta(wt.name)
        effective_base = str(base_commit or meta.get("base_commit") or "").strip()
        branch = str(meta.get("branch") or "")
        info: dict[str, Any] = {
            "path": str(wt),
            "branch": branch,
            "base_commit": effective_base,
            "commits": 0,
            "dirty": False,
            "dirty_files": [],
            "unproven": False,
            "reason": "",
        }
        if not wt.is_dir() or not (wt / ".git").exists():
            info["unproven"] = True
            info["reason"] = "missing_worktree"
            return info

        try:
            br_proc = self._run_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=wt, timeout_s=5.0)
            if br_proc.returncode == 0 and br_proc.stdout.strip():
                info["branch"] = br_proc.stdout.strip()

            st_proc = self._run_git(["status", "--porcelain"], cwd=wt, timeout_s=5.0)
            if st_proc.returncode != 0:
                info["unproven"] = True
                info["reason"] = (st_proc.stderr or "git_status_failed").strip()
                return info
            dirty_lines = [ln for ln in st_proc.stdout.splitlines() if ln.strip()]
            info["dirty"] = bool(dirty_lines)
            info["dirty_files"] = [ln[3:].strip() if len(ln) > 3 else ln.strip() for ln in dirty_lines[:50]]

            if effective_base:
                cnt_proc = self._run_git(["rev-list", "--count", f"{effective_base}..HEAD"], cwd=wt, timeout_s=5.0)
                if cnt_proc.returncode != 0:
                    info["unproven"] = True
                    info["reason"] = (cnt_proc.stderr or "git_rev_list_failed").strip()
                    return info
                info["commits"] = int((cnt_proc.stdout or "0").strip() or "0")
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            info["unproven"] = True
            info["reason"] = str(exc)
        return info

    def release_checked(
        self,
        repo_root: Path | str,
        worktree_path: Path | str,
        *,
        force: bool = False,
    ) -> dict[str, Any]:
        """Remove a clean worktree, or preserve dirty/unmerged/unproven work unless `force=True`."""
        wt = Path(worktree_path).expanduser().resolve()
        if self._root not in wt.parents:
            return {"removed": False, "preserved": True, "path": str(wt), "reason": "outside_worktree_root"}

        info = self.inspect(wt)
        if not force and (info["unproven"] or info["dirty"] or int(info["commits"]) > 0):
            return {
                **info,
                "removed": False,
                "preserved": True,
                "reason": info["reason"] or ("dirty_worktree" if info["dirty"] else "unmerged_commits"),
            }

        repo = self.resolve_repo_root(repo_root) or Path(repo_root).expanduser().resolve()
        remove_args = ["worktree", "remove"]
        if force:
            remove_args.append("--force")
        remove_args.append(str(wt))
        proc = self._run_git(remove_args, cwd=repo, timeout_s=10.0)
        if proc.returncode != 0:
            return {
                **info,
                "removed": False,
                "preserved": True,
                "reason": (proc.stderr or proc.stdout or f"git_remove_exit_{proc.returncode}").strip(),
            }
        self._run_git(["worktree", "prune"], cwd=repo, timeout_s=5.0)
        branch = str(info.get("branch") or "")
        if branch.startswith("jaeger-acp/") and int(info.get("commits") or 0) == 0:
            # Safe `-d` only deletes a branch with zero unmerged commits; never `-D`.
            self._run_git(["branch", "-d", branch], cwd=repo, timeout_s=5.0)
        meta_file = self._meta_path(wt.name)
        if meta_file.is_file():
            try:
                meta_file.unlink()
            except OSError as exc:
                logger.debug("Could not remove worktree metadata file %s: %s", meta_file, exc)
        return {**info, "removed": not wt.exists(), "preserved": wt.exists()}

    def release(self, repo_root: Path | str, worktree_path: Path | str, *, force: bool = False) -> bool:
        """Remove a worktree only when clean (or `force=True`); dirty work is preserved and returns `False`."""
        return bool(self.release_checked(repo_root, worktree_path, force=force).get("removed"))

    def list_worktrees(self) -> list[dict[str, Any]]:
        if not self._root.is_dir():
            return []
        out: list[dict[str, Any]] = []
        for child in sorted(self._root.iterdir()):
            if child.is_dir() and not child.name.startswith("."):
                info = self.inspect(child)
                out.append(
                    {
                        "thread_id": child.name,
                        "path": str(child),
                        "is_git": (child / ".git").exists(),
                        "branch": info["branch"],
                        "dirty": info["dirty"],
                        "commits": info["commits"],
                        "unproven": info["unproven"],
                    }
                )
        return out
