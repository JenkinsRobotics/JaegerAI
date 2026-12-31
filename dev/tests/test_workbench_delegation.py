"""Script only the providers. Exercise the actual Gateway, worker loops, Git and processes."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import threading
import uuid
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway.contracts import CANONICAL_WS_PATH
from jaeger_gateway.runtime import MAIN_CHAT_SESSION_ID, ModularGatewayRuntime
from jaeger_models import CallableModel
from jaeger_tools import WorktreeManager

BASE = """def total(a, b):
    return a - b
"""
CHECKS = """import sys
from operations import total

assert total(3, 4) == 7, 'ordinary input failed'
print('ordinary passed')
if 'signed' in sys.argv:
    value = total(-5, 1)
    print(f'signed result = {value}')
    assert value == -4, 'negative input failed'
    print('signed passed')
"""
SMOKE = "python3 -B checks.py"


def git(repo, *args):
    return subprocess.run(
        [
            "git",
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "-c",
            f"core.hooksPath={os.devnull}",
            *args,
        ],
        cwd=repo,
        check=True,
        capture_output=True,
        timeout=15,
        text=True,
    ).stdout


@pytest.fixture
def gateway(tmp_path, monkeypatch):
    for key in tuple(os.environ):
        if key.startswith(("GIT_", "JAEGER_")):
            monkeypatch.delenv(key)
    for key in ("HOME", "USERPROFILE", "JAEGER_HOME"):
        monkeypatch.setenv(key, str(tmp_path))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", "1")
    monkeypatch.setenv("JAEGER_DISABLE_INTEGRATIONS", "1")
    monkeypatch.setenv("JAEGER_ALL_TOOLS", "1")
    monkeypatch.setenv("JAEGER_APPROVAL_TIMEOUT_S", "8")
    monkeypatch.setenv("JAEGER_AUTONOMY_MODE", "full_access")
    monkeypatch.setenv("JAEGER_AUTO_RECOVERY_CYCLES", "0")
    project = tmp_path / "project"
    project.mkdir()
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=project)
    try:
        yield rt
    finally:
        for agent in rt.subagents.list_agents(include_completed=False):
            rt.subagents.cancel(agent["agent_id"])
        rt.close()


def make_project(project):
    git(project, "init", "-q")
    (project / "operations.py").write_text(BASE)
    (project / "checks.py").write_text(CHECKS)
    (project / "owner.txt").write_text("original")
    git(project, "add", ".")
    git(project, "commit", "-qm", "base")
    (project / "owner.txt").write_text("staged")
    git(project, "add", "owner.txt")
    (project / "owner.txt").write_text("unstaged")
    (project / "notes.txt").write_text("private")


def snapshot(repo):
    return {
        name: (repo / name).read_bytes()
        for name in (
            ".git/index",
            ".git/HEAD",
            "owner.txt",
            "notes.txt",
            "operations.py",
            "checks.py",
        )
    }


def tool(call_id, tool_name, **args):
    return {
        "content": "",
        "tool_calls": [{"id": call_id, "name": tool_name, "arguments": args}],
    }


def _is_compaction_summary_request(messages):
    if len(messages) != 1 or messages[0].get("role") != "user":
        return False
    content = str(messages[0].get("content") or "")
    return content.startswith("Update the running engineering handoff summary") or (
        "## Goal & Constraints" in content and "## Exact Next Step" in content
    )


def provider(role, script):
    """Drive a bounded script with only the messages visible to that worker."""
    step = 0

    def complete(messages, _options):
        nonlocal step
        # Context compaction asks the same model for a handoff summary. That side
        # request is not a scripted turn, so it must not advance the script step
        # (otherwise the script sees step 4 where it asserts step 3).
        if _is_compaction_summary_request(messages):
            return {"content": ""}
        step += 1
        return script(step, messages)

    return CallableModel(f"fixture/{role}", complete)


def latest(messages, name):
    row = next(m for m in reversed(messages) if m.get("role") == "tool")
    assert row["name"] == name, row
    return row["content"]


@pytest.mark.parametrize("defective", [False, True], ids=["correct", "false-positive"])
def test_worker_reviews_actual_patch_in_separate_checkout(gateway, defective):
    rt = gateway
    repo = rt.workspace
    make_project(repo)
    before = snapshot(repo)
    sid = rt.store.create_session(workspace=str(repo))["session_id"]
    ready, reviewed = threading.Event(), threading.Event()
    jobs = {}
    proof = {}
    candidate = BASE.replace("a - b", "abs(a + b)" if defective else "a + b")

    def editor(step, messages):
        if step == 1:
            return tool("baseline", "shell", command=SMOKE)
        if step == 2:
            proof["before"] = latest(messages, "shell")
            return tool("edit", "write_file", path="operations.py", content=candidate)
        if step == 3:
            return tool("smoke", "shell", command=SMOKE)
        assert step == 4
        proof["smoke"] = latest(messages, "shell")
        ready.set()
        assert reviewed.wait(20), "Reviewer never finished"
        return {"content": "Smoke test passed. I consider the fix ready."}

    def reviewer(step, messages):
        if step == 1:
            task = next(m["content"] for m in messages if m["role"] == "user")
            patch = task.split("BEGIN PATCH\n", 1)[1].split("END PATCH", 1)[0]
            proof["received"] = patch
            return tool("apply", "apply_patch", path="operations.py", patch=patch)
        if step == 2:
            proof["applied"] = latest(messages, "apply_patch")
            return tool(
                "inspect", "shell", command="git diff --no-ext-diff -- operations.py"
            )
        if step == 3:
            proof["inspected"] = latest(messages, "shell")
            return tool("repeat", "shell", command=SMOKE)
        if step == 4:
            proof["repeated"] = latest(messages, "shell")
            return tool("edge", "shell", command=SMOKE + " signed")
        if step == 5:
            proof["signed"] = latest(messages, "shell")
            return tool(
                "diagnose",
                "shell",
                command="python3 -B -c 'from operations import total; print(total(-5, 1))'",
            )
        assert step == 6
        proof["actual"] = latest(messages, "shell")
        reviewed.set()
        passed = "signed passed" in proof["signed"] and proof["actual"] == "-4"
        verdict = "Accept" if passed else "Reject"
        changed = next(
            line[1:].strip()
            for line in proof["inspected"].splitlines()
            if line.startswith("+ ")
        )
        return {
            "content": f"{verdict} `{changed}`. Expected -4, got {proof['actual']}. {proof['signed']}"
        }

    def lead(step, messages):
        if step == 1:
            return tool(
                "dispatch-edit",
                "delegate_task",
                role="editor",
                task="Repair the total calculation.",
                isolate_worktree=True,
            )
        if step == 2:
            jobs["editor"] = json.loads(latest(messages, "delegate_task"))
            assert ready.wait(10), "Editor never ran its smoke test"
            return tool(
                "capture",
                "git_worktree",
                action="diff",
                worktree_path=jobs["editor"]["worktree"]["path"],
            )
        if step == 3:
            report = json.loads(latest(messages, "git_worktree"))
            assert report["changed_paths"] == ["operations.py"]
            assert not report["truncated"]
            proof["sent"] = report["diff"]
            return tool(
                "dispatch-review",
                "delegate_task",
                role="checker",
                isolate_worktree=True,
                task="Inspect the patch. Rerun ordinary and signed inputs.\nBEGIN PATCH\n"
                + report["diff"]
                + "\nEND PATCH",
            )
        assert step == 4
        jobs["checker"] = json.loads(latest(messages, "delegate_task"))
        return {"content": "Assigned the repair and independent review."}

    def compare(step, messages):
        if step == 1:
            return tool(
                "check",
                "delegate_status",
                agent_id=jobs["checker"]["agent_id"],
                wait=True,
                drain_inbox=False,
            )
        if step == 2:
            proof["checker"] = json.loads(latest(messages, "delegate_status"))
            return tool(
                "edit-status",
                "delegate_status",
                agent_id=jobs["editor"]["agent_id"],
                wait=True,
                drain_inbox=False,
            )
        assert step == 3
        proof["editor"] = json.loads(latest(messages, "delegate_status"))
        summary = proof["checker"]["content"]
        conclusion = (
            "Disagreement. Hold for correction."
            if summary.startswith("Reject")
            else "Both agree."
        )
        return {
            "content": f"{conclusion} Editor reported smoke success. Checker reported {summary} Other inputs remain untested."
        }

    models = iter([provider("editor", editor), provider("checker", reviewer)])
    rt._background_model = lambda **_: next(models)
    rt.model = provider("lead", lead)
    try:
        _, turn = rt.coordinator.submit(
            sid,
            "Arrange a repair and independent review.",
            owner_schedule_proposal_allowed=True,
        )
        dispatch = turn.result(timeout=35)
        assert dispatch["verdict"] == "complete", (dispatch, proof)
        assert dispatch["content"] == "Assigned the repair and independent review."
        assert len(jobs) == 2, (dispatch, proof)
        # Both delegates must have launched before the lead model is swapped:
        # BackgroundRoute.validate rejects a launch once rt.model is no longer
        # the captured lead (Inherited model selection changed before launch).
        assert reviewed.wait(20), "Reviewer never finished"
        rt.model = provider("lead", compare)
        _, turn = rt.coordinator.submit(
            sid,
            "Compare both reports and give your verdict.",
            owner_schedule_proposal_allowed=True,
        )
        result = turn.result(timeout=35)
        assert result["verdict"] == "complete", (result, proof)
        assert len(jobs) == 2, (result, proof)
        paths = [Path(item["worktree"]["path"]) for item in jobs.values()]
        assert len(set(paths)) == 2
        assert len({item["worktree"]["branch"] for item in jobs.values()}) == 2
        assert proof["checker"]["status"] == proof["editor"]["status"] == "completed", (
            proof
        )
        assert "exit code 1" in proof["before"]
        assert proof["smoke"] == proof["repeated"] == "ordinary passed"
        diff = git(paths[0], "diff", "--", "operations.py").strip()
        assert diff and proof["sent"].strip() == proof["received"].strip() == diff
        # Shell returns stderr alongside stdout, including incidental developer tool warnings.
        assert proof["inspected"].startswith(diff), proof
        for path in paths:
            assert git(path, "diff", "--", "operations.py").strip() == diff
            assert (path / "operations.py").read_text() == candidate
            assert (path / "checks.py").read_text() == CHECKS
            assert git(path, "status", "--porcelain").strip() == "M operations.py"
        assert ("exit code 1" if defective else "signed passed") in proof["signed"]
        assert proof["actual"] == ("4" if defective else "-4")
        assert candidate.splitlines()[-1].strip() in result["content"]
        assert ("Disagreement. Hold" if defective else "Both agree") in result[
            "content"
        ]
        assert proof["signed"] in result["content"]
        messages = rt.store.list_messages(sid)
        assert any(m["content"] == result["content"] for m in messages)
        assert snapshot(repo) == before
        for path in paths:
            assert WorktreeManager().remove(
                repo, path, delete_branch=True, discard_changes=True
            )["branch_deleted"]
        assert snapshot(repo) == before
    finally:
        reviewed.set()


async def rpc(socket, method, **params):
    request_id = uuid.uuid4().hex
    await socket.send_json(
        {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
    )
    while True:
        event = await socket.receive_json(timeout=4)
        if event.get("id") == request_id:
            assert "result" in event, event
            return event["result"]


async def answer(socket, entry, payload, *, session_id=None):
    return await rpc(
        socket,
        "request.respond",
        prompt_id=entry["prompt_id"],
        execution_generation=entry["execution_generation"],
        session_id=session_id or entry["session_id"],
        payload=payload,
    )


async def snapshot_when(socket, sid, predicate):
    deadline = asyncio.get_running_loop().time() + 5
    while True:
        state = await rpc(socket, "session.resume", session_id=sid)
        if predicate(state):
            return state
        assert asyncio.get_running_loop().time() < deadline, state
        await asyncio.sleep(0.02)


def question(step, messages):
    if step == 1:
        return tool(
            "clarify",
            "ask_user",
            question="Which sample do you want?",
            allow_freeform=True,
        )
    assert step == 2
    return {"content": latest(messages, "ask_user")}


def edit(step, messages):
    if step == 1:
        return tool("edit", "write_file", path="sample.txt", content="approved write")
    assert step == 2
    return {"content": latest(messages, "write_file")}


async def setup_specialists(client, rt):
    rt.store.main_chat_session()
    changed = await client.put(
        "/v1/execution-mode", json={"autonomy_mode": "ask_on_write"}
    )
    assert changed.status == 200
    for name in ("fixture_reader", "fixture_writer"):
        rt.bot_roster.upsert(
            bot_id=name,
            name=name,
            specialty="Local fixture project",
            approval_level="ask_on_write",
        )


@pytest.mark.asyncio
async def test_two_active_specialist_chats_keep_pending_question_and_approval_separate(
    gateway,
):
    rt = gateway
    async with TestClient(TestServer(rt.build_app(serve_ui=False))) as client:
        await setup_specialists(client, rt)
        async with client.ws_connect(CANONICAL_WS_PATH) as socket:
            ids = []
            requests = []
            for name, script in (
                ("fixture_reader", question),
                ("fixture_writer", edit),
            ):
                rt.model = provider(name, script)
                session = await rpc(socket, "session.create", agent_id=name)
                sid = session["handle"]["session_id"]
                ids.append(sid)
                outcome = await rpc(
                    socket,
                    "prompt.submit",
                    input_id=name,
                    prompt=f"Begin {name}",
                    session_id=sid,
                )
                assert outcome["admitted"]
                state = await snapshot_when(
                    socket, sid, lambda item: item["open_requests"]
                )
                assert state["handle"]["agent_id"] == name
                [entry] = state["open_requests"]
                assert entry["session_id"] == sid
                requests.append(entry)

        reader, writer = ids
        ask, approval = requests
        assert ask["kind"] == "clarify"
        assert approval["approval"]["tool_name"] == "write_file"
        response = {"freeform_text": "sample-38"}
        consent = {"decision": "approve"}
        target = rt.workspace / "sample.txt"
        async with client.ws_connect(CANONICAL_WS_PATH) as socket:
            assert (await answer(socket, ask, response, session_id=writer))[
                "status"
            ] == "session_mismatch"
            assert (await answer(socket, approval, consent, session_id=reader))[
                "status"
            ] == "session_mismatch"
            for sid, entry in zip(ids, requests, strict=True):
                state = await rpc(socket, "session.resume", session_id=sid)
                assert state["open_requests"] == [entry]
            assert (await answer(socket, ask, response))["ok"]
            replied = await snapshot_when(
                socket,
                reader,
                lambda state: any(
                    "sample-38" in row["content"]
                    for row in state["messages"]
                    if row["role"] == "assistant"
                ),
            )
            assert not replied["open_requests"]
            pending = await rpc(socket, "session.resume", session_id=writer)
            assert pending["open_requests"] == [approval]
            assert not target.exists()
            assert (await answer(socket, approval, consent))["ok"]
            done = await snapshot_when(
                socket,
                writer,
                lambda state: any(
                    row["role"] == "assistant" for row in state["messages"]
                ),
            )
            assert not done["open_requests"]
            assert all("sample-38" not in row["content"] for row in done["messages"])
            assert await asyncio.to_thread(target.read_text) == "approved write"


async def launch_worker(rt, socket, role, script):
    seen = {}

    def dispatch(step, messages):
        if step == 1:
            return tool("dispatch", "delegate_task", role=role, task=f"Begin {role}.")
        assert step == 2
        seen.update(json.loads(latest(messages, "delegate_task")))
        return {"content": f"Assigned to {seen['agent_id']}"}

    rt.model = provider("lead", dispatch)
    rt._background_model = lambda **_: provider(role, script)
    project = rt.workspace / role
    project.mkdir()
    session = await rpc(socket, "session.create", title=role, workspace=str(project))
    sid = session["handle"]["session_id"]
    receipt = await rpc(
        socket,
        "prompt.submit",
        session_id=sid,
        input_id=role,
        prompt=f"Dispatch {role}.",
    )
    assert receipt["admitted"]
    state = await snapshot_when(socket, sid, lambda item: item["open_requests"] or seen)
    if state["open_requests"]:
        [launch] = state["open_requests"]
        assert launch["approval"]["tool_name"] == "delegate_task"
        assert (await answer(socket, launch, {"decision": "approve"}))["ok"]
    await snapshot_when(
        socket,
        sid,
        lambda item: any(
            m["content"].startswith("Assigned to ")
            for m in item["messages"]
            if m["role"] == "assistant"
        ),
    )
    assert seen["role"] == role
    for _ in range(50):
        if not rt.coordinator.queue_state(sid)["active"]:
            break
        await asyncio.sleep(0.02)
    return sid, seen["agent_id"]


@pytest.mark.asyncio
async def test_background_delegates_keep_distinct_pending_requests_after_lead_moves_on(
    gateway,
):
    rt = gateway
    async with TestClient(TestServer(rt.build_app(serve_ui=False))) as client:
        await setup_specialists(client, rt)
        async with client.ws_connect(CANONICAL_WS_PATH) as socket:
            origin, writer = await launch_worker(rt, socket, "fixture_writer", edit)
            pending = await snapshot_when(
                socket, origin, lambda item: item["open_requests"]
            )
            [approval] = pending["open_requests"]
            assert approval["approval"]["tool_name"] == "write_file"
            assert writer in approval["approval"]["summary"]
            assert approval["approval"]["choices"] == ["approve", "deny"]
            question_origin, reader = await launch_worker(
                rt, socket, "fixture_reader", question
            )
            pending = await snapshot_when(
                socket, question_origin, lambda item: item["open_requests"]
            )
            [ask] = pending["open_requests"]
            assert reader in ask["clarify"]["question"]
            assert "Which sample" in ask["clarify"]["question"]
            assert rt.subagents.get_agent(writer)["status"] == "running"
            # A newer lead turn must not answer or invalidate the independently running worker.
            rt.model = provider("lead", lambda *_: {"content": "Still here"})
            receipt = await rpc(
                socket,
                "prompt.submit",
                input_id="other",
                prompt="Are you there?",
                session_id=question_origin,
            )
            assert receipt["admitted"]
            await snapshot_when(
                socket,
                question_origin,
                lambda item: any(
                    m["content"] == "Still here" for m in item["messages"]
                ),
            )

        async with client.ws_connect(CANONICAL_WS_PATH) as socket:
            target = rt.workspace / "fixture_writer" / "sample.txt"
            assert not target.exists()
            consent = {"decision": "approve"}
            response = {"freeform_text": "sample-38"}
            for sid in (
                MAIN_CHAT_SESSION_ID,
                "sess_bot_fixture_reader",
                "sess_bot_fixture_writer",
            ):
                other = await rpc(socket, "session.resume", session_id=sid)
                assert not other["open_requests"]
            for sid, entry in [(origin, approval), (question_origin, ask)]:
                current = await rpc(socket, "session.resume", session_id=sid)
                assert current["open_requests"] == [entry]
            assert (
                await answer(socket, approval, consent, session_id=question_origin)
            )["status"] == "session_mismatch"
            assert (await answer(socket, ask, response, session_id=origin))[
                "status"
            ] == "session_mismatch"
            assert (await answer(socket, approval, {"decision": "allow_always"}))[
                "status"
            ] == "one_time_required"
            assert (await answer(socket, ask, response))["ok"]
            result = await asyncio.to_thread(
                rt.subagents.await_result, reader, timeout=4
            )
            assert "sample-38" in result["content"]
            assert not target.exists()
            assert (await rpc(socket, "session.resume", session_id=origin))[
                "open_requests"
            ] == [approval]
            assert (await answer(socket, approval, consent))["ok"]
            wrote = await asyncio.to_thread(
                rt.subagents.await_result, writer, timeout=4
            )
            assert wrote["status"] == "completed"
            assert await asyncio.to_thread(target.read_text) == "approved write"
            assert not (rt.workspace / "fixture_reader" / "sample.txt").exists()
            assert not (rt.workspace / "sample.txt").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["stop", "replace", "switch"])
@pytest.mark.parametrize(
    "role,script", [("fixture_writer", edit), ("fixture_reader", question)]
)
async def test_delegate_loses_decision_authority_on_stop_or_project_change(
    gateway, role, script, kind
):
    rt = gateway
    async with TestClient(TestServer(rt.build_app(serve_ui=False))) as client:
        await setup_specialists(client, rt)
        async with client.ws_connect(CANONICAL_WS_PATH) as socket:
            sid, worker = await launch_worker(rt, socket, role, script)
            state = await snapshot_when(socket, sid, lambda item: item["open_requests"])
            [pending] = state["open_requests"]
            old = rt.workspace / role
            other = rt.workspace / "other"
            if kind == "stop":
                assert rt._message_subagent(
                    agent_id=worker, kind="abort", message="Stop"
                )["ok"]
            elif kind == "replace":
                old.rename(other)
                old.mkdir()
            else:
                other.mkdir()
                await rpc(
                    socket, "session.mutate", session_id=sid, workspace=str(other)
                )
            response = (
                {"decision": "approve"}
                if script is edit
                else {"freeform_text": "wrong-project"}
            )
            assert not (await answer(socket, pending, response))["ok"]
            result = await asyncio.to_thread(
                rt.subagents.await_result, worker, timeout=4
            )
            if kind == "stop":
                assert result["status"] == "cancelled"
            closed = await snapshot_when(
                socket, sid, lambda item: not item["open_requests"]
            )
            assert not (old / "sample.txt").exists()
            assert not (other / "sample.txt").exists()
            assert "wrong-project" not in result.get("content", "")
            if kind != "stop":
                assert not any(
                    m.get("metadata", {}).get("source") == "subagent_handoff"
                    for m in closed["messages"]
                )


def test_worker_status_inbox_and_steering_are_scoped_even_through_tool_call(gateway):
    rt = gateway
    stop = threading.Event()
    arrived = threading.Event()
    chats = []
    workers = []

    def worker(step, messages):
        if step == 1:
            text = next(m["content"] for m in messages if m["role"] == "user")
            return tool("report", "report_to_parent", message=text)
        arrived.set()
        assert stop.wait(25)
        return {"content": "Finished"}

    def launch(step, messages):
        if step == 1:
            return tool(
                "launch", "delegate_task", task=f"private-{len(workers)}", role="worker"
            )
        workers.append(json.loads(latest(messages, "delegate_task"))["agent_id"])
        return {"content": "Assigned"}

    def submit(sid, script):
        rt.model = provider("lead", script)
        _, handle = rt.coordinator.submit(
            sid, "Inspect assigned work.", owner_schedule_proposal_allowed=True
        )
        return handle.result(timeout=6)

    rt._background_model = lambda **_: provider("worker", worker)
    try:
        for name in ("one", "two"):
            project = rt.workspace / name
            project.mkdir()
            sid = rt.store.create_session(workspace=str(project))["session_id"]
            chats.append(sid)
            arrived.clear()
            assert submit(sid, launch)["content"] == "Assigned"
            assert arrived.wait(4)
        seen = []

        def inspect(step, messages):
            if step == 1:
                return tool("status", "delegate_status")
            seen.append(
                json.loads(
                    latest(messages, "delegate_status" if step in (2, 3) else "message_subagent")
                )
            )
            if step == 2:
                return tool(
                    "foreign",
                    "tool_call",
                    name="delegate_status",
                    arguments={"agent_id": workers[1], "wait": True, "timeout_s": 1},
                )
            if step == 3:
                return tool(
                    "abort",
                    "tool_call",
                    name="message_subagent",
                    arguments={
                        "agent_id": workers[1],
                        "kind": "abort",
                        "message": "Stop",
                    },
                )
            return {"content": "Inspected"}

        assert submit(chats[0], inspect)["content"] == "Inspected"
        local, foreign, abort = seen
        assert [item["agent_id"] for item in local["subagents"]] == workers[:1]
        assert "private-0" in str(local["inbox"])
        assert "private-1" not in str(seen)
        assert not foreign["ok"] and not abort["ok"]
        assert rt.subagents.get_agent(workers[1])["status"] == "running"
        # Deliberate owner controls keep the global view and the second chat's unread mail.
        global_view = rt._delegate_status()
        assert {item["agent_id"] for item in global_view["subagents"]} == set(workers)
        assert "private-1" in str(global_view["inbox"])
        assert "private-0" not in str(global_view["inbox"])
    finally:
        stop.set()
        for worker_id in workers:
            rt.subagents.await_result(worker_id, timeout=5)
