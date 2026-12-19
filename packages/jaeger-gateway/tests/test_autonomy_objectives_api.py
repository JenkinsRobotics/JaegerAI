from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.routes_autonomy_board import register_autonomy_board_routes
from jaeger_gateway.runtime_modules.autonomy_http_service import autonomy_subagents_http
from jaeger_orchestration.task_board import TaskBoard


class _StubList:
    def list_assignments(self, **kwargs):
        return []

    def list_agents(self, **kwargs):
        return []

    def list_bots(self):
        return []

    def list_items(self, **kwargs):
        return []


class _StubDispatcher:
    def __init__(self) -> None:
        self.pokes = 0

    def poke(self) -> None:
        self.pokes += 1


class _StubStore:
    def agent_session(self) -> None:
        return None

    def list_messages(self, *args, **kwargs):
        return []


class _StubBus:
    def __init__(self) -> None:
        self.published: list[tuple[str, dict]] = []

    def publish(self, event_type: str, payload: dict) -> None:
        self.published.append((event_type, payload))


class _StubGovernor:
    def __init__(self, estop: bool = False) -> None:
        self._estop = estop

    def snapshot(self) -> dict:
        return {"estop_active": self._estop}


def _make_app(tmp_path: Path, *, owner: bool = True, estop: bool = False):
    from jaeger_gateway.routes_helpers import ACTOR_KEY, SCOPES_KEY

    bus = _StubBus()
    dispatcher = _StubDispatcher()
    gov = _StubGovernor(estop=estop)
    rt = SimpleNamespace(
        task_board=TaskBoard(tmp_path),
        assignments=_StubList(),
        subagents=_StubList(),
        bot_roster=_StubList(),
        check_backs=_StubList(),
        board_dispatcher=dispatcher,
        store=_StubStore(),
        global_bus=bus,
    )

    @web.middleware
    async def auth_mw(request, handler):
        if owner:
            request[ACTOR_KEY] = "owner:loopback"
            request[SCOPES_KEY] = frozenset({"*"})
        return await handler(request)

    app = web.Application(middlewares=[auth_mw])
    register_autonomy_board_routes(
        app,
        store=rt.store,
        extensions=SimpleNamespace(),
        governor=gov,
        autonomy_subagents_handler=lambda action, payload: autonomy_subagents_http(rt, action, payload),
    )
    return app, rt, bus, dispatcher, gov


def test_objectives_routes_require_owner(tmp_path: Path) -> None:
    app, *_ = _make_app(tmp_path, owner=False)

    async def _run() -> None:
        async with TestClient(TestServer(app)) as client:
            r1 = await client.post("/v1/autonomy/objectives/plan", json={"objective": "Inspect status"})
            assert r1.status == 403
            r2 = await client.get("/v1/autonomy/objectives")
            assert r2.status == 403
            r3 = await client.get("/v1/autonomy/objectives/obj_123/rollup")
            assert r3.status == 403
            r4 = await client.post("/v1/autonomy/objectives/obj_123/advance", json={})
            assert r4.status == 403

    asyncio.run(_run())


def test_objectives_plan_agent_rollup_and_estop_api(tmp_path: Path) -> None:
    app, rt, bus, dispatcher, gov = _make_app(tmp_path, owner=True, estop=False)

    async def _run() -> None:
        async with TestClient(TestServer(app)) as client:
            r_plan = await client.post(
                "/v1/autonomy/objectives/plan",
                json={"objective": "Inspect logs; send email report", "mode": "plan"},
            )
            assert r_plan.status == 200
            d_plan = await r_plan.json()
            assert d_plan["ok"] is True
            assert d_plan["enqueued"] is False
            assert len(d_plan["plan"]["steps"]) == 2
            assert dispatcher.pokes == 0

            r_agent = await client.post(
                "/v1/autonomy/objectives/plan",
                json={
                    "title": "Gateway check",
                    "objective": "Check health",
                    "mode": "agent",
                    "steps": [
                        {"key": "check", "title": "Inspect health", "tier": "read_only"},
                        {"key": "motor", "title": "Test motor sweep", "tier": "actuation"},
                        {"key": "email", "title": "Send summary email", "tier": "external_write", "needs": ["check"]},
                    ],
                },
            )
            assert r_agent.status == 200
            d_agent = await r_agent.json()
            assert d_agent["ok"] is True
            assert d_agent["enqueued"] is True
            obj_id = d_agent["objective_id"]
            assert dispatcher.pokes == 1
            assert any(ev == "autonomy.objective_updated" for ev, _ in bus.published)

            r_list = await client.get("/v1/autonomy/objectives")
            assert r_list.status == 200
            d_list = await r_list.json()
            assert any(o["objective_id"] == obj_id for o in d_list["objectives"])

            r_roll = await client.get(f"/v1/autonomy/objectives/{obj_id}/rollup")
            assert r_roll.status == 200
            d_roll = await r_roll.json()
            assert d_roll["rollup"]["counts"]["simulated"] == 1
            assert d_roll["rollup"]["counts"]["total"] == 3

            jobs = {j["step_key"]: j for j in d_roll["rollup"]["jobs"]}
            rt.task_board.move(jobs["check"]["item_id"], "take", actor_kind="dispatcher", bot_id="worker")
            rt.task_board.move(jobs["check"]["item_id"], "done", actor_kind="dispatcher", text="OK")
            r_adv = await client.post(f"/v1/autonomy/objectives/{obj_id}/advance", json={})
            assert r_adv.status == 200
            d_adv = await r_adv.json()
            assert d_adv["mutated_count"] == 1
            assert d_adv["rollup"]["status"] == "waiting_approval"

            r_404 = await client.get("/v1/autonomy/objectives/obj_missing/rollup")
            assert r_404.status == 404

            gov._estop = True
            r_blocked = await client.post(
                "/v1/autonomy/objectives/plan",
                json={"objective": "Inspect logs", "mode": "agent"},
            )
            assert r_blocked.status == 409
            assert (await r_blocked.json())["error"] == "estop_active"

            r_adv_blocked = await client.post(f"/v1/autonomy/objectives/{obj_id}/advance", json={})
            assert r_adv_blocked.status == 409

            r_plan_ok = await client.post(
                "/v1/autonomy/objectives/plan",
                json={"objective": "Inspect logs", "mode": "plan"},
            )
            assert r_plan_ok.status == 200

    asyncio.run(_run())
