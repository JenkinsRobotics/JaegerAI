"""Unit tests for scripts/check_repo_hygiene.py."""

from __future__ import annotations

import subprocess
from pathlib import Path

from scripts import check_repo_hygiene as crh


def test_repo_has_zero_tracked_cache_junk() -> None:
    assert crh.find_tracked_offenders(crh.REPO_ROOT) == []


def test_detects_tracked_and_worktree_junk_in_temp_repo(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "test"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True)

    cache_file = tmp_path / "pkg" / "__pycache__" / "mod.cpython-312.pyc"
    cache_file.parent.mkdir(parents=True)
    cache_file.write_bytes(b"pyc")
    subprocess.run(["git", "add", "-f", str(cache_file.relative_to(tmp_path))], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "add junk"], cwd=tmp_path, check=True)

    ruff_dir = tmp_path / ".ruff_cache" / "entry"
    ruff_dir.parent.mkdir(parents=True)
    ruff_dir.write_text("x", encoding="utf-8")

    tracked = crh.find_tracked_offenders(tmp_path)
    assert len(tracked) == 1
    assert "__pycache__" in tracked[0]

    worktree = crh.find_worktree_offenders(tmp_path)
    assert any(".ruff_cache" in line for line in worktree)
    assert crh.main(["--repo-root", str(tmp_path)]) == 1
