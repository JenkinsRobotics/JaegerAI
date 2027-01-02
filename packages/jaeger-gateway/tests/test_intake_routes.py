"""KI-0 intake routes: ``/v1/intake/status`` and ``/v1/intake/sources`` are metadata-only.

The switch is the safety boundary for reading Matthew's mail, messages, calendar, notes,
files and AI chats, so this proves: a fresh install lists every source disabled, only the
local owner can flip a switch, nothing served over HTTP carries item text, and the
lazy default store lands where ``JAEGER_INTAKE_DB`` points (never a real home in tests).
All data is synthetic.
"""

from __future__ import annotations

import json

import pytest
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway import (
    GatewayAuthPolicy,
    GatewayStore,
    RunCoordinator,
    SessionEventHub,
    create_gateway_app,
)
from jaeger_memory.intake import SOURCE_KINDS, IntakeStore

OWNER = {"Sec-Fetch-Site": "same-origin"}
JSON = {"Content-Type": "application/json"}
SOURCES = "/v1/intake/sources"
STATUS = "/v1/intake/status"
FAKE_SECRET = "sk-fixture0123456789abcdefghij"


@pytest.fixture(autouse=True)
def isolate_intake_server(monkeypatch):
    """Model a standalone loopback API even when launched by a WebUI Gateway."""
    monkeypatch.delenv("JAEGER_INTAKE_POLLING", raising=False)
    monkeypatch.delenv("JAEGER_WEBUI_DIR", raising=False)
    monkeypatch.delenv("JAEGER_WEB_PORTAL_CONFIG", raising=False)


def _app(store: GatewayStore, intake_store: IntakeStore | None = None, *, auth: GatewayAuthPolicy | None = None):
    hub = SessionEventHub()
    coord = RunCoordinator(store=store, hub=hub, executor=lambda *_: pytest.fail("unexpected dispatch"))
    return create_gateway_app(store=store, coordinator=coord, hub=hub, intake_store=intake_store, auth=auth)


async def _get_json(client: TestClient, url: str, headers: dict | None = None) -> tuple[int, dict]:
    response = await client.get(url, headers=headers or {})
    return response.status, await response.json()


@pytest.fixture
def intake_store(tmp_path) -> IntakeStore:
    return IntakeStore(tmp_path / "intake" / "intake.sqlite3")


@pytest.mark.asyncio
async def test_fresh_install_lists_every_source_disabled_and_exposes_no_content(tmp_path, intake_store):
    store = GatewayStore(tmp_path / "gw")
    intake_store.set_enabled("mail:all", True)
    intake_store.commit_items(
        "mail:all", "live", "msg-1", [{"source_id": "msg-1", "kind": "mail", "title": f"Re: {FAKE_SECRET}", "text": f"token {FAKE_SECRET}"}]
    )
    intake_store.record_source_state("notes:all", "needs_permission", error="probe: needs_permission")
    app = _app(store, intake_store)
    async with TestClient(TestServer(app)) as client:
        status, sources = await _get_json(client, SOURCES)
        assert status == 200
        assert sources["enabled_count"] == 1  # mail was switched on by the owner
        listed = {entry["source_id"]: entry for entry in sources["sources"]}
        assert set(listed) == {f"{kind}:all" for kind in SOURCE_KINDS}
        assert [k for k, v in listed.items() if v["enabled"]] == ["mail:all"]
        assert listed["notes:all"]["status"] == "needs_permission"
        assert listed["mail:all"]["enabled"] is True and listed["mail:all"]["registered"] is True

        code, status_body = await _get_json(client, STATUS)
        assert code == 200
        intake = status_body["intake"]
        assert "db_path" not in intake and "db" not in intake
        assert intake["sources_total"] == 14 and intake["sources_enabled"] == ["mail:all"]
        assert intake["items_total"] == 1 and intake["items_pending"] == 1
        assert intake["local_only"] is True and intake["watermarks"][0]["cursor"] == "msg-1"
        for body in (sources, status_body):
            dumped = json.dumps(body)
            assert FAKE_SECRET not in dumped and "token " not in dumped, "no item text over HTTP"
            assert "/Users/" not in dumped and "tmp_path" not in dumped


@pytest.mark.asyncio
async def test_switch_requires_local_owner_and_persists(tmp_path, intake_store):
    store = GatewayStore(tmp_path / "gw")
    app = _app(store, intake_store)
    async with TestClient(TestServer(app)) as client:
        response = await client.put(f"{SOURCES}/notes:all", headers={**OWNER, **JSON}, json={"enabled": True})
        assert response.status == 200 and response.headers["Cache-Control"] == "no-store"
        assert (await response.json())["source"] == {"source_id": "notes:all", "enabled": True}
        assert intake_store.is_enabled("notes:all") is True, "the switch persisted in the intake DB"
        code, body = await _get_json(client, SOURCES)
        assert code == 200 and body["enabled_count"] == 1

        assert (await client.put(f"{SOURCES}/mail:ghost", headers={**OWNER, **JSON}, json={"enabled": True})).status == 404
        assert (await client.put(f"{SOURCES}/notes:all", headers={**OWNER, **JSON}, json={"enabled": "yes"})).status == 400
        assert (await client.put(f"{SOURCES}/notes:all", headers=OWNER, data="enabled=false")).status == 415
        assert intake_store.is_enabled("notes:all") is True, "rejected requests never touch the switch"
        assert intake_store.get_source("mail:ghost") is None, "unknown ids are never auto-created"
        # A loopback request with no headers at all is still the local owner (auth.py's
        # loopback rule); what is refused is a non-owner actor, covered by the token test.
        plain = await client.put(f"{SOURCES}/notes:all", headers=JSON, json={"enabled": False})
        assert plain.status == 200 and intake_store.is_enabled("notes:all") is False
        assert (await client.put(f"{SOURCES}/notes:all", headers={**OWNER, **JSON}, json={"enabled": True})).status == 200
        assert intake_store.is_enabled("notes:all") is True


@pytest.mark.asyncio
async def test_non_owner_and_unauthenticated_callers_cannot_read_or_flip(tmp_path, intake_store):
    store = GatewayStore(tmp_path / "gw")
    policy = GatewayAuthPolicy(tokens={"fixture-token-not-a-real-secret": "agent:fixture"})
    app = _app(store, intake_store, auth=policy)
    bearer = {"Authorization": "Bearer fixture-token-not-a-real-secret"}
    async with TestClient(TestServer(app)) as client:
        for url in (STATUS, SOURCES):
            assert (await client.get(url)).status == 401, "no credentials: fail-closed at the middleware"
            assert (await client.get(url, headers=bearer)).status == 403, "a token is not the owner"
        assert (await client.put(f"{SOURCES}/mail:all", headers=bearer, json={"enabled": True})).status == 403
        assert intake_store.list_sources() and all(row["enabled"] is False for row in intake_store.list_sources())


@pytest.mark.asyncio
async def test_lazy_default_store_uses_the_env_override_not_the_real_home(tmp_path, monkeypatch):
    monkeypatch.setenv("JAEGER_INTAKE_DB", str(tmp_path / "lazy" / "intake.sqlite3"))
    store = GatewayStore(tmp_path / "gw")
    app = _app(store)  # no intake_store passed
    assert not (tmp_path / "lazy").exists(), "constructing the app never touches the intake DB"
    async with TestClient(TestServer(app)) as client:
        code, body = await _get_json(client, STATUS)
        assert code == 200 and body["intake"]["sources_total"] == 14
    assert (tmp_path / "lazy" / "intake.sqlite3").is_file()


@pytest.mark.asyncio
async def test_gateway_polling_context_uses_route_store_and_stops(tmp_path, intake_store, monkeypatch):
    import threading

    from jaeger_gateway.runtime_modules.intake_runtime_service import IntakeRuntimeService
    from jaeger_memory.intake import readers
    from jaeger_orchestration import ResourceGovernor

    services = []
    done = threading.Event()
    original = IntakeRuntimeService.tick

    def observe(service):
        result = original(service)
        services.append(service)
        done.set()
        return result

    monkeypatch.setattr(IntakeRuntimeService, "tick", observe)
    monkeypatch.setattr(readers, "default_readers", lambda: {"mail": sentinel})
    sentinel = object()  # any attempt to probe while disabled fails the test
    monkeypatch.setenv("JAEGER_INTAKE_POLLING", "1")
    store = GatewayStore(tmp_path / "gw")
    hub = SessionEventHub()
    coord = RunCoordinator(store=store, hub=hub, executor=lambda *_: pytest.fail("unexpected dispatch"))
    app = create_gateway_app(store=store, coordinator=coord, hub=hub, intake_store=intake_store,
                             governor=ResourceGovernor())
    async with TestClient(TestServer(app)):
        assert done.wait(2)
        service, = services
        assert service.store is intake_store
        assert service.scheduler.reader("mail") is sentinel
        thread = service._thread
        assert thread.is_alive()
    assert not thread.is_alive()
    assert intake_store.enabled_sources() == []


@pytest.mark.asyncio
async def test_two_gateway_listeners_share_one_polling_owner(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from aiohttp import web
    from jaeger_gateway.routes_intake import register_intake_routes
    from jaeger_orchestration import ResourceGovernor

    monkeypatch.setenv("JAEGER_INTAKE_POLLING", "1")
    monkeypatch.delenv("JAEGER_INTAKE_DB", raising=False)
    runtime = SimpleNamespace(state_dir=tmp_path)
    api, ui = web.Application(), web.Application()
    for app in (api, ui):
        register_intake_routes(app, governor=ResourceGovernor(), runtime=runtime)
    async with TestClient(TestServer(api)):
        service = runtime.intake_service
        thread = service._thread
        async with TestClient(TestServer(ui)):
            assert runtime.intake_service is service
            assert (tmp_path / "intake" / "intake.sqlite3").is_file()
        assert thread.is_alive()
    assert not thread.is_alive() and runtime.intake_service is None


@pytest.mark.asyncio
async def test_first_listener_can_exit_and_restart_while_ui_survives(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from aiohttp import web
    from jaeger_gateway.routes_intake import register_intake_routes
    from jaeger_orchestration import ResourceGovernor

    monkeypatch.setenv("JAEGER_INTAKE_POLLING", "1")
    monkeypatch.delenv("JAEGER_INTAKE_DB", raising=False)
    runtime = SimpleNamespace(state_dir=tmp_path)

    from jaeger_gateway.routes_helpers import ACTOR_KEY

    @web.middleware
    async def fixture_owner(request, handler):
        request[ACTOR_KEY] = "owner:loopback"
        return await handler(request)

    def listener():
        app = web.Application(middlewares=[fixture_owner])
        register_intake_routes(app, governor=ResourceGovernor(), runtime=runtime)
        return TestClient(TestServer(app))

    async with listener() as first, listener() as ui:
        service = runtime.intake_service
        thread = service._thread
        await first.close()
        assert thread.is_alive() and (await ui.get(STATUS)).status == 200
        async with listener():
            assert runtime.intake_service is service and service._thread is thread
        assert (await ui.get(STATUS)).status == 200
    assert not thread.is_alive() and runtime.intake_service is None
