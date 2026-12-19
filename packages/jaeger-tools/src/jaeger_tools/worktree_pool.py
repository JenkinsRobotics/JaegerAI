"""Unified Git worktree lifecycle manager with SQLite lease registry, crash-safe snapshots, and merge-back."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .worktree import _OBJECT_ID, _UNMERGED, WorktreeManager, _git, _repo, _status

SNAPSHOT_REF_PREFIX = "refs/jaeger/worktrees/"
DEFAULT_MIN_FREE_RATIO = 0.05
DEFAULT_MIN_FREE_BYTES = 512 * 1024 * 1024  # 512 MiB
VALID_STATES = frozenset({"active", "idle", "snapshotted", "released"})
VALID_MERGE_STRATEGIES = frozenset({"cherry-pick", "apply-patch", "rebase"})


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


class WorktreePool:
    """Unified worktree lifecycle manager backed by SQLite WAL lease storage and WorktreeManager."""

    def __init__(
        self,
        *,
        base_dir: Path | None = None,
        db_path: Path | None = None,
        min_free_ratio: float = DEFAULT_MIN_FREE_RATIO,
        min_free_bytes: int = DEFAULT_MIN_FREE_BYTES,
    ) -> None:
        self._manager = WorktreeManager(base_dir=base_dir)
        self._base_dir = self._manager.base_dir
        self._base_dir.mkdir(parents=True, exist_ok=True)
        self._db_path = (
            db_path.expanduser().resolve()
            if db_path is not None
            else (self._base_dir / "worktree_pool.sqlite3").resolve()
        )
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._min_free_ratio = max(0.0, float(min_free_ratio))
        self._min_free_bytes = max(0, int(min_free_bytes))
        self._lock = threading.RLock()
        self._init_db()

    @property
    def base_dir(self) -> Path:
        return self._base_dir

    @property
    def db_path(self) -> Path:
        return self._db_path

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(self._db_path), timeout=5.0)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
        con.execute("PRAGMA busy_timeout=5000")
        return con

    def _init_db(self) -> None:
        with self._lock, self._connect() as con:
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS worktree_leases (
                    lease_id TEXT PRIMARY KEY,
                    repo TEXT NOT NULL,
                    path TEXT NOT NULL,
                    branch TEXT NOT NULL,
                    base_sha TEXT NOT NULL,
                    owner_run TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    heartbeat_at REAL NOT NULL,
                    state TEXT NOT NULL,
                    snapshot_ref TEXT,
                    metadata_json TEXT NOT NULL DEFAULT '{}'
                )
                """
            )
            con.execute(
                "CREATE INDEX IF NOT EXISTS idx_worktree_leases_repo_state "
                "ON worktree_leases (repo, state)"
            )

    @staticmethod
    def _row_to_lease(row: sqlite3.Row) -> WorktreeLease:
        try:
            meta = json.loads(row["metadata_json"] or "{}")
            if not isinstance(meta, dict):
                meta = {}
        except json.JSONDecodeError:
            meta = {}
        return WorktreeLease(
            lease_id=row["lease_id"],
            repo=row["repo"],
            path=row["path"],
            branch=row["branch"],
            base_sha=row["base_sha"],
            owner_run=row["owner_run"],
            created_at=float(row["created_at"]),
            heartbeat_at=float(row["heartbeat_at"]),
            state=row["state"],
            snapshot_ref=row["snapshot_ref"],
            metadata=meta,
        )

    def _resolve_lease(self, lease_or_id: WorktreeLease | str) -> WorktreeLease:
        lease_id = (
            lease_or_id.lease_id
            if isinstance(lease_or_id, WorktreeLease)
            else str(lease_or_id)
        )
        found = self.get(lease_id)
        if found is None:
            raise WorktreePoolError(
                f"Unknown worktree lease: {lease_id}", code="lease_not_found"
            )
        return found

    def _check_disk_reserve(self) -> None:
        if self._min_free_ratio <= 0.0 and self._min_free_bytes <= 0:
            return
        usage = shutil.disk_usage(self._base_dir)
        free_ratio = (usage.free / usage.total) if usage.total > 0 else 0.0
        if usage.free < self._min_free_bytes or free_ratio < self._min_free_ratio:
            raise WorktreePoolError(
                f"Insufficient disk space for new worktree "
                f"(free={usage.free} bytes, ratio={free_ratio:.3f}).",
                code="insufficient_disk",
            )

    def acquire(
        self,
        repo: Path | str,
        *,
        owner_run: str,
        base_ref: str = "HEAD",
        name: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> WorktreeLease:
        """Create and register an isolated worktree lease for a run."""
        if not owner_run or not str(owner_run).strip():
            raise WorktreePoolError("owner_run is required.", code="invalid_owner")
        self._check_disk_reserve()
        repo_path = _repo(Path(repo))
        info = self._manager.create(
            repo_path, task_name=name or owner_run, base_ref=base_ref
        )
        now = time.time()
        meta = dict(metadata or {})
        lease = WorktreeLease(
            lease_id=info.worktree_id,
            repo=info.repo_root,
            path=info.path,
            branch=info.branch,
            base_sha=info.base_commit,
            owner_run=str(owner_run).strip(),
            created_at=now,
            heartbeat_at=now,
            state="active",
            snapshot_ref=None,
            metadata=meta,
        )
        with self._lock, self._connect() as con:
            con.execute(
                """
                INSERT INTO worktree_leases (
                    lease_id, repo, path, branch, base_sha, owner_run,
                    created_at, heartbeat_at, state, snapshot_ref, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    lease.lease_id,
                    lease.repo,
                    lease.path,
                    lease.branch,
                    lease.base_sha,
                    lease.owner_run,
                    lease.created_at,
                    lease.heartbeat_at,
                    lease.state,
                    lease.snapshot_ref,
                    json.dumps(lease.metadata, sort_keys=True),
                ),
            )
        return lease

    def get(self, lease_id: str) -> WorktreeLease | None:
        with self._lock, self._connect() as con:
            row = con.execute(
                "SELECT * FROM worktree_leases WHERE lease_id = ?", (lease_id,)
            ).fetchone()
        return self._row_to_lease(row) if row is not None else None

    def list_leases(
        self,
        *,
        repo: Path | str | None = None,
        state: str | None = None,
    ) -> list[WorktreeLease]:
        clauses: list[str] = []
        params: list[Any] = []
        if repo is not None:
            clauses.append("repo = ?")
            params.append(str(Path(repo).expanduser().resolve()))
        if state is not None:
            if state not in VALID_STATES:
                raise WorktreePoolError(f"Invalid lease state: {state}", code="invalid_state")
            clauses.append("state = ?")
            params.append(state)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock, self._connect() as con:
            rows = con.execute(
                f"SELECT * FROM worktree_leases {where} ORDER BY created_at DESC",
                params,
            ).fetchall()
        return [self._row_to_lease(r) for r in rows]

    def heartbeat(self, lease_id: str, *, now: float | None = None) -> WorktreeLease:
        ts = time.time() if now is None else float(now)
        with self._lock, self._connect() as con:
            cur = con.execute(
                "UPDATE worktree_leases SET heartbeat_at = ? WHERE lease_id = ?",
                (ts, lease_id),
            )
            if cur.rowcount == 0:
                raise WorktreePoolError(
                    f"Unknown worktree lease: {lease_id}", code="lease_not_found"
                )
            row = con.execute(
                "SELECT * FROM worktree_leases WHERE lease_id = ?", (lease_id,)
            ).fetchone()
        return self._row_to_lease(row)

    def diff(
        self, lease_or_id: WorktreeLease | str, *, max_chars: int = 16_000
    ) -> dict[str, Any]:
        lease = self._resolve_lease(lease_or_id)
        return self._manager.diff(
            Path(lease.path), max_chars=max_chars, repo_path=Path(lease.repo)
        )

    def provision(self, lease_or_id: WorktreeLease | str) -> ProvisionResult:
        """Copy non-tracked files listed in .jaeger/worktreeinclude into the worktree safely."""
        lease = self._resolve_lease(lease_or_id)
        repo = _repo(Path(lease.repo))
        wt = Path(lease.path)
        if not wt.is_dir():
            raise WorktreePoolError(
                f"Worktree path does not exist: {wt}", code="missing_worktree"
            )
        entries = _parse_worktreeinclude(repo)
        copied: list[str] = []
        skipped: list[str] = []
        for raw_pattern in entries:
            rel = _safe_rel_path(raw_pattern)
            if rel is None:
                skipped.append(raw_pattern)
                continue
            src = repo / rel
            if not src.exists():
                skipped.append(raw_pattern)
                continue
            try:
                resolved_src = src.resolve(strict=True)
            except OSError:
                skipped.append(raw_pattern)
                continue
            if not resolved_src.is_relative_to(repo) or src.is_symlink():
                skipped.append(raw_pattern)
                continue
            dst = wt / rel
            if dst.exists():
                skipped.append(raw_pattern)
                continue
            if resolved_src.is_file():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(resolved_src, dst)
                copied.append(rel.as_posix())
            elif resolved_src.is_dir():
                shutil.copytree(resolved_src, dst, symlinks=False)
                copied.append(rel.as_posix())
            else:
                skipped.append(raw_pattern)
        return ProvisionResult(
            lease_id=lease.lease_id,
            copied=tuple(copied),
            skipped=tuple(skipped),
        )

    def snapshot(
        self,
        lease_or_id: WorktreeLease | str,
        *,
        message: str | None = None,
    ) -> str:
        """Create a synthetic recovery commit at refs/jaeger/worktrees/<lease_id> without mutating HEAD/index."""
        lease = self._resolve_lease(lease_or_id)
        repo = _repo(Path(lease.repo))
        wt = Path(lease.path)
        if not wt.is_dir():
            raise WorktreePoolError(
                f"Worktree path does not exist: {wt}", code="missing_worktree"
            )
        head_sha = _git(["rev-parse", "HEAD"], cwd=wt).strip()
        if not _OBJECT_ID.fullmatch(head_sha):
            raise WorktreePoolError(
                "Could not resolve worktree HEAD for snapshot.", code="invalid_head"
            )

        with tempfile.TemporaryDirectory(prefix="jaeger-wt-snap-") as tmp_dir:
            tmp_index = str(Path(tmp_dir) / "index")
            index_env = {
                "GIT_INDEX_FILE": tmp_index,
                "GIT_WORK_TREE": str(wt),
                "GIT_AUTHOR_NAME": "Jaeger WorktreePool",
                "GIT_AUTHOR_EMAIL": "jaeger-worktree@localhost",
                "GIT_COMMITTER_NAME": "Jaeger WorktreePool",
                "GIT_COMMITTER_EMAIL": "jaeger-worktree@localhost",
            }
            _git_ext(["read-tree", head_sha], cwd=wt, extra_env=index_env)
            _git_ext(["add", "-A", "--", "."], cwd=wt, extra_env=index_env)
            tree_sha = _git_ext(
                ["write-tree"], cwd=wt, extra_env=index_env
            ).stdout.strip()
            commit_msg = (
                message
                or f"jaeger snapshot {lease.lease_id} (owner={lease.owner_run})"
            )
            snap_sha = _git_ext(
                ["commit-tree", tree_sha, "-p", head_sha, "-m", commit_msg],
                cwd=wt,
                extra_env=index_env,
            ).stdout.strip()

        ref = f"{SNAPSHOT_REF_PREFIX}{lease.lease_id}"
        _git(["update-ref", ref, snap_sha], cwd=repo)
        now = time.time()
        with self._lock, self._connect() as con:
            con.execute(
                "UPDATE worktree_leases SET snapshot_ref = ?, heartbeat_at = ? WHERE lease_id = ?",
                (ref, now, lease.lease_id),
            )
        return ref

    def restore(
        self,
        lease_id: str,
        *,
        owner_run: str | None = None,
    ) -> WorktreeLease:
        """Restore a snapshotted lease into a fresh managed worktree checkout."""
        lease = self._resolve_lease(lease_id)
        repo = _repo(Path(lease.repo))
        ref = lease.snapshot_ref or f"{SNAPSHOT_REF_PREFIX}{lease.lease_id}"
        snap_sha = _git(
            ["rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}"],
            cwd=repo,
        ).strip()
        if not _OBJECT_ID.fullmatch(snap_sha):
            raise WorktreePoolError(
                f"Snapshot ref not found for lease {lease_id}: {ref}",
                code="snapshot_not_found",
            )
        self._check_disk_reserve()
        effective_owner = (owner_run or lease.owner_run).strip()
        info = self._manager.create(
            repo, task_name=f"restore-{lease.lease_id[:16]}", base_ref=snap_sha
        )
        now = time.time()
        meta = dict(lease.metadata)
        meta["restored_from"] = lease.lease_id
        meta["restored_from_ref"] = ref
        restored = WorktreeLease(
            lease_id=info.worktree_id,
            repo=info.repo_root,
            path=info.path,
            branch=info.branch,
            base_sha=lease.base_sha,
            owner_run=effective_owner,
            created_at=now,
            heartbeat_at=now,
            state="active",
            snapshot_ref=ref,
            metadata=meta,
        )
        with self._lock, self._connect() as con:
            con.execute(
                """
                INSERT INTO worktree_leases (
                    lease_id, repo, path, branch, base_sha, owner_run,
                    created_at, heartbeat_at, state, snapshot_ref, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    restored.lease_id,
                    restored.repo,
                    restored.path,
                    restored.branch,
                    restored.base_sha,
                    restored.owner_run,
                    restored.created_at,
                    restored.heartbeat_at,
                    restored.state,
                    restored.snapshot_ref,
                    json.dumps(restored.metadata, sort_keys=True),
                ),
            )
        return restored

    def merge_back(
        self,
        lease_or_id: WorktreeLease | str,
        *,
        strategy: str = "cherry-pick",
        target_ref: str | None = None,
    ) -> MergeResult:
        """Apply worktree changes back to the target repository cleanly; abort on conflict."""
        if strategy not in VALID_MERGE_STRATEGIES:
            raise WorktreePoolError(
                f"Unsupported merge strategy: {strategy}", code="invalid_strategy"
            )
        lease = self._resolve_lease(lease_or_id)
        repo = _repo(Path(lease.repo))
        wt = Path(lease.path)
        if not wt.is_dir():
            raise WorktreePoolError(
                f"Worktree path does not exist: {wt}", code="missing_worktree"
            )
        author_env = {
            "GIT_AUTHOR_NAME": "Jaeger WorktreePool",
            "GIT_AUTHOR_EMAIL": "jaeger-worktree@localhost",
            "GIT_COMMITTER_NAME": "Jaeger WorktreePool",
            "GIT_COMMITTER_EMAIL": "jaeger-worktree@localhost",
        }

        if strategy == "rebase":
            onto = target_ref or _git(["rev-parse", "HEAD"], cwd=repo).strip()
            proc = _git_ext(
                ["rebase", onto], cwd=wt, extra_env=author_env, accepted=(0, 1, 128)
            )
            if proc.returncode != 0:
                conflicts = tuple(
                    name for code, name in _status(wt) if code in _UNMERGED
                )
                _git_ext(["rebase", "--abort"], cwd=wt, accepted=(0, 1, 128))
                return MergeResult(
                    ok=False,
                    strategy=strategy,
                    conflicts=conflicts,
                    error=(proc.stderr or proc.stdout).strip()[:1000],
                )
            commits = tuple(
                c
                for c in _git(
                    ["rev-list", "--reverse", f"{onto}..HEAD"], cwd=wt
                ).splitlines()
                if c.strip()
            )
            return MergeResult(ok=True, strategy=strategy, applied_commits=commits)

        # cherry-pick and apply-patch touch the target repo working tree: require it clean.
        if _status(repo):
            return MergeResult(
                ok=False,
                strategy=strategy,
                error="Target repository has uncommitted changes; clean or stash before merge-back.",
            )

        if strategy == "cherry-pick":
            commits = [
                c.strip()
                for c in _git(
                    ["rev-list", "--reverse", f"{lease.base_sha}..HEAD"], cwd=wt
                ).splitlines()
                if c.strip()
            ]
            if not commits:
                return MergeResult(
                    ok=False,
                    strategy=strategy,
                    error="No commits on worktree branch to cherry-pick.",
                )
            proc = _git_ext(
                ["cherry-pick", *commits],
                cwd=repo,
                extra_env=author_env,
                accepted=(0, 1, 128),
            )
            if proc.returncode != 0:
                conflicts = tuple(
                    name for code, name in _status(repo) if code in _UNMERGED
                )
                _git_ext(["cherry-pick", "--abort"], cwd=repo, accepted=(0, 1, 128))
                return MergeResult(
                    ok=False,
                    strategy=strategy,
                    conflicts=conflicts,
                    error=(proc.stderr or proc.stdout).strip()[:1000],
                )
            return MergeResult(
                ok=True, strategy=strategy, applied_commits=tuple(commits)
            )

        # strategy == "apply-patch"
        diff_info = self.diff(lease, max_chars=500_000)
        patch = diff_info.get("diff", "")
        if not patch.strip():
            return MergeResult(ok=True, strategy=strategy, patch_preview="")
        check_proc = _git_ext(
            ["apply", "--check", "-"],
            cwd=repo,
            input_text=patch,
            accepted=(0, 1),
        )
        if check_proc.returncode != 0:
            return MergeResult(
                ok=False,
                strategy=strategy,
                patch_preview=patch[:4000],
                error=(check_proc.stderr or check_proc.stdout).strip()[:1000],
            )
        _git_ext(["apply", "-"], cwd=repo, input_text=patch)
        return MergeResult(
            ok=True, strategy=strategy, patch_preview=patch[:4000]
        )

    def release(
        self,
        lease_or_id: WorktreeLease | str,
        *,
        discard: bool = False,
        delete_branch: bool = False,
    ) -> ReleaseOutcome:
        """Release a worktree safely: respects git locks and snapshots dirty/unmerged work unless discard=True."""
        lease = self._resolve_lease(lease_or_id)
        repo = _repo(Path(lease.repo))
        wt = Path(lease.path)

        if not wt.exists():
            with self._lock, self._connect() as con:
                con.execute(
                    "UPDATE worktree_leases SET state = ? WHERE lease_id = ?",
                    ("released", lease.lease_id),
                )
            return ReleaseOutcome(
                lease_id=lease.lease_id,
                removed=False,
                preserved=bool(lease.snapshot_ref),
                snapshot_ref=lease.snapshot_ref,
                branch=lease.branch,
                branch_deleted=False,
                reason="already_missing",
            )

        if _is_worktree_locked(repo, wt):
            return ReleaseOutcome(
                lease_id=lease.lease_id,
                removed=False,
                preserved=True,
                snapshot_ref=lease.snapshot_ref,
                branch=lease.branch,
                branch_deleted=False,
                reason="worktree_locked",
            )

        head_sha = _git(["rev-parse", "HEAD"], cwd=wt).strip()
        has_commits = head_sha != lease.base_sha
        is_dirty = bool(_status(wt, ignored=True))

        if not discard and (is_dirty or has_commits):
            snap_ref = self.snapshot(lease)
            self._manager.remove(
                repo, wt, delete_branch=False, discard_changes=True
            )
            with self._lock, self._connect() as con:
                con.execute(
                    "UPDATE worktree_leases SET state = ?, snapshot_ref = ? WHERE lease_id = ?",
                    ("snapshotted", snap_ref, lease.lease_id),
                )
            return ReleaseOutcome(
                lease_id=lease.lease_id,
                removed=True,
                preserved=True,
                snapshot_ref=snap_ref,
                branch=lease.branch,
                branch_deleted=False,
                reason="snapshotted_before_release",
            )

        # Clean or explicit discard: never delete a branch that has commits.
        can_delete_branch = bool(delete_branch and not has_commits)
        self._manager.remove(
            repo,
            wt,
            delete_branch=can_delete_branch,
            discard_changes=bool(discard),
        )
        with self._lock, self._connect() as con:
            con.execute(
                "UPDATE worktree_leases SET state = ? WHERE lease_id = ?",
                ("released", lease.lease_id),
            )
        return ReleaseOutcome(
            lease_id=lease.lease_id,
            removed=True,
            preserved=has_commits or not can_delete_branch,
            snapshot_ref=lease.snapshot_ref,
            branch=lease.branch,
            branch_deleted=can_delete_branch,
            reason="discarded" if discard else "released_clean",
        )

    def gc(
        self,
        *,
        idle_days: float = 7.0,
        keep_max: int = 100,
        now: float | None = None,
    ) -> list[str]:
        """Reclaim idle or excess worktrees safely (respecting locks and snapshotting dirty work)."""
        current = time.time() if now is None else float(now)
        cutoff = current - max(0.0, float(idle_days)) * 86400.0
        pruned: list[str] = []

        with self._lock, self._connect() as con:
            rows = con.execute(
                "SELECT * FROM worktree_leases WHERE state IN ('active', 'idle') "
                "ORDER BY heartbeat_at ASC"
            ).fetchall()
        live = [self._row_to_lease(r) for r in rows]

        candidates: list[WorktreeLease] = []
        remaining: list[WorktreeLease] = []
        for lease in live:
            if lease.heartbeat_at < cutoff:
                candidates.append(lease)
            else:
                remaining.append(lease)

        if keep_max >= 0 and len(remaining) > keep_max:
            excess = len(remaining) - keep_max
            candidates.extend(remaining[:excess])

        for lease in candidates:
            outcome = self.release(lease, discard=False, delete_branch=True)
            if outcome.removed or outcome.reason == "already_missing":
                pruned.append(lease.lease_id)

        return pruned


__all__ = [
    "MergeResult",
    "ProvisionResult",
    "ReleaseOutcome",
    "SNAPSHOT_REF_PREFIX",
    "WorktreeLease",
    "WorktreePool",
    "WorktreePoolError",
]
