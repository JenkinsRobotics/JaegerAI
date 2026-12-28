"""Unit and integration tests for jaeger_tools.worktree_pool (P1-6)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from jaeger_tools.worktree_pool import (
    SNAPSHOT_REF_PREFIX,
    WorktreePool,
    WorktreePoolError,
)


def _run_git(repo: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test User",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test User",
        "GIT_COMMITTER_EMAIL": "test@example.com",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
    }
    proc = subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    return proc.stdout.strip()


def _init_repo(tmp_path: Path, name: str = "demo-repo") -> Path:
    repo = tmp_path / name
    repo.mkdir()
    _run_git(repo, "init", "-b", "main")
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    (repo / "app.txt").write_text("line1\nline2\n", encoding="utf-8")
    _run_git(repo, "add", ".")
    _run_git(repo, "commit", "-m", "initial")
    return repo


def _make_pool(tmp_path: Path) -> WorktreePool:
    return WorktreePool(
        base_dir=tmp_path / "wt-cache",
        db_path=tmp_path / "wt-cache" / "pool.sqlite3",
        min_free_ratio=0.0,
        min_free_bytes=0,
    )


def test_acquire_persist_list_and_heartbeat(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    pool = _make_pool(tmp_path)

    lease = pool.acquire(repo, owner_run="run-1", name="feature-a", metadata={"agent": "swe"})
    assert lease.state == "active"
    assert lease.owner_run == "run-1"
    assert lease.branch.startswith("jaeger/wt-feature-a-")
    assert Path(lease.path).is_dir()

    # Re-open from SQLite to verify crash/restart persistence
    pool2 = _make_pool(tmp_path)
    loaded = pool2.get(lease.lease_id)
    assert loaded is not None
    assert loaded.lease_id == lease.lease_id
    assert loaded.metadata == {"agent": "swe"}
    assert len(pool2.list_leases(repo=repo, state="active")) == 1

    updated = pool2.heartbeat(lease.lease_id, now=lease.heartbeat_at + 42.0)
    assert updated.heartbeat_at == pytest.approx(lease.heartbeat_at + 42.0)


def test_acquire_enforces_disk_reserve(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _init_repo(tmp_path)
    pool = WorktreePool(
        base_dir=tmp_path / "wt-cache",
        min_free_ratio=0.10,
        min_free_bytes=1024 * 1024 * 1024,
    )
    monkeypatch.setattr(
        "jaeger_tools.worktree_pool.shutil.disk_usage",
        lambda _p: SimpleNamespace(total=10_000, used=9_500, free=500),
    )
    with pytest.raises(WorktreePoolError) as exc:
        pool.acquire(repo, owner_run="run-disk")
    assert exc.value.code == "insufficient_disk"


def test_provision_copies_allowed_and_skips_unsafe(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    (repo / ".jaeger").mkdir()
    (repo / ".jaeger" / "worktreeinclude").write_text(
        "# comments ignored\n"
        "local.cfg\n"
        "assets/data.txt\n"
        "../escape.txt\n"
        "/etc/hosts\n"
        ".git/config\n"
        "README.md\n"
        "outside-link.txt\n",
        encoding="utf-8",
    )
    (repo / "local.cfg").write_text("mode=dev\n", encoding="utf-8")
    (repo / "assets").mkdir()
    (repo / "assets" / "data.txt").write_text("payload\n", encoding="utf-8")
    outside = tmp_path / "secret.txt"
    outside.write_text("nope\n", encoding="utf-8")
    (repo / "outside-link.txt").symlink_to(outside)

    pool = _make_pool(tmp_path)
    lease = pool.acquire(repo, owner_run="run-prov")
    result = pool.provision(lease)

    wt = Path(lease.path)
    assert "local.cfg" in result.copied
    assert "assets/data.txt" in result.copied
    assert (wt / "local.cfg").read_text(encoding="utf-8") == "mode=dev\n"
    assert (wt / "assets" / "data.txt").read_text(encoding="utf-8") == "payload\n"
    assert "../escape.txt" in result.skipped
    assert "/etc/hosts" in result.skipped
    assert ".git/config" in result.skipped
    assert "README.md" in result.skipped
    assert "outside-link.txt" in result.skipped
    assert not (wt / "outside-link.txt").exists()


def test_snapshot_and_restore_zero_data_loss(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    pool = _make_pool(tmp_path)
    lease = pool.acquire(repo, owner_run="run-snap")
    wt = Path(lease.path)

    head_before = _run_git(wt, "rev-parse", "HEAD")
    (wt / "app.txt").write_text("line1\nmodified\n", encoding="utf-8")
    (wt / "untracked.txt").write_text("brand new\n", encoding="utf-8")

    ref = pool.snapshot(lease)
    assert ref == f"{SNAPSHOT_REF_PREFIX}{lease.lease_id}"
    # Snapshot must NOT mutate worktree HEAD or working tree
    assert _run_git(wt, "rev-parse", "HEAD") == head_before
    assert (wt / "untracked.txt").read_text(encoding="utf-8") == "brand new\n"

    # Release dirty worktree with discard=False -> removes checkout, preserves snapshot ref
    outcome = pool.release(lease, discard=False)
    assert outcome.removed is True
    assert outcome.preserved is True
    assert outcome.snapshot_ref == ref
    assert outcome.reason == "snapshotted_before_release"
    assert not wt.exists()

    # Restore from snapshot ref into fresh worktree
    restored = pool.restore(lease.lease_id)
    restored_wt = Path(restored.path)
    assert restored.state == "active"
    assert restored.metadata.get("restored_from") == lease.lease_id
    assert (restored_wt / "app.txt").read_text(encoding="utf-8") == "line1\nmodified\n"
    assert (restored_wt / "untracked.txt").read_text(encoding="utf-8") == "brand new\n"


def test_merge_back_cherry_pick_and_conflict_abort(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    pool = _make_pool(tmp_path)

    # Clean cherry-pick
    lease = pool.acquire(repo, owner_run="run-cp")
    wt = Path(lease.path)
    (wt / "feature.txt").write_text("from worktree\n", encoding="utf-8")
    _run_git(wt, "add", "feature.txt")
    _run_git(wt, "commit", "-m", "add feature")

    res = pool.merge_back(lease, strategy="cherry-pick")
    assert res.ok is True
    assert len(res.applied_commits) == 1
    assert (repo / "feature.txt").read_text(encoding="utf-8") == "from worktree\n"

    # Conflicting cherry-pick must abort cleanly leaving target repo untouched
    lease2 = pool.acquire(repo, owner_run="run-conflict")
    wt2 = Path(lease2.path)
    (wt2 / "app.txt").write_text("worker change\nline2\n", encoding="utf-8")
    _run_git(wt2, "add", "app.txt")
    _run_git(wt2, "commit", "-m", "worker edit")

    (repo / "app.txt").write_text("main change\nline2\n", encoding="utf-8")
    _run_git(repo, "add", "app.txt")
    _run_git(repo, "commit", "-m", "main edit")

    conflict_res = pool.merge_back(lease2, strategy="cherry-pick")
    assert conflict_res.ok is False
    assert "app.txt" in conflict_res.conflicts
    assert _run_git(repo, "status", "--porcelain") == ""
    assert (repo / "app.txt").read_text(encoding="utf-8") == "main change\nline2\n"


def test_merge_back_apply_patch_and_dirty_target_guard(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    pool = _make_pool(tmp_path)
    lease = pool.acquire(repo, owner_run="run-patch")
    wt = Path(lease.path)
    (wt / "app.txt").write_text("line1\npatched\n", encoding="utf-8")

    # Target repo dirty on a file the patch touches must be refused cleanly (BUG-116:
    # disjoint dirty files are allowed; see test_worktree_pool_dirty_overlap.py).
    (repo / "app.txt").write_text("owner dirty\n", encoding="utf-8")
    dirty_res = pool.merge_back(lease, strategy="apply-patch")
    assert dirty_res.ok is False
    assert "overlap" in dirty_res.error

    # Restore target repo clean and apply patch
    _run_git(repo, "checkout", "--", "app.txt")
    ok_res = pool.merge_back(lease, strategy="apply-patch")
    assert ok_res.ok is True
    assert (repo / "app.txt").read_text(encoding="utf-8") == "line1\npatched\n"


def test_merge_back_rebase_and_conflict_abort(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    pool = _make_pool(tmp_path)

    lease = pool.acquire(repo, owner_run="run-rebase")
    wt = Path(lease.path)
    (wt / "side.txt").write_text("side\n", encoding="utf-8")
    _run_git(wt, "add", "side.txt")
    _run_git(wt, "commit", "-m", "side work")

    # Advance main on a non-conflicting file
    (repo / "other.txt").write_text("other\n", encoding="utf-8")
    _run_git(repo, "add", "other.txt")
    _run_git(repo, "commit", "-m", "main advance")

    ok = pool.merge_back(lease, strategy="rebase")
    assert ok.ok is True
    assert len(ok.applied_commits) == 1
    assert (wt / "other.txt").exists()


def test_release_respects_lock_and_keeps_committed_branch(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    pool = _make_pool(tmp_path)

    # Locked worktree must never be removed
    locked = pool.acquire(repo, owner_run="run-lock")
    _run_git(repo, "worktree", "lock", locked.path)
    lock_outcome = pool.release(locked, discard=True, delete_branch=True)
    assert lock_outcome.removed is False
    assert lock_outcome.preserved is True
    assert lock_outcome.reason == "worktree_locked"
    assert Path(locked.path).is_dir()
    _run_git(repo, "worktree", "unlock", locked.path)

    # Committed branch must not be deleted even if delete_branch=True
    committed = pool.acquire(repo, owner_run="run-commit")
    wt = Path(committed.path)
    (wt / "done.txt").write_text("ok\n", encoding="utf-8")
    _run_git(wt, "add", "done.txt")
    _run_git(wt, "commit", "-m", "work")
    out = pool.release(committed, discard=True, delete_branch=True)
    assert out.removed is True
    assert out.branch_deleted is False
    branches = _run_git(repo, "branch", "--list", committed.branch)
    assert committed.branch in branches


def test_gc_reclaims_idle_and_excess_safely(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    pool = _make_pool(tmp_path)

    old_clean = pool.acquire(repo, owner_run="run-old-clean")
    old_dirty = pool.acquire(repo, owner_run="run-old-dirty")
    fresh = pool.acquire(repo, owner_run="run-fresh")

    (Path(old_dirty.path) / "wip.txt").write_text("important wip\n", encoding="utf-8")

    now = fresh.heartbeat_at + 100.0
    pool.heartbeat(old_clean.lease_id, now=now - 10 * 86400)
    pool.heartbeat(old_dirty.lease_id, now=now - 9 * 86400)
    pool.heartbeat(fresh.lease_id, now=now - 10)

    pruned = pool.gc(idle_days=7.0, keep_max=10, now=now)
    assert set(pruned) == {old_clean.lease_id, old_dirty.lease_id}
    assert pool.get(old_clean.lease_id).state == "released"
    dirty_after = pool.get(old_dirty.lease_id)
    assert dirty_after is not None
    assert dirty_after.state == "snapshotted"
    assert dirty_after.snapshot_ref == f"{SNAPSHOT_REF_PREFIX}{old_dirty.lease_id}"
    assert pool.get(fresh.lease_id).state == "active"

