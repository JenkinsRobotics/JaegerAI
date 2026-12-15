"""Exercise activation through the owner routes and a disposable routine store."""

import pytest
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from jaeger_orchestration.routines import RoutineStore

from jaeger_gateway.routes_grokbot import register_grokbot_routes
from jaeger_gateway.routes_helpers import ACTOR_KEY, SCOPES_KEY

pytestmark = pytest.mark.asyncio
URL = "/v1/routines"
DRAFT = {"name": "Daily", "instruction": "Summarize", "cron_expr": "0 8 * * *"}


@pytest_asyncio.fixture
async def api(tmp_path):
    store = RoutineStore(tmp_path)

    @web.middleware
    async def auth(request, handler):
        request[ACTOR_KEY] = "owner:loopback"
        request[SCOPES_KEY] = frozenset({"read" if "Restricted" in request.headers else "*"})
        return await handler(request)

    app = web.Application(middlewares=[auth])
    register_grokbot_routes(app, grokbot_team={"routines": store})
    async with TestClient(TestServer(app)) as client:
        yield client, store


async def test_default_paused_and_explicit_toggle(api):
    client, store = api
    response = await client.post(URL, json=DRAFT)
    assert response.status == 201
    row = (await response.json())["routine"]
    rid = row["routine_id"]
    assert row["enabled"] is False and store.get(rid).enabled is False
    assert (await client.patch(f"{URL}/{rid}", json={})).status == 400
    for enabled in (True, False):
        response = await client.patch(f"{URL}/{rid}", json={"enabled": enabled})
        assert response.status == 200 and store.get(rid).enabled is enabled


@pytest.mark.parametrize("value", ["false", "true", 0, 1, None, [], {}])
async def test_non_boolean_cannot_mutate(api, value):
    client, store = api
    original = store.save_routine(**DRAFT, bot_id="chief", enabled=False)
    path = f"{URL}/{original.routine_id}"
    patch = await client.patch(path, json={"enabled": value})
    create = await client.post(URL, json={**DRAFT, "enabled": value})
    assert patch.status == create.status == 400
    assert store.list_routines() == [original]


@pytest.mark.parametrize("enabled", [True, False])
async def test_partial_edit_preserves_definition_and_activation(api, enabled):
    client, store = api
    fields = dict(bot_id="writer", trigger_type="interval", interval_s=120, name="Report",
                  instruction="Review", timezone="UTC", deliver_to="silent", folder="project",
                  event_source="calendar", event_filter="meetings", timeout_s=60, enabled=enabled)
    created = await client.post(URL, json=fields)
    rid = (await created.json())["routine"]["routine_id"]
    due = store.get(rid).next_run_at
    edit = await client.post(URL, json={"routine_id": rid, "name": "Updated"})
    assert store.get(rid).next_run_at == due
    assert edit.status == 201
    saved = store.get(rid).to_dict()
    assert {k: saved[k] for k in fields} == {**fields, "name": "Updated"}
    wrong = await client.post(URL, json={**DRAFT, "routine_id": rid, "bot_id": "other"})
    assert wrong.status == 403 and store.get(rid).to_dict() == saved


@pytest.mark.parametrize("rid,status", [(None, 400), (" ", 400), (0, 400), ("gone", 404)])
async def test_invalid_edit_never_creates(api, rid, status):
    client, store = api
    response = await client.post(URL, json={**DRAFT, "routine_id": rid})
    assert response.status == status and not store.list_routines()


async def test_restricted_owner_cannot_activate_or_create(api):
    client, store = api
    original = store.save_routine(**DRAFT, bot_id="chief", enabled=False)
    headers = {"Restricted": "yes"}
    create = await client.post(URL, headers=headers, json={**DRAFT, "enabled": True})
    patch = await client.patch(f"{URL}/{original.routine_id}", headers=headers, json={"enabled": True})
    assert create.status == patch.status == 403
    assert store.list_routines() == [original]
