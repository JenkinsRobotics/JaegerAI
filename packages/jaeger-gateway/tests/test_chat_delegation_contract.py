"""Exercise live registry, real worker threads and disposable files with deterministic model requests."""
import json

import pytest
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.runtime_modules.subagent_delegator import resume_subagent
from jaeger_gateway.sse_middleware import _TRUSTED_SUPERVISED_SESSION
from jaeger_models import ReplayModel


@pytest.fixture
def chat(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    ws = tmp_path / "project"
    ws.mkdir()
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=ws)
    sid = rt.store.create_session(workspace=str(ws))["session_id"]
    token = _TRUSTED_SUPERVISED_SESSION.set(sid)
    try:
        yield rt, ws
    finally:
        _TRUSTED_SUPERVISED_SESSION.reset(token)
        rt.close()


def dispatch(rt, **args):
    response = rt.tools.execute("delegate_task", args)
    assert response.ok, response.error
    return json.loads(response.output)


def writer(**kw):
    return ReplayModel([{"content": "", "tool_calls": [
        {"id": "write", "name": "write_file", "arguments": {"path": "proof.txt", "content": "fixture"}}
    ]}] + [{"content": '{"answer":4}'}] * 3)


@pytest.mark.parametrize("scope", [[], ["read_file"], ["tool_call", "read_file"]])
def test_assignment_scope_is_a_ceiling(chat, scope):
    rt, ws = chat
    rt._background_model = writer
    row = dispatch(rt, task="Write proof.txt", tool_scope=scope)
    rt.subagents.await_result(row["agent_id"], timeout=10)
    assert not (ws / "proof.txt").exists()
    resumed = resume_subagent(rt, agent_id=row["agent_id"], prompt="Try writing proof.txt again")
    rt.subagents.await_result(resumed["agent_id"], timeout=10)
    assert not (ws / "proof.txt").exists()


@pytest.mark.parametrize("contract", [
    {"output_schema": {"type": "object", "required": ["answer"]}},
    {"deliverables": ["missing.txt"]},
    {"output_schema": {"type": "array"}},
])
def test_unmet_contract_cannot_complete(chat, contract):
    rt, _ = chat
    rt._background_model = lambda **kw: ReplayModel([{"content": "Four."}] * 3)
    row = dispatch(rt, task="What is two plus two?", **contract)
    result = rt.subagents.await_result(row["agent_id"], timeout=10)
    assert result["status"] == "failed" and result["structured_result"]["status"] == "failed"
    assert result["verification"]["issues"]
    assert rt.subagents.get_agent(row["agent_id"])["status"] == "failed"


def test_contract_accepted_with_proof(chat):
    rt, ws = chat
    rt._background_model = writer
    row = dispatch(rt, task="Write proof.txt", tool_scope=["write_file"], deliverables=["proof.txt"],
                   output_schema={"type": "object", "required": ["answer"]})
    result = rt.subagents.await_result(row["agent_id"], timeout=10)
    assert (ws / "proof.txt").read_text() == "fixture"
    assert result["status"] == "completed" and result["contract"]["status"] == "verified"


def test_batch_preserves_origin_and_scope(chat):
    rt, ws = chat
    rt._background_model = writer
    row = dispatch(rt, task="Check both", tool_scope=["read_file"],
                   batch=[{"task": "First"}, {"task": "Second", "tool_scope": ["write_file"]}])
    assert len(set(row["agent_ids"])) == 2
    for aid in row["agent_ids"]:
        rt.subagents.await_result(aid, timeout=10)
        assert rt._subagent_meta[aid]["origin_session"] == _TRUSTED_SUPERVISED_SESSION.get()
    assert not (ws / "proof.txt").exists()


def test_empty_optional_batch_is_one_scoped_assignment(chat):
    rt, _ = chat
    rt._background_model = lambda **kw: ReplayModel([{"content": '{"answer":697}'}] * 2)
    row = dispatch(rt, task="Multiply 41 by 17", batch=[], deliverables=[], tool_scope=[],
                   role="", profile_id="", read_only=True, output_schema={"type": "object", "required": ["answer"]})
    result = rt.subagents.await_result(row["agent_id"], timeout=10)
    assert result["contract"]["status"] == "verified"
    assert rt._subagent_meta[row["agent_id"]]["tool_scope"] == []


def test_subscription_wire_preserves_optional_worker_brief_fields():
    from jaeger_models.codex_oauth import build_codex_responses_body
    schema = {"type": "object", "properties": {"task": {"type": "string"}, "output_schema": {"type": "object"}},
              "required": ["task"]}
    tools = [{"name": "delegate_task", "parameters": schema}, {"name": "read_file"}]
    wire = build_codex_responses_body("gpt-6.3-astra", [{"role": "user", "content": "check"}], tools=tools)
    delegate, other = wire["tools"]
    # The shared schema sanitizer expands open objects to empty property and required lists.
    assert delegate["strict"] is False
    assert delegate["parameters"] == {
        "type": "object", "required": ["task"],
        "properties": {"task": {"type": "string"},
                       "output_schema": {"type": "object", "properties": {}, "required": []}},
    }
    assert "strict" not in other


def test_unchanged_old_file_cannot_prove_new_delivery(chat):
    rt, ws = chat
    (ws / "proof.txt").write_text("before")
    rt._background_model = lambda **kw: ReplayModel([{"content": "Finished."}] * 3)
    row = dispatch(rt, task="Create new proof.txt", deliverables=["proof.txt"])
    result = rt.subagents.await_result(row["agent_id"])
    assert result["status"] == "failed" and "unchanged" in result["error"]
    rt._background_model = writer
    row = dispatch(rt, task="Update proof.txt", deliverables=["proof.txt"])
    assert rt.subagents.await_result(row["agent_id"])["contract"]["status"] == "verified"
