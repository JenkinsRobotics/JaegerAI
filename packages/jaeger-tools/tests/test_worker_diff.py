"""A managed diff never forwards command strings or arbitrary refs to Git."""

import subprocess
from pathlib import Path

import pytest
from jaeger_tools.worktree import WorktreeManager


def test_only_literal_managed_diff(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)

    git("init")
    for name in ("a", "b"):
        (repo / name).write_text("old\n")
    git("add", "a", "b")
    git("-c", "user.name=test", "-c", "user.email=test@example.invalid",
        "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", "commit", "-m", "base")
    manager = WorktreeManager(base_dir=tmp_path / "workers")

    worker = Path(manager.create(repo).path)
    (repo / "a").write_text("private\n")
    (worker / "a").write_text("changed\n")
    (worker / "b").write_text("unrelated\n")
    result = manager.worker_diff(worker, "git diff --no-ext-diff -- a")
    assert "+changed" in result and "private" not in result and "unrelated" not in result
    assert manager.worker_diff(repo, "git diff") is None
    for cmd in ("git diff HEAD~1", "git diff -- a; pwd", "git diff -- a | cat", "git diff -- :/a"):
        assert manager.worker_diff(worker, cmd) is None
    for target in ("../a", "/a"):
        with pytest.raises(ValueError):
            manager.worker_diff(worker, "git diff -- " + target)
    (worker / ".git").write_text("gitdir: /invalid")
    with pytest.raises(ValueError):
        manager.worker_diff(worker, "git diff")
