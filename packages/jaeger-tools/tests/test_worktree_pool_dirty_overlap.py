"""BUG-116 regression tests for WorktreePool.merge_back with a dirty target checkout."""
from __future__ import annotations

import importlib.util
from types import ModuleType

from pathlib import Path

from jaeger_tools.worktree_pool import WorktreePool


def _load_sibling(name: str) -> ModuleType:
    """Load a sibling test module by path so collection works under --import-mode=importlib."""
    spec = importlib.util.spec_from_file_location(f"_sibling_{name}", Path(__file__).with_name(f"{name}.py"))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_pool_helpers = _load_sibling("test_worktree_pool")
_init_repo = _pool_helpers._init_repo
_make_pool = _pool_helpers._make_pool
_run_git = _pool_helpers._run_git


def _lease_with_commit(pool: WorktreePool, repo: Path, owner: str, rel: str, content: str):
    lease = pool.acquire(repo, owner_run=owner)
    wt = Path(lease.path)
    (wt / rel).write_text(content, encoding="utf-8")
    _run_git(wt, "add", rel)
    _run_git(wt, "commit", "-m", f"{owner} edit")
    return lease


def test_merge_back_cherry_pick_allows_disjoint_dirty_target(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    pool = _make_pool(tmp_path)
    lease = _lease_with_commit(pool, repo, "disjoint-cp", "feature.txt", "from worktree\n")
    (repo / "README.md").write_text("owner dirty\n", encoding="utf-8")
    (repo / "notes.txt").write_text("untracked owner\n", encoding="utf-8")
    res = pool.merge_back(lease, strategy="cherry-pick")
    assert res.ok is True, res.error
    assert (repo / "feature.txt").read_text(encoding="utf-8") == "from worktree\n"
    assert (repo / "README.md").read_text(encoding="utf-8") == "owner dirty\n"
    assert (repo / "notes.txt").read_text(encoding="utf-8") == "untracked owner\n"


def test_merge_back_cherry_pick_allows_disjoint_staged_target(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    pool = _make_pool(tmp_path)
    lease = _lease_with_commit(pool, repo, "staged-cp", "feature.txt", "from worktree\n")
    (repo / "README.md").write_text("owner staged\n", encoding="utf-8")
    _run_git(repo, "add", "README.md")
    res = pool.merge_back(lease, strategy="cherry-pick")
    assert res.ok is True, res.error
    assert _run_git(repo, "status", "--porcelain") == "M  README.md"
    assert (repo / "feature.txt").read_text(encoding="utf-8") == "from worktree\n"


def test_merge_back_cherry_pick_refuses_overlapping_dirty_target(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    pool = _make_pool(tmp_path)
    lease = _lease_with_commit(pool, repo, "overlap-cp", "app.txt", "worker\nline2\n")
    (repo / "app.txt").write_text("owner dirty\nline2\n", encoding="utf-8")
    head = _run_git(repo, "rev-parse", "HEAD")
    res = pool.merge_back(lease, strategy="cherry-pick")
    assert res.ok is False
    assert "overlap" in res.error and "app.txt" in res.error
    assert (repo / "app.txt").read_text(encoding="utf-8") == "owner dirty\nline2\n"
    assert _run_git(repo, "rev-parse", "HEAD") == head


def test_merge_back_apply_patch_allows_disjoint_and_refuses_overlap(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    pool = _make_pool(tmp_path)
    lease = pool.acquire(repo, owner_run="patch-disjoint")
    (Path(lease.path) / "app.txt").write_text("line1\npatched\n", encoding="utf-8")
    (repo / "README.md").write_text("owner dirty\n", encoding="utf-8")
    res = pool.merge_back(lease, strategy="apply-patch")
    assert res.ok is True, res.error
    assert (repo / "app.txt").read_text(encoding="utf-8") == "line1\npatched\n"
    assert (repo / "README.md").read_text(encoding="utf-8") == "owner dirty\n"

    repo2 = _init_repo(tmp_path, "demo-repo-2")
    lease2 = pool.acquire(repo2, owner_run="patch-overlap")
    (Path(lease2.path) / "app.txt").write_text("line1\npatched\n", encoding="utf-8")
    (repo2 / "app.txt").write_text("owner dirty\n", encoding="utf-8")
    res2 = pool.merge_back(lease2, strategy="apply-patch")
    assert res2.ok is False
    assert "overlap" in res2.error
    assert (repo2 / "app.txt").read_text(encoding="utf-8") == "owner dirty\n"
