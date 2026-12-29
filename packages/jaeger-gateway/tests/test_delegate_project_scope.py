"""Exercise the real delegation tool and filesystem in disposable projects."""

import sqlite3
import subprocess
from pathlib import Path

import pytest
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.runtime_modules.worker_activity import worker_activity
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


@pytest.mark.parametrize("fault", ["before", "after", "persistent", "rebound"])
def test_retry_only_delivery_to_the_original_chat(projects, fault, monkeypatch):
    rt, project, model = projects
    sid = _TRUSTED_SUPERVISED_SESSION.get()
    append = rt.store.append_message
    attempts = []

    def flaky(session, role, content, **options):
        if session == sid and options.get("metadata", {}).get("source") == "subagent_handoff":
            attempts.append(session)
            if fault == "persistent" or (fault == "before" and len(attempts) == 1):
                raise sqlite3.OperationalError("database is locked")
            if fault == "rebound":
                rt.store.update_session_preferences(sid, model=None, workspace=str(rt.workspace))
            if fault == "after" and len(attempts) == 1:
                append(session, role, content, **options)
                raise sqlite3.OperationalError("lost commit acknowledgement")
        return append(session, role, content, **options)

    monkeypatch.setattr(rt.store, "append_message", flaky)
    handle = rt._delegate_task(task="Write proof.txt")
    aid = handle["agent_id"]
    result = rt.subagents.await_result(aid, timeout=10)
    assert result["status"] == "completed"
    assert len(model.calls) == 2 and (project / "proof.txt").read_text() == "child"
    messages = [m for m in rt.store.list_messages(sid) if m["metadata"].get("agent_id") == aid]
    row = next(agent for agent in worker_activity(rt)["subagents"] if agent["agent_id"] == aid)
    if fault in {"before", "after"}:
        assert len(messages) == 1
        assert not row.get("delivery_incomplete") and not result.get("delivery_failures")
    else:
        assert not messages
        assert row["delivery_incomplete"] and result["delivery_failures"] == ["callback"]
        assert not any(e["payload"].get("agent_id") == aid for e in rt.hub.replay_after(sid))
    assert len(attempts) == (1 if fault == "rebound" else 2)


@pytest.mark.parametrize("task", ["Write proof.txt", "Create proof.txt.", "Please save proof.txt."])
def test_dispatch_receipt_tells_the_lead_to_yield_without_polling(projects, task):
    rt, _, _ = projects
    handle = rt._delegate_task(task=task)
    rt.subagents.await_result(handle["agent_id"], timeout=10)
    note = handle["message"].lower()
    assert "end your turn" in note and "do not poll" in note
    assert "delegate_status" not in note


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


def test_profile_reaches_worker_without_roster_or_write_access(projects):
    rt, project, model = projects
    roster = list(rt.bot_roster.list_bots())
    with pytest.raises(ValueError):
        rt._delegate_task(task='Review', profile_id='unknown', wait=True)
    with pytest.raises(ValueError):
        rt._delegate_task(task='Review', profile_id='review', role='worker', wait=True)
    assert not model.calls
    rt._delegate_task(task='Review only', profile_id='review', read_only=True, wait=True)
    assert 'Rank findings by impact' in str(model.calls[0])
    assert not (project / 'proof.txt').exists()
    assert list(rt.bot_roster.list_bots()) == roster
    meta = next(m for m in rt._subagent_meta.values() if m.get('work_profile'))
    assert meta['implicit_role'] and meta['work_profile']['version'] == 1
