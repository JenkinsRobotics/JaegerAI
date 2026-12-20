import asyncio

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway.observation_index import ObservationIndex, register_observations
from jaeger_gateway.routes_helpers import ACTOR_KEY, SCOPES_KEY


def test_evidence_scope_and_retention(tmp_path):
    path = tmp_path / "events.db"
    db = ObservationIndex(path)
    first = db.add(
        {
            "task": "series",
            "segment": "ep1",
            "kind": "observation",
            "summary": "A offers B a key.",
        }
    )
    db.add(
        {"task": "series", "segment": "ep2", "kind": "gap", "summary": "Camera offline"}
    )
    db.add(
        {
            "task": "series",
            "segment": "ep2",
            "kind": "relationship",
            "summary": "A may trust B",
            "evidence": [first],
        }
    )
    assert [x["kind"] for x in ObservationIndex(path).page("series")] == [
        "relationship",
        "gap",
        "observation",
    ]
    assert db.page("series", before=first + 1)[0]["id"] == first
    for patch in [
        {"evidence": []},
        {"evidence": [first + 1]},
        {"task": "lab"},
        {"transcript": "private"},
        {"frame": "jpeg"},
        {"kind": "observation"},
    ]:
        with pytest.raises(ValueError):
            db.add(
                dict(
                    {
                        "task": "series",
                        "segment": "ep2",
                        "kind": "title",
                        "summary": "Unsure",
                        "evidence": [first],
                    },
                    **patch,
                )
            )
    assert not db.page("lab")


def test_access(tmp_path):
    async def run():
        @web.middleware
        async def identity(request, handler):
            request[ACTOR_KEY] = (
                "owner:loopback" if request.headers.get("Test") else "guest"
            )
            request[SCOPES_KEY] = (
                frozenset({"*"}) if request.headers.get("Test") else frozenset()
            )
            return await handler(request)

        app = web.Application(middlewares=[identity])
        register_observations(app, tmp_path / "test.db")
        async with TestClient(TestServer(app)) as c:
            path = "/v1/observations?task=demo"
            assert (await c.get(path)).status == 403
            assert (await c.post(path, json={})).status == 403
            headers = {"Test": "1"}
            data = {
                "kind": "gap",
                "summary": "No signal",
                "segment": "trial",
                "task": "demo",
            }
            assert (await c.post(path, json=data, headers=headers)).status == 201
            response = await c.get(path, headers=headers)
            assert (await response.json())["events"][0]["kind"] == "gap"
            assert response.headers["Cache-Control"] == "no-store"

    asyncio.run(run())
