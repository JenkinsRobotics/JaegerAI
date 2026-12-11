from types import SimpleNamespace
from unittest.mock import MagicMock

from aiohttp.test_utils import TestClient, TestServer
import pytest

from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app
from jaeger_gateway.runtime_modules.acp_turn_runner import execute_acp_bot_turn


@pytest.mark.asyncio
async def test_reopened_gateway_requires_review_before_resuming_acp(tmp_path):
    database = tmp_path / "gateway.sqlite"
    initial = GatewayStore(database)
    sid = initial.create_session()["session_id"]
    initial.admit_request(sid, "old instruction", request_id="interrupted")
    initial.settle_request("interrupted", "running", {})
    initial.record_acp_dispatch("interrupted", {
        "agent_id": "codex", "provider_session_id": "provider-session", "workspace": str(tmp_path),
        "path": str(tmp_path), "isolated": False,
    })

    store, hub = GatewayStore(database), SessionEventHub()
    store.recover_interrupted_runs()
    assert store.acp_continuation(sid, "codex")["phase"] == "dispatched"
    bridge = MagicMock()
    bot = SimpleNamespace(bot_id="coder", acp_agent="codex", use_worktree=False)
    runtime = SimpleNamespace(acp_bridge=bridge, governor=MagicMock(), workspace=tmp_path, store=store)

    def execute(session_id, prompt, generation, events):
        return execute_acp_bot_turn(runtime, bot, session_id, prompt, generation, events)

    def fake_acp(**kwargs):
        assert kwargs["continuation"]["provider_session_id"] == "provider-session"
        assert kwargs["prompt"] == "continue after review"
        kwargs["on_dispatch"]("provider-session", tmp_path, False)
        return {"ok": True, "result": {"content": "continued"}}

    bridge.run_prompt.side_effect = fake_acp
    coordinator = RunCoordinator(store=store, hub=hub, executor=execute)
    runtime.coordinator = coordinator
    app = create_gateway_app(store=store, coordinator=coordinator, hub=hub)
    path = f"/v1/sessions/{sid}/acp-continuation/codex"
    try:
        async with TestClient(TestServer(app)) as client:
            async def submit(prompt):
                import asyncio
                _, future = coordinator.submit(sid, prompt)
                return await asyncio.wrap_future(future)

            refused = await submit("retry before review")
            assert refused["code"] == "acp_review_required"
            bridge.run_prompt.assert_not_called()
            assert (await client.post(path, json={"request_id": "stale"})).status == 409
            review = await client.post(path, json={"request_id": "interrupted"})
            assert (await review.json())["receipt"]["phase"] == "reviewed"
            assert (await submit("continue after review"))["content"] == "continued"
            receipt = (await (await client.get(path)).json())["receipt"]
            assert receipt["phase"] == "settled" and receipt["provider_session_id"] == "provider-session"
    finally:
        coordinator.close()
