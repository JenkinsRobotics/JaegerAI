"""Dirty-checkout overlap checks and local-change preservation for merge-back and self-repair.

A live checkout may carry unrelated uncommitted owner edits (for example protected
work-in-progress files). Git allows cherry-pick and apply when those edits do not
touch the files a patch changes, so callers refuse only when the dirty paths overlap
the patch paths. reset --hard and checkout -f discard local edits, so rollback paths
snapshot and restore them with LocalChangeSnapshot.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

_GIT_TIMEOUT_S = 30.0


def _git(repo: Path, *args: str, timeout: float = _GIT_TIMEOUT_S) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
    return subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", *args],
        cwd=str(repo),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _norm(path: str) -> str:
    clean = path.replace("\\", "/").strip()
    while clean.startswith("./"):
        clean = clean[2:]
    return clean.strip("/").casefold()


@dataclass(frozen=True)
class DirtyEntry:
    code: str
    path: str

    @property
    def staged(self) -> bool:
        return self.code != "??" and self.code[:1] not in (" ", "!")

    @property
    def unmerged(self) -> bool:
        return "U" in self.code or self.code in ("AA", "DD")


def dirty_entries(repo: Path) -> list[DirtyEntry] | None:
    """Return every dirty/untracked path (files, not collapsed dirs); None if git status fails."""
    proc = _git(
        repo,
        "status",
        "--porcelain=v1",
        "-z",
        "--no-renames",
        "--untracked-files=all",
        "--ignore-submodules=all",
    )
    if proc.returncode != 0:
        return None
    entries: list[DirtyEntry] = []
    for raw in proc.stdout.split("\0"):
        if len(raw) > 3:
            entries.append(DirtyEntry(raw[:2], raw[3:]))
    return entries


def changed_paths(repo: Path, *diff_args: str) -> set[str]:
    """Paths touched by a diff (rename detection off so both old and new names appear)."""
    proc = _git(repo, "diff", "--name-only", "-z", "--no-renames", *diff_args, "--")
    if proc.returncode != 0:
        return set()
    return {p for p in proc.stdout.split("\0") if p}


def overlapping_paths(dirty: list[DirtyEntry], touched: set[str] | list[str]) -> list[str]:
    """Dirty paths that are, contain, or live under a path the patch touches."""
    touched_norm = [_norm(t) for t in touched if _norm(t)]
    hits: set[str] = set()
    for d in {e.path for e in dirty}:
        dn = _norm(d)
        if not dn:
            continue
        for tn in touched_norm:
            if dn == tn or tn.startswith(dn + "/") or dn.startswith(tn + "/"):
                hits.add(d)
                break
    return sorted(hits)


def dirty_overlap_error(repo: Path, touched: set[str] | list[str]) -> str | None:
    """None when the live checkout is clean or its dirty files are disjoint from touched."""
    entries = dirty_entries(repo)
    if entries is None:
        return "Could not read git status of the target repository."
    if not entries:
        return None
    if any(e.unmerged for e in entries):
        return "Target repository has unresolved merge conflicts; resolve them before merge-back."
    hits = overlapping_paths(entries, touched)
    if hits:
        shown = ", ".join(hits[:10])
        return (
            "Target repository has uncommitted changes that overlap the patch "
            f"({shown}); commit, stash, or move those files before merge-back."
        )
    return None


@dataclass
class LocalChangeSnapshot:
    """Copy of uncommitted working-tree and index state for dirty paths."""

    root: Path
    index_tree: str = ""
    staged_paths: list[str] = field(default_factory=list)
    present: dict[str, str] = field(default_factory=dict)  # path -> "file" | "symlink" | "dir"
    missing: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not self.present and not self.missing and not self.staged_paths

    def cleanup(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


def snapshot_local_changes(repo: Path) -> LocalChangeSnapshot:
    snap = LocalChangeSnapshot(root=Path(tempfile.mkdtemp(prefix="jaeger-local-changes-")))
    entries = dirty_entries(repo) or []
    if not entries:
        return snap
    tree = _git(repo, "write-tree")
    snap.index_tree = tree.stdout.strip() if tree.returncode == 0 else ""
    snap.staged_paths = sorted({e.path for e in entries if e.staged})
    for path in sorted({e.path for e in entries}):
        src = repo / path
        dst = snap.root / "wt" / path
        try:
            if src.is_symlink():
                dst.parent.mkdir(parents=True, exist_ok=True)
                os.symlink(os.readlink(src), dst)
                snap.present[path] = "symlink"
            elif src.is_file():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                snap.present[path] = "file"
            elif src.is_dir():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(src, dst, symlinks=True)
                snap.present[path] = "dir"
            else:
                snap.missing.append(path)
        except OSError:
            snap.missing.append(path)
    return snap


def restore_local_changes(repo: Path, snap: LocalChangeSnapshot) -> bool:
    """Put saved local edits and staged state back after a hard reset or forced checkout."""
    ok = True
    for path, kind in snap.present.items():
        src = snap.root / "wt" / path
        dst = repo / path
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.is_symlink() or dst.is_file():
                dst.unlink()
            elif dst.is_dir():
                shutil.rmtree(dst)
            if kind == "symlink":
                os.symlink(os.readlink(src), dst)
            elif kind == "dir":
                shutil.copytree(src, dst, symlinks=True)
            else:
                shutil.copy2(src, dst)
                os.chmod(dst, stat.S_IMODE(src.stat().st_mode))
        except OSError:
            ok = False
    for path in snap.missing:
        dst = repo / path
        try:
            if dst.is_symlink() or dst.is_file():
                dst.unlink()
        except OSError:
            ok = False
    if snap.staged_paths and snap.index_tree:
        res = _git(repo, "restore", f"--source={snap.index_tree}", "--staged", "--", *snap.staged_paths)
        ok = ok and res.returncode == 0
    return ok


class StagedIndexLift:
    """Temporarily unstage disjoint staged paths so git cherry-pick will run, then re-stage them.

    Git refuses cherry-pick whenever the index differs from HEAD, even for unrelated files.
    """

    def __init__(self, repo: Path) -> None:
        self.repo = repo
        self.index_tree = ""
        self.staged_paths: list[str] = []

    def __enter__(self) -> StagedIndexLift:
        entries = dirty_entries(self.repo) or []
        self.staged_paths = sorted({e.path for e in entries if e.staged})
        if self.staged_paths:
            tree = _git(self.repo, "write-tree")
            self.index_tree = tree.stdout.strip() if tree.returncode == 0 else ""
            if self.index_tree:
                _git(self.repo, "restore", "--staged", "--", *self.staged_paths)
        return self

    def __exit__(self, *exc: object) -> None:
        if self.staged_paths and self.index_tree:
            _git(self.repo, "restore", f"--source={self.index_tree}", "--staged", "--", *self.staged_paths)


__all__ = [
    "DirtyEntry",
    "LocalChangeSnapshot",
    "StagedIndexLift",
    "changed_paths",
    "dirty_entries",
    "dirty_overlap_error",
    "overlapping_paths",
    "restore_local_changes",
    "snapshot_local_changes",
]
