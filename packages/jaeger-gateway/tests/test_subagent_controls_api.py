"""Tests for G2 per-subagent check, stop, and resume Gateway routes."""

from __future__ import annotations

import asyncio
from threading import Event

import pytest
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.runtime import ModularGatewayRuntime

URL = "/v1/autonomy/subagents"


@pytest.fixture
def subagent_rt(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", "1")
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    done = Event()
    prompts: list[tuple[str, str]] = []

    class Worker:
        def __init__(self, agent_id: str) -> None:
            self.agent_id = agent_id

        def run_turn(self, task: str, *, mailbox):
            prompts.append((self.agent_id, task))
            rt.events.publish(
                "tool.result",
                {"tool": "read_file", "ok": True, "step": 1, "result": "private secret output"},
                session_id=self.agent_id,
            )
            while not done.wait(0.02):
                for message in mailbox.drain():
                    message.acknowledge()
                    if mailbox.abort_event.is_set():
                        return {"verdict": "cancelled"}
            return {"content": "private completed summary", "verdict": "complete"}

    rt.subagents._loop_factory = lambda aid, role, profile: Worker(aid)
    try:
        yield rt, done, prompts
    finally:
        done.set()
        rt.close()


@pytest.mark.asyncio
async def test_check_stop_and_resume_subagent_lifecycle(subagent_rt):
    rt, done, prompts = subagent_rt
    aid = rt.subagents.spawn("Inspect gateway", role="coder", title="Inspect gateway")
    async with TestClient(TestServer(rt.build_app())) as client:
        # Check single subagent (safe detail, no private tool output)
        r_get = await client.get(f"{URL}/{aid}")
        assert r_get.status == 200
        body = await r_get.json()
        assert body["ok"] is True
        assert "private" not in str(body)
        sub = body["subagent"]
        assert sub["agent_id"] == aid
        assert sub["status"] == "running"
        assert sub["can_stop"] is True
        assert sub["can_resume"] is False

        # Unknown subagent returns 404
        assert (await client.get(f"{URL}/missing_id")).status == 404
        assert (await client.post(f"{URL}/missing_id/stop")).status == 404
        assert (await client.post(f"{URL}/missing_id/resume", json={"prompt": "continue"})).status == 404

        # Cannot resume while still running
        r_resume_running = await client.post(f"{URL}/{aid}/resume", json={"prompt": "continue"})
        assert r_resume_running.status == 409

        # Stop running subagent
        r_stop = await client.post(f"{URL}/{aid}/stop", json={"reason": "Owner stopped"})
        assert r_stop.status == 200
        stop_body = await r_stop.json()
        assert stop_body["ok"] is True
        assert stop_body["stopped"] is True
        await asyncio.to_thread(rt.subagents.await_result, aid, timeout=2)

        # Stopping again returns 409
        r_stop_again = await client.post(f"{URL}/{aid}/stop")
        assert r_stop_again.status == 409

        # Check after stop shows can_resume=True
        r_after = await client.get(f"{URL}/{aid}")
        assert r_after.status == 200
        after_sub = (await r_after.json())["subagent"]
        assert after_sub["status"] == "cancelled"
        assert after_sub["can_stop"] is False
        assert after_sub["can_resume"] is True
        assert after_sub["result_ready"] is True

        # Empty resume prompt returns 400
        assert (await client.post(f"{URL}/{aid}/resume", json={"prompt": "   "})).status == 400

        # E-Stop blocks resume with 409 estop_active
        assert (await client.post("/v1/system/estop", json={"active": True, "reason": "maintenance"})).status == 200
        r_estop = await client.post(f"{URL}/{aid}/resume", json={"prompt": "Continue work"})
        assert r_estop.status == 409
        assert (await r_estop.json())["error"] == "estop_active"
        assert (await client.post("/v1/system/estop", json={"active": False})).status == 200

        # Resume creates a new subagent linked via resumed_from
        r_resume = await client.post(f"{URL}/{aid}/resume", json={"prompt": "Continue with unit tests"})
        assert r_resume.status == 200
        resumed = await r_resume.json()
        assert resumed["ok"] is True
        assert resumed["resumed"] is True
        assert resumed["resumed_from"] == aid
        new_aid = resumed["agent_id"]
        assert new_aid != aid

        r_new = await client.get(f"{URL}/{new_aid}")
        assert r_new.status == 200
        new_sub = (await r_new.json())["subagent"]
        assert new_sub["resumed_from"] == aid

        done.set()
        await asyncio.to_thread(rt.subagents.await_result, new_aid, timeout=2)
        assert any(pid == new_aid and "Continue with unit tests" in task for pid, task in prompts)


@pytest.mark.asyncio
@pytest.mark.parametrize("audience", ["guest", "lan"])
async def test_subagent_controls_require_owner_access(subagent_rt, audience):
    rt, _, _ = subagent_rt
    aid = rt.subagents.spawn("Private work", role="coder")
    auth = GatewayAuthPolicy(
        tokens={"guest": "guest:observer"},
        allow_loopback_unauthenticated=False,
        allow_private_network_unauthenticated=audience == "lan",
    )
    headers = {"Authorization": "Bearer guest"} if audience == "guest" else {}
    async with TestClient(TestServer(rt.build_app(auth=auth)), headers=headers) as client:
        assert (await client.get(f"{URL}/{aid}")).status == 403
        assert (await client.post(f"{URL}/{aid}/stop", json={})).status == 403
        assert (await client.post(f"{URL}/{aid}/resume", json={"prompt": "hi"})).status == 403
