"""Exercise cleanup and review on disposable repositories with hostile path aliases."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from jaeger_tools import ToolRegistry, WorktreeManager, register_builtin_tools


def git(repo, *args):
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    ).stdout.strip()


@pytest.fixture
def project(tmp_path, monkeypatch):
    for key in list(os.environ):
        if key.upper().startswith("GIT_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    repo = tmp_path / "my project"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.name", "Fixture")
    git(repo, "config", "user.email", "test@example.invalid")
    (repo / "a.txt").write_text("owner\n")
    (repo / ".gitignore").write_text("ignored.txt\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "first")
    return repo, WorktreeManager()


def test_rejects_foreign_worktrees_nested_repos_and_path_aliases(project, tmp_path):
    repo, manager = project
    child = repo / "subfolder"
    child.mkdir()
    with pytest.raises(RuntimeError, match="root"):
        manager.create(child)
    with pytest.raises(ValueError, match="outside"):
        WorktreeManager(base_dir=child).create(repo)
    root_alias = tmp_path / "alias"
    root_alias.symlink_to(repo, target_is_directory=True)
    with pytest.raises(RuntimeError, match="root"):
        manager.create(root_alias)
    linked = tmp_path / "owned by user"
    git(repo, "worktree", "add", "-b", "user-checkout", str(linked))
    (linked / "personal.txt").write_text("keep")
    with pytest.raises(ValueError, match="managed"):
        manager.remove(repo, linked, delete_branch=True, discard_changes=True)
    assert (linked / "personal.txt").read_text() == "keep"
    info = manager.create(repo)
    worker = Path(info.path)
    alias = worker.parent / "link"
    alias.symlink_to(worker, target_is_directory=True)
    with pytest.raises(ValueError, match="aliases"):
        manager.remove(repo, alias)
    with pytest.raises(ValueError, match="aliases"):
        manager.diff(alias, repo_path=repo)
    nested = worker / "independent"
    nested.mkdir()
    git(nested, "init", "-q")
    (nested / "notes").write_text("keep")
    with pytest.raises(ValueError, match="nested"):
        manager.remove(repo, worker, discard_changes=True)
    assert (nested / "notes").read_text() == "keep"


def test_git_worktree_tool_protects_unreviewed_files_and_links(project, tmp_path):
    repo, manager = project
    registry = ToolRegistry(workspace=repo)
    register_builtin_tools(registry, workspace=repo, include_macos=False)
    info = manager.create(repo)
    worker = Path(info.path)
    other = tmp_path / "other"
    other.mkdir()
    git(other, "init", "-q")
    (other / "secret").write_text("do not include")
    (worker / "shortcut").symlink_to(other / "secret")
    (worker / "new file").write_text("new text\n")
    (worker / "ignored.txt").write_text("owner cache")
    report = manager.diff(worker, repo_path=repo)
    assert "+new text" in report["diff"] and "do not include" not in report["diff"]
    assert report["changed_paths"] == ["new file", "shortcut"]
    assert manager.diff(worker, max_chars=10)["truncated"]
    assert not registry.execute(
        "git_worktree", {"action": "diff", "worktree_path": str(other)}
    ).ok
    assert not registry.execute(
        "git_worktree",
        {
            "action": "remove",
            "worktree_path": info.path,
            "delete_branch": True,
            "discard_changes": True,
        },
    ).ok
    assert (worker / "ignored.txt").read_text() == "owner cache"
    (worker / "new file").unlink()
    (worker / "shortcut").unlink()
    with pytest.raises(ValueError, match="local changes"):
        manager.remove(repo, worker)
    assert (other / "secret").read_text() == "do not include"


def test_safe_undo_and_cleanup_preserve_primary_index_and_unrelated_registrations(
    project, tmp_path, monkeypatch
):
    repo, manager = project
    parked = tmp_path / "parked"
    git(repo, "worktree", "add", "-b", "user-parked", str(parked))
    parked.rename(tmp_path / "detached drive")
    before = (repo / ".git/index").read_bytes()
    with monkeypatch.context() as context:
        context.setenv("GIT_INDEX_FILE", str(repo / ".git/index"))
        context.setenv("GIT_DIR", str(tmp_path / "wrong"))
        context.setenv("GIT_WORK_TREE", str(repo))
        info = manager.create(repo, task_name="Undo me")
    worker = Path(info.path)
    (worker / "a.txt").write_text("first worker edit\n")
    git(worker, "add", "a.txt")
    (worker / "a.txt").write_text("second worker edit\n")
    assert manager.diff(worker)["changed_paths"] == ["a.txt"]
    with pytest.raises(ValueError, match="local changes"):
        manager.remove(repo, worker)
    git(worker, "restore", "--source=HEAD", "--staged", "--worktree", "--", "a.txt")
    assert not manager.diff(worker)["changed_paths"]
    assert manager.remove(repo, worker, delete_branch=True)["branch_deleted"]
    assert (repo / ".git/index").read_bytes() == before
    assert "refs/heads/user-parked" in {
        row.get("branch") for row in manager.list_worktrees(repo)
    }
    assert not git(repo, "branch", "--list", info.branch)


def test_linked_cache_and_repository_config_do_not_redirect_checkout(project, tmp_path):
    repo, manager = project
    other = tmp_path / "elsewhere"
    other.mkdir()
    manager.base_dir.mkdir(parents=True)
    alias = manager.base_dir / repo.name
    alias.symlink_to(other, target_is_directory=True)
    with pytest.raises(ValueError, match="unlinked"):
        manager.create(repo)
    assert not list(other.iterdir())
    alias.unlink()
    git(repo, "config", "filter.example.smudge", "cat")
    with pytest.raises(RuntimeError, match="configuration"):
        manager.create(repo)
    assert not git(repo, "branch", "--list", "jaeger/*")
