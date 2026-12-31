"""Tests for /v1/assignments and /v1/workers/promotion-proposals gateway routes."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.routes_assignments import register_assignment_routes
from jaeger_gateway.routes_helpers import ACTOR_KEY
from jaeger_orchestration.assignment_runtime import AssignmentRuntime
from jaeger_orchestration.subagent_resume import SubagentResumeController
from jaeger_orchestration.worker_promotion import WorkerPromotionService


class _StubRuntime:
    def __init__(self, state_dir: Path) -> None:
        self.assignments = AssignmentRuntime(state_dir)
        self.subagent_resume = SubagentResumeController(self.assignments)
        self.worker_promotion = WorkerPromotionService(self.assignments)


@pytest.mark.asyncio
async def test_assignments_list_history_resume_cancel_and_promote(tmp_path: Path) -> None:
    rt = _StubRuntime(tmp_path)
    enq = rt.assignments.enqueue(assignee="worker_qa", title="Check CI", brief="Verify build", requester="sess_1")
    aid = enq.get("assignment_id") or enq["assignment"]["assignment_id"]

    @web.middleware
    async def _auth_mw(request, handler):
        request[ACTOR_KEY] = "guest:remote" if request.headers.get("X-Test-Non-Owner") == "1" else "owner:loopback"
        return await handler(request)
    app = web.Application(middlewares=[_auth_mw])
    register_assignment_routes(app, runtime=rt)
    async with TestClient(TestServer(app)) as client:
        r_list = await client.get("/v1/assignments?session_id=sess_1&agent_id=worker_qa")
        assert r_list.status == 200
        data = await r_list.json()
        assert len(data["assignments"]) == 1
        assert data["assignments"][0]["assignment_id"] == aid
        assert data["assignments"][0]["state"] == "Planned"

        r_resume = await client.post(f"/v1/assignments/{aid}/resume", json={"note": "continue"})
        assert r_resume.status == 200
        assert (await r_resume.json())["assignment"]["state"] == "Running"

        r_hist = await client.get(f"/v1/assignments/{aid}/history")
        assert r_hist.status == 200
        hist = await r_hist.json()
        assert hist["assignment_id"] == aid
        assert hist["failure_reason"] is None

        r_cancel = await client.post(f"/v1/assignments/{aid}/cancel", json={"reason": "owner_stopped"})
        assert r_cancel.status == 200
        cancelled = (await r_cancel.json())["assignment"]
        assert cancelled["state"] == "Failed"
        assert cancelled["failure_reason"]

        r_props = await client.get("/v1/workers/promotion-proposals")
        assert r_props.status == 200
        assert "proposals" in (await r_props.json())

        r_prom = await client.post(f"/v1/assignments/{aid}/promote", json={"name": "CI Steward", "role": "qa"})
        assert r_prom.status == 200
        prom = await r_prom.json()
        assert prom["teammate"]["name"] == "CI Steward"
        assert prom["teammate"]["credentials_copied"] is False

        r_denied = await client.post(
            f"/v1/assignments/{aid}/promote",
            json={"name": "Rogue Bot"},
            headers={"X-Test-Non-Owner": "1"},
        )
        assert r_denied.status == 403
