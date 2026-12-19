"""Tests for P1-1 / M1 SubagentResumeController Gateway runtime wiring and owner-local HTTP routes."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.coordinator import RunCoordinator
from jaeger_gateway.routes_helpers import ACTOR_KEY
from jaeger_gateway.routes_subagent_resume import SUBAGENT_RESUME_KEY
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.server import create_gateway_app
from jaeger_gateway.store import GatewayStore
from jaeger_gateway.stream import SessionEventHub
from jaeger_orchestration import AssignmentRuntime, SubagentResumeController


def _make_app(
    tmp_path: Path,
    *,
    controller: SubagentResumeController | None = None,
    on_continue: Any = None,
):
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    hub = SessionEventHub()
    coord = RunCoordinator(
        store=store,
        hub=hub,
        executor=lambda sid, prompt, gen, hub, images=None: {"ok": True, "content": prompt},
    )
    app = create_gateway_app(
        store=store,
        coordinator=coord,
        hub=hub,
        subagent_resume=controller,
        on_subagent_continue=on_continue,
    )
    return app, coord


def _enqueue(runtime: AssignmentRuntime, brief: str = "Audit gateway routes") -> str:
    res = runtime.enqueue(
        assignee="coder",
        requester="owner",
        title=brief[:48],
        brief=brief,
    )
    assert res["ok"], res
    return str(res["assignment"]["assignment_id"])


def test_runtime_lazy_subagent_resume(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(workspace=tmp_path, state_dir=tmp_path / "state")
    try:
        ctrl = rt.subagent_resume
        assert isinstance(ctrl, SubagentResumeController)
        assert ctrl.runtime is rt.assignments
        assert rt.subagent_resume is ctrl
    finally:
        rt.close()


def test_subagent_resume_routes_owner_local_only(tmp_path: Path) -> None:
    runtime = AssignmentRuntime(tmp_path / "state")
    ctrl = SubagentResumeController(runtime)
    app, coord = _make_app(tmp_path, controller=ctrl)

    @web.middleware
    async def _force_guest(req: web.Request, handler: Any) -> web.StreamResponse:
        req[ACTOR_KEY] = "guest:remote"
        return await handler(req)

    app.middlewares.append(_force_guest)

    async def _run() -> None:
        async with TestClient(TestServer(app)) as client:
            for method, url in (
                ("GET", "/v1/system/subagents/resume"),
                ("GET", "/v1/system/subagents/resume/asg_missing"),
                ("POST", "/v1/system/subagents/resume/asg_missing/spec"),
                ("POST", "/v1/system/subagents/resume/asg_missing/checkpoint"),
                ("POST", "/v1/system/subagents/resume/asg_missing/stop"),
                ("POST", "/v1/system/subagents/resume/asg_missing/continue"),
                ("POST", "/v1/system/subagents/resume/asg_missing/validate"),
                ("POST", "/v1/system/subagents/resume/auto-resume"),
            ):
                resp = await client.request(method, url)
                assert resp.status == 403, f"{method} {url} -> {resp.status}"

    try:
        asyncio.run(_run())
    finally:
        coord.close()


def test_subagent_resume_routes_lifecycle_and_validation(tmp_path: Path) -> None:
    runtime = AssignmentRuntime(tmp_path / "state")
    ctrl = SubagentResumeController(runtime)
    dispatched: list[str] = []
    app, coord = _make_app(tmp_path, controller=ctrl, on_continue=dispatched.append)
    assert app[SUBAGENT_RESUME_KEY] is ctrl

    aid = _enqueue(runtime, "Produce structured audit report")
    aid_other = _enqueue(runtime, "Second background task")
    schema = {
        "type": "object",
        "required": ["summary", "passed"],
        "properties": {
            "summary": {"type": "string"},
            "passed": {"type": "boolean"},
        },
    }

    async def _run() -> None:
        async with TestClient(TestServer(app)) as client:
            # 1. Attach ResumeSpec
            r = await client.post(
                f"/v1/system/subagents/resume/{aid}/spec",
                json={
                    "output_schema": schema,
                    "max_schema_retries": 1,
                    "keeps_worktree": True,
                    "worktree_path": "/tmp/wt-subagent-1",
                    "worktree_lease_id": "wt_lease_1",
                    "auto_resume_enabled": True,
                    "max_auto_resumes": 1,
                },
            )
            assert r.status == 200
            data = await r.json()
            assert data["ok"] is True
            assert data["resume_spec"]["keeps_worktree"] is True
            assert data["resume_spec"]["worktree_lease_id"] == "wt_lease_1"

            # 2. Record checkpoint
            r = await client.post(
                f"/v1/system/subagents/resume/{aid}/checkpoint",
                json={
                    "step": 2,
                    "summary": "Scanned gateway routes",
                    "artifacts": ["routes_subagent_resume.py"],
                },
            )
            assert r.status == 200
            cp = await r.json()
            assert cp["resume_spec"]["checkpoint_step"] == 2
            assert cp["resume_spec"]["checkpoint_artifacts"] == ["routes_subagent_resume.py"]

            # 3. Stop / pause preserving worktree
            r = await client.post(
                f"/v1/system/subagents/resume/{aid}/stop",
                json={"reason": "owner_pause", "keeps_worktree": True, "pause": True},
            )
            assert r.status == 200
            stopped = await r.json()
            assert stopped["ok"] is True
            assert stopped["status"] == "paused"
            assert stopped["keeps_worktree"] is True

            # 4. List with filters and counts
            r = await client.get("/v1/system/subagents/resume?resumable_only=1&with_schema=1&with_worktree=1")
            assert r.status == 200
            listed = await r.json()
            assert listed["ok"] is True
            assert listed["total"] == 2
            assert listed["counts"]["resumable"] == 1
            assert listed["counts"]["with_schema"] == 1
            assert listed["counts"]["with_worktree"] == 1
            assert len(listed["items"]) == 1
            assert listed["items"][0]["assignment"]["assignment_id"] == aid

            # 5. Detail with brief + events
            r = await client.get(f"/v1/system/subagents/resume/{aid}?include_brief=1&include_events=1")
            assert r.status == 200
            detail = await r.json()
            assert detail["ok"] is True
            assert detail["continuable"] is True
            assert "Scanned gateway routes" in detail["brief"]
            assert "required" in detail["brief"]
            assert len(detail["events"]) >= 3

            # 6. Durable continue triggers on_continue callback
            r = await client.post(
                f"/v1/system/subagents/resume/{aid}/continue",
                json={"instruction": "Finish JSON summary", "requester": "owner"},
            )
            assert r.status == 200
            cont = await r.json()
            assert cont["ok"] is True
            assert cont["status"] == "queued"
            assert cont["dispatched"] is True
            assert dispatched == [aid]
            assert "Finish JSON summary" in cont["brief"]

            # 7. Validate invalid JSON triggers retry (200, retrying=True)
            runtime.start_execution(aid, agent_id="worker-1")
            r = await client.post(
                f"/v1/system/subagents/resume/{aid}/validate",
                json={"result_text": "not json at all", "verdict": "complete"},
            )
            assert r.status == 200
            v1 = await r.json()
            assert v1["valid"] is False
            assert v1["retrying"] is True
            assert v1["attempt"] == 1

            # 8. Validate valid JSON settles completed (200, ok=True, valid=True)
            runtime.start_execution(aid, agent_id="worker-2")
            r = await client.post(
                f"/v1/system/subagents/resume/{aid}/validate",
                json={
                    "result_text": json.dumps({"summary": "All green", "passed": True}),
                    "verdict": "complete",
                },
            )
            assert r.status == 200
            v2 = await r.json()
            assert v2["ok"] is True
            assert v2["valid"] is True
            assert v2["parsed_output"] == {"summary": "All green", "passed": True}

            # 9. Exhausted schema retries returns 422
            await client.post(
                f"/v1/system/subagents/resume/{aid_other}/spec",
                json={"output_schema": schema, "max_schema_retries": 0},
            )
            runtime.start_execution(aid_other, agent_id="worker-3")
            r = await client.post(
                f"/v1/system/subagents/resume/{aid_other}/validate",
                json={"result_text": "bad output", "verdict": "complete"},
            )
            assert r.status == 422
            v3 = await r.json()
            assert v3["ok"] is False
            assert v3["valid"] is False
            assert v3["retrying"] is False

            # 10. Post-restart auto-resume route
            aid_boot = _enqueue(runtime, "Interrupted safe job")
            runtime.start_execution(aid_boot, agent_id="worker-boot")
            r = await client.post(
                "/v1/system/subagents/resume/auto-resume",
                json={"dispatch": True},
            )
            assert r.status == 200
            boot = await r.json()
            assert boot["ok"] is True
            assert aid_boot in boot["resumed"]
            assert aid_boot in dispatched

    try:
        asyncio.run(_run())
    finally:
        coord.close()


def test_subagent_resume_routes_errors(tmp_path: Path) -> None:
    runtime = AssignmentRuntime(tmp_path / "state")
    ctrl = SubagentResumeController(runtime)
    app, coord = _make_app(tmp_path, controller=ctrl)
    aid = _enqueue(runtime, "Queued assignment")

    async def _run() -> None:
        async with TestClient(TestServer(app)) as client:
            assert (await client.get("/v1/system/subagents/resume?limit=nope")).status == 400
            assert (await client.get("/v1/system/subagents/resume/asg_missing")).status == 404
            assert (await client.post("/v1/system/subagents/resume/asg_missing/spec", json={})).status == 404
            assert (
                await client.post(f"/v1/system/subagents/resume/{aid}/spec", json={"output_schema": "bad"})
            ).status == 400
            assert (
                await client.post(f"/v1/system/subagents/resume/{aid}/checkpoint", json={})
            ).status == 400
            assert (
                await client.post(f"/v1/system/subagents/resume/{aid}/checkpoint", json={"step": -1})
            ).status == 400
            assert (
                await client.post("/v1/system/subagents/resume/asg_missing/checkpoint", json={"step": 1})
            ).status == 404
            assert (await client.post("/v1/system/subagents/resume/asg_missing/stop", json={})).status == 404
            assert (await client.post("/v1/system/subagents/resume/asg_missing/continue", json={})).status == 404
            # Continuing a queued assignment -> 409 conflict
            assert (await client.post(f"/v1/system/subagents/resume/{aid}/continue", json={})).status == 409
            assert (
                await client.post("/v1/system/subagents/resume/asg_missing/validate", json={"result_text": "{}"})
            ).status == 404

    try:
        asyncio.run(_run())
    finally:
        coord.close()

