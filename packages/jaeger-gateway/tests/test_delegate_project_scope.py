"""Exercise the real delegation tool and filesystem in disposable projects."""

import subprocess
from pathlib import Path

import pytest
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.sse_middleware import _TRUSTED_SUPERVISED_SESSION
from jaeger_models import ReplayModel


@pytest.fixture
def projects(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(key, raising=False)
    default = tmp_path / "default"
    project = tmp_path / "focused"
    default.mkdir()
    project.mkdir()
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=default)
    session = rt.store.create_session(workspace=str(project))
    token = _TRUSTED_SUPERVISED_SESSION.set(session["session_id"])
    model = ReplayModel(
        [
            {
                "content": "",
                "tool_calls": [
                    {
                        "id": "write",
                        "name": "write_file",
                        "arguments": {"path": "proof.txt", "content": "child"},
                    }
                ],
            },
            {"content": "done"},
        ]
    )
    rt._background_model = lambda *, is_autonomous=False, routing_snapshot=None: model
    try:
        yield rt, project, model
    finally:
        _TRUSTED_SUPERVISED_SESSION.reset(token)
        rt.close()


def test_worker_uses_project_from_originating_chat(projects):
    rt, project, _ = projects
    rt._delegate_task(task="Write proof.txt", wait=True)
    assert not (rt.workspace / "proof.txt").exists()
    assert (project / "proof.txt").read_text() == "child"


def test_direct_turn_stops_if_its_project_moves(projects):
    rt, project, model = projects
    project.rename(project.with_name("moved"))
    sid = _TRUSTED_SUPERVISED_SESSION.get()
    rt.model = model
    generation = rt.hub.open_generation(sid, request_id="moved-project")
    with pytest.raises(RuntimeError, match="workspace"):
        rt._execute_turn(sid, "Write proof.txt", generation, rt.hub)
    assert not model.calls
    assert not (rt.workspace / "proof.txt").exists()


def test_isolated_worker_returns_branch_and_keeps_both_checkouts_clean(projects):
    rt, project, _ = projects
    subprocess.run(["git", "init", "-q"], cwd=project, check=True)
    (project / "proof.txt").write_text("original")
    subprocess.run(["git", "add", "proof.txt"], cwd=project, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "user.name=Fixture",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-qm",
            "fixture",
        ],
        cwd=project,
        check=True,
    )
    result = rt._delegate_task(task="Write proof.txt", wait=True, isolate_worktree=True)
    assert not (rt.workspace / "proof.txt").exists()
    assert (project / "proof.txt").read_text() == "original"
    checkout = result["worktree"]
    assert (Path(checkout["path"]) / "proof.txt").read_text() == "child"
    assert checkout["branch"].startswith("jaeger/wt-")
    assert "+child" in checkout["diff_preview"]


@pytest.mark.parametrize("missing", [False, True])
def test_unavailable_isolation_never_spawns_in_default_checkout(projects, missing):
    rt, project, model = projects
    if missing:
        project.rename(project.with_name("moved"))
    with pytest.raises(RuntimeError, match="workspace|worktree"):
        rt._delegate_task(
            task="Write proof.txt", wait=True, isolate_worktree=not missing
        )
    assert not model.calls
    assert not (rt.workspace / "proof.txt").exists()
    assert not (project / "proof.txt").exists()


@pytest.mark.parametrize("wait", [True, False])
def test_worker_claim_cannot_hide_missing_output_from_lead(projects, wait):
    rt, project, _ = projects
    claim = ReplayModel([{"content": "File saved."}] * 3)
    rt._background_model = lambda *, is_autonomous=False, routing_snapshot=None: claim
    response = rt._delegate_task(task="Create proof.txt.", wait=wait)
    aid = response["agent_id"]
    result = rt.subagents.await_result(aid, timeout=5)
    assert result["verdict"] == "incomplete"
    assert not (project / "proof.txt").exists()
    for report in [
        rt._delegate_status(agent_id=aid, wait=True, drain_inbox=False),
        rt._delegate_status(agent_id=aid, wait=False, drain_inbox=False),
        *([response] if wait else []),
    ]:
        assert report["status"] == "failed" and report["verdict"] == "incomplete"
        assert "proof.txt" in report["error"]
        assert report["verification"]["issues"]
    sid = _TRUSTED_SUPERVISED_SESSION.get()
    events = [e["event"] for e in rt.hub.replay_after(sid) if e["payload"].get("agent_id") == aid]
    assert "subagent.failed" in events and "subagent.completed" not in events
    if not wait:
        handoff = [m for m in rt.store.list_messages(sid) if m["metadata"].get("agent_id") == aid]
        assert handoff[-1]["metadata"]["verification"]["issues"]
        assert "File saved." not in handoff[-1]["content"]


def test_missing_default_workspace_is_not_silently_recreated(projects):
    rt, _, model = projects
    rt.workspace.rename(rt.workspace.with_name("moved-default"))
    token = _TRUSTED_SUPERVISED_SESSION.set(None)
    try:
        with pytest.raises(RuntimeError, match="workspace"):
            rt._delegate_task(task="Write proof.txt.", wait=True)
        assert not model.calls and not rt.workspace.exists()
    finally:
        _TRUSTED_SUPERVISED_SESSION.reset(token)
