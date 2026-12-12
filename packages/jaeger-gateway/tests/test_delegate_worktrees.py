"""Real worker filesystem, control and review against throwaway repositories."""

import subprocess
import threading
from pathlib import Path

import pytest
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.sse_middleware import _TRUSTED_SUPERVISED_SESSION
from jaeger_models import ReplayModel
from jaeger_tools import WorktreeManager


def git(repo, *args, expected=0):
    result = subprocess.run(
        [
            "git",
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        cwd=repo,
        check=False,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == expected, result.stderr
    return result.stdout.strip()


def dirty_repo(path):
    path.mkdir(parents=True)
    git(path, "init", "-q")
    (path / "proof.txt").write_text("original\n")
    (path / "staged.txt").write_text("original\n")
    git(path, "add", ".")
    git(path, "commit", "-qm", "base")
    (path / "proof.txt").write_text("staged\n")
    (path / "staged.txt").write_text("keep staged\n")
    git(path, "add", ".")
    (path / "proof.txt").write_text("working\n")
    (path / "untracked notes").write_text("private\n")
    return path


def owner_snapshot(path):
    return {
        name: (path / name).read_bytes()
        for name in (
            ".git/index",
            ".git/HEAD",
            "proof.txt",
            "staged.txt",
            "untracked notes",
        )
    }


class WritingWorker(ReplayModel):
    """Park after a real write so concurrent operation and cancellation are observable."""

    def __init__(self, marker, arrived, release):
        self.arrived = arrived
        self.release = release
        super().__init__(
            [
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "writer",
                            "name": "write_file",
                            "arguments": {
                                "path": "proof.txt",
                                "content": f"{marker}\n",
                            },
                        }
                    ],
                },
                {"content": "done"},
            ],
            model_id="fixture/test",
        )

    def complete(self, messages, **kwargs):
        if self.calls:
            self.arrived.set()
            if not self.release.wait(15):
                raise TimeoutError("Worker was not released")
        return super().complete(messages, **kwargs)


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    for key in ("HOME", "USERPROFILE", "JAEGER_HOME"):
        monkeypatch.setenv(key, str(tmp_path))
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    workspace = tmp_path / "default"
    workspace.mkdir()
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=workspace)
    release = threading.Event()
    try:
        yield rt, release
    finally:
        release.set()
        rt.close()


def launch(rt, repo):
    session = rt.store.create_session(workspace=str(repo))
    token = _TRUSTED_SUPERVISED_SESSION.set(session["session_id"])
    try:
        return rt._delegate_task(
            task="Write proof.txt", wait=False, isolate_worktree=True
        )
    finally:
        _TRUSTED_SUPERVISED_SESSION.reset(token)


@pytest.mark.parametrize("same_project", [False, True])
def test_two_workers_preserve_dirty_owner_index_and_report_real_conflict(
    tmp_path, runtime, same_project
):
    rt, release = runtime
    first = dirty_repo(tmp_path / "one" / "project")
    second = first if same_project else dirty_repo(tmp_path / "two" / "project")
    snapshots = {repo: owner_snapshot(repo) for repo in (first, second)}
    arrivals = [threading.Event(), threading.Event()]
    models = iter(
        WritingWorker(f"worker-{i}", arrived, release)
        for i, arrived in enumerate(arrivals)
    )
    rt._background_model = lambda **_: next(models)
    jobs = []
    try:
        for i, repo in enumerate((first, second)):
            jobs.append(launch(rt, repo))
            assert arrivals[i].wait(5), rt.subagents.get_agent(jobs[-1]["agent_id"])
        paths = [Path(job["worktree"]["path"]) for job in jobs]
        assert len(set(paths)) == 2
        assert len({job["worktree"]["branch"] for job in jobs}) == 2
        for i, (repo, path, job) in enumerate(
            zip((first, second), paths, jobs, strict=True)
        ):
            assert (path / "proof.txt").read_text() == f"worker-{i}\n"
            assert git(path, "branch", "--show-current") == job["worktree"]["branch"]
            assert job["worktree"]["repo_root"] == str(repo.resolve())
            assert not (path / "untracked notes").exists()
            assert owner_snapshot(repo) == snapshots[repo]
    finally:
        release.set()
    for job in jobs:
        assert (
            rt.subagents.await_result(job["agent_id"], timeout=10)["status"]
            == "completed"
        )
        assert (
            "Review overlapping owner changes: proof.txt"
            in rt._subagent_meta[job["agent_id"]]["worktree"]["diff_preview"]
        )
    manager = WorktreeManager()
    for i, (repo, path) in enumerate(zip((first, second), paths, strict=True)):
        git(path, "add", "proof.txt")
        git(path, "commit", "-qm", "worker update")
        report = manager.diff(path, repo_path=repo)
        assert f"+worker-{i}" in report["diff"] and "-original" in report["diff"]
        assert report["owner_overlaps"] == ["proof.txt"] and not report["conflicts"]
    if same_project:
        git(
            paths[0],
            "merge",
            "--no-commit",
            "--no-ff",
            jobs[1]["worktree"]["branch"],
            expected=1,
        )
        conflict = manager.diff(paths[0], repo_path=first)
        assert conflict["conflicts"] == ["proof.txt"]
        assert "Unresolved merge conflicts" in conflict["status"]
        with pytest.raises(ValueError, match="local changes"):
            manager.remove(first, paths[0])
        git(paths[0], "merge", "--abort")
    else:
        with pytest.raises(ValueError, match="different project"):
            manager.diff(paths[1], repo_path=first)
    for repo, path, job in zip((first, second), paths, jobs, strict=True):
        with pytest.raises(ValueError, match="commits"):
            manager.remove(repo, path, delete_branch=True)
        assert manager.remove(repo, path)["ok"]
        assert not path.exists()
        assert git(repo, "rev-parse", job["worktree"]["branch"])
        assert owner_snapshot(repo) == snapshots[repo]
    assert not (rt.workspace / "proof.txt").exists()


def test_stop_preserves_partial_worker_files_for_review_after_reopen(tmp_path, runtime):
    rt, release = runtime
    repo = dirty_repo(tmp_path / "project")
    before = owner_snapshot(repo)
    arrived = threading.Event()
    rt._background_model = lambda **_: WritingWorker("partial", arrived, release)
    job = launch(rt, repo)
    try:
        assert arrived.wait(5)
        assert rt._message_subagent(
            agent_id=job["agent_id"], kind="abort", message="Stop"
        )["ok"]
    finally:
        release.set()
    assert (
        rt.subagents.await_result(job["agent_id"], timeout=10)["status"] == "cancelled"
    )
    path = Path(job["worktree"]["path"])
    manager = WorktreeManager()
    assert "+partial" in manager.diff(path, repo_path=repo)["diff"]
    with pytest.raises(ValueError, match="local changes"):
        manager.remove(repo, path)
    assert (path / "proof.txt").read_text() == "partial\n"
    assert manager.remove(repo, path, delete_branch=True, discard_changes=True)[
        "branch_deleted"
    ]
    assert owner_snapshot(repo) == before
