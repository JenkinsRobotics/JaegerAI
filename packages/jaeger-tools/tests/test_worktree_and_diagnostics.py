"""Tests for isolated Git worktree management and live code_diagnostics tool."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from jaeger_tools import ToolRegistry, WorktreeManager, register_builtin_tools


def _init_temp_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.email", "ci@example.com"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.name", "CI Bot"], cwd=str(repo), check=True)
    (repo / "app.py").write_text("def greet(name: str) -> str:\n    return f'hi {name}'\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=str(repo), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "initial"], cwd=str(repo), check=True)


def test_worktree_create_diff_list_and_remove_outside_repo(tmp_path: Path) -> None:
    repo = tmp_path / "demo_repo"
    wt_base = tmp_path / "external_worktrees"
    _init_temp_repo(repo)

    mgr = WorktreeManager(base_dir=wt_base)
    info = mgr.create(repo, task_name="coder feature fix")
    wt_path = Path(info.path)
    assert wt_path.is_dir()
    assert wt_base.resolve() in wt_path.parents
    assert repo.resolve() not in wt_path.parents
    assert info.branch.startswith("jaeger/wt-coder-feature-fix-")

    # Edit inside worktree — primary checkout must remain untouched!
    (wt_path / "app.py").write_text("def greet(name: str) -> str:\n    return f'hello {name}'\n", encoding="utf-8")
    assert "hi {name}" in (repo / "app.py").read_text(encoding="utf-8")

    diff_res = mgr.diff(wt_path)
    assert "app.py" in diff_res["status"]
    assert "-    return f'hi {name}'" in diff_res["diff"]
    assert "+    return f'hello {name}'" in diff_res["diff"]

    listed = mgr.list_worktrees(repo)
    assert any(Path(e.get("worktree") or "").resolve() == wt_path.resolve() for e in listed)

    with pytest.raises(ValueError, match="local changes"):
        mgr.remove(repo, wt_path, delete_branch=True)
    rm = mgr.remove(repo, wt_path, delete_branch=True, discard_changes=True)
    assert rm["ok"] is True
    assert rm["branch_deleted"] is True
    assert not wt_path.exists()

    # Refusing to remove primary repo checkout
    with pytest.raises(ValueError):
        mgr.remove(repo, repo)


def test_code_diagnostics_tool_catches_syntax_error_and_passes_clean_file(tmp_path: Path) -> None:
    reg = ToolRegistry(workspace=tmp_path)
    register_builtin_tools(reg, workspace=tmp_path, include_macos=False)

    clean = tmp_path / "clean.py"
    clean.write_text("def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")
    ok_res = reg.execute("code_diagnostics", {"path": "clean.py"})
    assert ok_res.ok, ok_res.error
    ok_data = json.loads(ok_res.output)
    assert ok_data["ok"] is True
    assert ok_data["errors"] == []

    broken = tmp_path / "broken.py"
    broken.write_text("def bad(:\n    pass\n", encoding="utf-8")
    bad_res = reg.execute("code_diagnostics", {"path": "broken.py"})
    assert bad_res.ok, bad_res.error
    bad_data = json.loads(bad_res.output)
    assert bad_data["ok"] is False
    assert len(bad_data["errors"]) >= 1
