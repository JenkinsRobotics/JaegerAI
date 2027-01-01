from types import SimpleNamespace as NS

import pytest
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway import GatewayAuthPolicy, GatewayStore, SessionEventHub, create_gateway_app

LEAD = "codex:gpt-6.3-astra"
WORKER = "agy-gemini:gemini-helium"


@pytest.mark.asyncio
async def test_pair_is_scoped_validated_and_reset(tmp_path):
    store = GatewayStore(tmp_path / "gateway.db")
    a, b = [store.create_session()["session_id"] for _ in range(2)]
    catalog = [{"id": mid, "provider": mid.split(":")[0], "available": True,
                "chat_capable": True, "capabilities": {"reasoning_efforts": ["high", "low"]}}
               for mid in [LEAD, WORKER]]
    app = create_gateway_app(store=store, coordinator=None, hub=SessionEventHub(),
                             auth=GatewayAuthPolicy(tokens={"test": "owner:local"}),
                             models_provider=lambda: {"models": catalog},
                             routing_provider=lambda: {"routing": {"primary": LEAD}})
    pair = {"model": WORKER, "provider": "agy-gemini", "effort": "low", "calls": 7, "tokens": 20000}
    body = {"scope": "chat", "session_id": a, "model": LEAD, "provider": "codex", "effort": "high"}
    async with TestClient(TestServer(app), headers={"Authorization":"Bearer test"}) as c:
        async def save(value):
            return await c.put("/v1/models/selection", json={**body, "worker_pair": value})
        for invalid in ({"model": "unknown"}, {"calls": 0}, {"tokens": -1}, {"effort": "invalid"}):
            assert (await save({**pair, **invalid})).status == 422
        response = await save(pair)
        assert response.status == 200, await response.text()
        assert (await response.json())["routing"]["worker_pair"] == pair
        assert GatewayStore(tmp_path / "gateway.db").get_session(a)["metadata"]["worker_pair"] == pair
        assert "worker_pair" not in store.get_session(b)["metadata"]
        assert (await save(None)).status == 200
        assert "worker_pair" not in store.get_session(a)["metadata"]


@pytest.mark.parametrize("limit,tokens,failures,expected", [
    (1, 10000, 0, "budget"), (5, 10, 0, "budget"), (5, 10000, 2, "verification")])
def test_executor_hands_back_without_another_model_call(limit, tokens, failures, expected):
    from jaeger_gateway.runtime_modules.planner_pair import WorkerProgress
    meta = {"pair": {"calls": limit, "tokens": tokens}}
    progress = WorkerProgress(meta)
    ctx = NS(tool_history=[])
    progress.on_model_call(ctx, lambda _: {"usage": {"prompt_tokens": 10}, "served_model": "served"})
    ctx.tool_history = [{"name":"run_tests", "ok": False}] * failures
    progress.on_model_call(ctx, lambda _: pytest.fail("made an excess model request"))
    assert expected in meta["review_reason"]
    assert meta["served_model"] == "served"


@pytest.mark.parametrize("present", [False, True])
def test_assignment_proof_uses_actual_worker_project(tmp_path, present):
    from jaeger_gateway.runtime_modules.planner_pair import validate_assignment
    worker = tmp_path / "worker"
    worker.mkdir()
    (tmp_path / "done.txt").write_text("wrong root")
    if present:
        (worker / "done.txt").write_text("worker output")
    meta = {"model_id": WORKER, "read_only": False}
    rt = NS(workspace=tmp_path, _subagent_meta={"child": meta})
    result = {"agent_id": "child", "ok": True, "verdict": "complete", "served_model": "served",
              "content": "Done", "usage": {"model_calls": 2}}
    validate_assignment(rt, result, workspace=worker, completion={"artifacts": ["done.txt"]})
    assert result["ok"] is present
    assert result["execution"] == meta["execution"]
    assert meta["execution"]["contract"]["status"] == ("verified" if present else "failed")
    assert result["execution"]["served_model"] == "served"
    assert result["execution"]["usage"]["model_calls"] == 2
