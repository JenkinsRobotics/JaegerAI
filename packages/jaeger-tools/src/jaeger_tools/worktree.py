"""Isolated Git checkouts for workers, with review against the pinned starting commit."""

from __future__ import annotations

import os
import re
import subprocess
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

_SLUG_RE = re.compile(r"[^a-zA-Z0-9_-]+")
_OBJECT_ID = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})")
_UNMERGED = {"DD", "AU", "UD", "UA", "DU", "AA", "UU"}
_DIFF = [
    "diff",
    "--no-ext-diff",
    "--no-textconv",
    "--no-renames",
    "--ignore-submodules=all",
]


@dataclass(frozen=True)
class WorktreeInfo:
    worktree_id: str
    branch: str
    path: str
    repo_root: str
    base_ref: str = "HEAD"
    base_commit: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _git(args: list[str], *, cwd: Path, accepted: tuple[int, ...] = (0,)) -> str:
    # Never inherit the caller's index, gitdir, hooks, global filters or diff drivers.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_OPTIONAL_LOCKS="0",
        GIT_NO_LAZY_FETCH="1",
        GIT_TERMINAL_PROMPT="0",
    )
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
            capture_output=True,
            check=False,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(
            f"git {args[0]} timed out. Inspect existing checkouts before retrying."
        ) from exc
    if proc.returncode not in accepted:
        raise RuntimeError(
            f"git {args[0]} failed: {(proc.stderr or proc.stdout).strip()[:1000]}"
        )
    return proc.stdout


def _repo(path: Path) -> Path:
    """Never discover an ancestor repository above the selected project."""
    path = path.expanduser()
    repo = path.resolve(strict=True)
    marker = repo / ".git"
    if path.is_symlink() or marker.is_symlink() or not marker.is_dir():
        raise RuntimeError(
            "Select the root of a Git checkout with its own .git directory."
        )
    if (marker / "config").is_symlink() or (marker / "worktrees").is_symlink():
        raise RuntimeError("Linked Git metadata is unsupported for worker isolation.")
    # The repository can request an external process for clean/smudge or
    # indirect configuration. Do not execute those programs on checkout or review.
    unsupported = _git(
        [
            "config",
            "--local",
            "--no-includes",
            "--name-only",
            "--get-regexp",
            r"^(filter\.|include\.|includeif\.|extensions\.worktreeconfig|core\.worktree)",
        ],
        cwd=repo,
        accepted=(0, 1),
    )
    if (
        unsupported.strip()
        or Path(_git(["rev-parse", "--show-toplevel"], cwd=repo).strip()).resolve()
        != repo
    ):
        raise RuntimeError(
            "Worker isolation is unavailable for this Git configuration."
        )
    return repo


def _metadata(path: Path) -> str:
    if path.resolve() != path or not path.is_file() or path.stat().st_size > 4096:
        raise ValueError("Expected Jaeger worktree metadata is missing or linked.")
    return path.read_text(encoding="utf-8").strip()


def _status(wt: Path, *, ignored: bool = False) -> list[tuple[str, str]]:
    args = [
        "status",
        "--porcelain=v1",
        "-z",
        "--no-renames",
        "--untracked-files=all",
        "--ignore-submodules=all",
    ]
    if ignored:
        args.append("--ignored=matching")
    return [(entry[:2], entry[3:]) for entry in _git(args, cwd=wt).split("\0") if entry]


def _changed(wt: Path, base: str, status: list[tuple[str, str]]) -> set[str]:
    names = _git([*_DIFF, "--name-only", "-z", base, "--"], cwd=wt)
    return {p for p in names.split("\0") if p} | {p for _, p in status}


def _preview(
    wt: Path, base: str, status: list[tuple[str, str]], limit: int
) -> tuple[str, bool]:
    text = _git([*_DIFF, base, "--"], cwd=wt)
    for code, name in status:
        if code != "??" or len(text) > limit:
            continue
        path = wt / name
        if (
            path.resolve() != path
            or not path.is_file()
            or path.stat().st_size > 1_000_000
        ):
            text += f"Untracked {name} (preview omitted)\n"
            continue
        text += _git(
            [
                "diff",
                "--no-index",
                "--no-ext-diff",
                "--no-textconv",
                "--",
                os.devnull,
                name,
            ],
            cwd=wt,
            accepted=(0, 1),
        )
    if len(text) > limit:
        return text[:limit] + "\n... [truncated]", True
    return text, False


class WorktreeManager:
    """Manage only checkouts created under this cache for the selected repository."""

    def __init__(self, *, base_dir: Path | None = None) -> None:
        self._base_dir = (
            (base_dir or (Path.home() / ".cache" / "jaeger" / "worktrees"))
            .expanduser()
            .resolve()
        )

    @property
    def base_dir(self) -> Path:
        return self._base_dir

    def create(
        self, repo_path: Path, *, task_name: str = "", base_ref: str = "HEAD"
    ) -> WorktreeInfo:
        repo = _repo(repo_path)
        slug = (
            _SLUG_RE.sub("-", (task_name or "task").strip().lower()).strip("-")[:32]
            or "task"
        )
        wt_id = f"{slug}-{uuid.uuid4().hex[:8]}"
        branch = f"jaeger/wt-{wt_id}"
        wt = self._base_dir / repo.name / wt_id
        if (
            wt.is_relative_to(repo)
            or wt.resolve() != wt
            or wt.is_symlink()
            or wt.exists()
        ):
            raise ValueError(
                "Worker checkout must be a fresh, unlinked path outside the project."
            )
        ref = base_ref or "HEAD"
        commit = _git(
            ["rev-parse", "--verify", "--end-of-options", ref + "^{commit}"], cwd=repo
        ).strip()
        if not _OBJECT_ID.fullmatch(commit):
            raise ValueError("Worker base must identify one commit.")
        wt.parent.mkdir(parents=True, exist_ok=True)
        _git(["worktree", "add", "--no-track", "-b", branch, str(wt), commit], cwd=repo)
        admin = repo / ".git" / "worktrees" / wt_id
        if admin.resolve() != admin or Path(_metadata(admin / "gitdir")) != (wt / ".git"):
            raise RuntimeError(
                "Unexpected Git worktree registration. Retained checkout for review."
            )
        # Git owns this per-checkout metadata directory and removes it with the checkout.
        with (admin / "jaeger-base").open("x", encoding="ascii") as marker:
            marker.write(commit + "\n")
        return WorktreeInfo(wt_id, branch, str(wt), str(repo), ref, commit)

    def _owned(self, path: Path, repo_path: Path | None) -> tuple[Path, Path, str]:
        wt = path.expanduser().absolute()
        if wt.resolve() != wt or wt.parent.parent != self._base_dir or not wt.is_dir():
            raise ValueError("Select a managed Jaeger worktree without path aliases.")
        prefix, _, raw = _metadata(wt / ".git").partition(": ")
        admin = Path(raw)
        if (
            prefix != "gitdir"
            or admin.name != wt.name
            or admin.parent.name != "worktrees"
            or admin.parent.parent.name != ".git"
        ):
            raise ValueError("Invalid worker Git registration.")
        repo = admin.parents[2]
        if repo_path is not None and repo != _repo(repo_path):
            raise ValueError("This worker belongs to a different project.")
        if repo_path is None:
            repo = _repo(repo)
        if repo.name != wt.parent.name or Path(_metadata(admin / "gitdir")) != (
            wt / ".git"
        ):
            raise ValueError("Mismatched worker checkout and Git registration.")
        if (
            _metadata(admin / "commondir") != "../.."
            or _metadata(admin / "HEAD") != f"ref: refs/heads/jaeger/wt-{wt.name}"
        ):
            raise ValueError(
                "This checkout no longer belongs to its original Jaeger branch."
            )
        commit = _metadata(admin / "jaeger-base")
        if not _OBJECT_ID.fullmatch(commit):
            raise ValueError("Missing Jaeger starting commit.")
        return repo, wt, commit

    def list_worktrees(self, repo_path: Path) -> list[dict[str, Any]]:
        repo = _repo(repo_path)
        result = []
        for item in _git(["worktree", "list", "--porcelain", "-z"], cwd=repo).split(
            "\0\0"
        ):
            if item:
                result.append(
                    {
                        key: value
                        for key, _, value in (
                            field.partition(" ") for field in item.split("\0")
                        )
                    }
                )
        return result

    def worker_diff(self, path: Path, command: str) -> str | None:
        """Broker a literal unstaged diff for a managed checkout, never a shell command.

        A linked checkout stores its index outside the worker sandbox. Exposing
        the common Git directory would also expose unrelated history and refs.
        """
        if path.parent.parent != self._base_dir or not (path / ".git").is_file():
            return None
        match = re.fullmatch(
            r"git diff(?: --no-ext-diff)?(?: --no-textconv)?(?: -- ([A-Za-z0-9_./-]+(?: [A-Za-z0-9_./-]+)*))?",
            command,
        )
        if not match:
            return None
        names = (match[1] or "").split()
        if any(Path(name).is_absolute() or ".." in Path(name).parts for name in names):
            raise ValueError("Expected paths inside the worker checkout.")
        _, wt, _ = self._owned(path, None)
        return _git(["--literal-pathspecs", *_DIFF, "--", *names], cwd=wt)

    def diff(
        self,
        worktree_path: Path,
        *,
        max_chars: int = 16_000,
        repo_path: Path | None = None,
    ) -> dict[str, Any]:
        repo, wt, base = self._owned(worktree_path, repo_path)
        rows = _status(wt)
        names = _changed(wt, base, rows)
        conflicts = [name for code, name in rows if code in _UNMERGED]
        overlaps = sorted(names & _changed(repo, base, _status(repo)))
        text, truncated = _preview(wt, base, rows, max(1, min(max_chars, 1_000_000)))
        lines = [f"{code} {name}" for code, name in rows]
        if conflicts:
            lines.insert(0, "Unresolved merge conflicts: " + ", ".join(conflicts))
        if overlaps:
            lines.insert(0, "Review overlapping owner changes: " + ", ".join(overlaps))
        return {
            "path": str(wt),
            "base_commit": base,
            "branch": f"jaeger/wt-{wt.name}",
            "status": "\n".join(lines),
            "diff": text,
            "truncated": truncated,
            "conflicts": conflicts,
            "owner_overlaps": overlaps,
            "changed_paths": sorted(names),
        }

    def remove(
        self,
        repo_path: Path,
        worktree_path: Path,
        *,
        delete_branch: bool = False,
        discard_changes: bool = False,
    ) -> dict[str, Any]:
        repo, wt, base = self._owned(worktree_path, repo_path)
        if type(delete_branch) is not bool or type(discard_changes) is not bool:
            raise ValueError("Use explicit boolean cleanup choices.")
        branch = f"jaeger/wt-{wt.name}"
        if delete_branch and _git(["rev-parse", "HEAD"], cwd=wt).strip() != base:
            raise ValueError("Worker has commits. Keep the branch for review.")
        for directory, dirs, files in os.walk(wt):
            if Path(directory) != wt and (".git" in files or ".git" in dirs):
                raise ValueError(
                    "Checkout contains a nested repository. Preserve it before cleanup."
                )
        dirty = bool(_status(wt, ignored=True))
        if dirty and not discard_changes:
            raise ValueError(
                "Worker has local changes. Review and preserve them before cleanup."
            )
        _git(["worktree", "remove", *(["--force"] if dirty else []), str(wt)], cwd=repo)
        if delete_branch:
            # The expected old object protects a branch that advanced during cleanup.
            _git(["update-ref", "-d", f"refs/heads/{branch}", base], cwd=repo)
        return {
            "ok": True,
            "removed": str(wt),
            "branch": branch,
            "branch_deleted": delete_branch,
        }


def git_inspect_repo(
    repo_path: Path,
    *,
    action: str = "status",
    ref: str = "",
    path: str = "",
    max_lines: int = 200,
    max_chars: int = 24_000,
) -> dict[str, Any]:
    """Strictly read-only git inspection (show, diff, status, log, branch, rev_parse) safe for reviewers."""
    repo = _repo(repo_path)
    act = str(action or "status").strip().lower()
    clean_ref = str(ref or "").strip()
    clean_path = str(path or "").strip()
    if clean_ref.startswith("-"):
        raise ValueError("git ref must not start with '-'")
    if clean_path.startswith("-"):
        raise ValueError("git path must not start with '-'")
    cap_lines = max(1, min(int(max_lines or 200), 500))
    cap_chars = max(256, min(int(max_chars or 24_000), 64_000))
    if act == "status":
        cmd = ["status", "-sb"]
    elif act == "show":
        target = clean_ref or "HEAD"
        cmd = ["show", "--stat", "--patch", target]
        if clean_path:
            cmd.extend(["--", clean_path])
    elif act == "diff":
        cmd = ["diff"]
        if clean_ref:
            cmd.append(clean_ref)
        if clean_path:
            cmd.extend(["--", clean_path])
    elif act == "log":
        cmd = ["log", f"-n{min(cap_lines, 50)}", "--oneline", "--decorate"]
        if clean_ref:
            cmd.append(clean_ref)
        if clean_path:
            cmd.extend(["--", clean_path])
    elif act == "branch":
        cmd = ["branch", "-vv"]
    elif act == "rev_parse":
        cmd = ["rev-parse", clean_ref or "HEAD"]
    else:
        raise ValueError(f"Unsupported git_inspect action: {act!r} (use show, diff, status, log, branch, rev_parse)")
    raw = _git(cmd, cwd=repo)
    truncated = len(raw) > cap_chars
    out = raw[:cap_chars]
    return {"ok": True, "action": act, "repo": str(repo), "output": out, "truncated": truncated}


__all__ = ["WorktreeInfo", "WorktreeManager", "git_inspect_repo"]
