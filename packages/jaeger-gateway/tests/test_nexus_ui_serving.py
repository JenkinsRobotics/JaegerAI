"""Nexus is the only web UI: the Gateway serves its build at "/" with single-page-app fallback.

Disposable server (TestServer on a free loopback port, temp state); no model calls.
"""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any, AsyncIterator

import pytest
from aiohttp import web
from aiohttp.client_exceptions import WSServerHandshakeError
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app
from jaeger_gateway.web_login import set_web_password
from jaeger_gateway.contracts import CANONICAL_WS_PATH
from jaeger_gateway.routes_nexus_ui import APP_KEY_NEXUS_UI_DIR, NEXUS_UI_DIR_ENV, nexus_ui_dir

INDEX_HTML = "<!doctype html><html><head><title>Nexus</title></head><body>Nexus shell</body></html>"
APP_JS = "console.log('nexus bundle');"
HTML = {"Accept": "text/html,application/xhtml+xml,*/*;q=0.8"}


def _write_build(root: Path, *, index: str = INDEX_HTML) -> Path:
    (root / "assets").mkdir(parents=True, exist_ok=True)
    (root / "index.html").write_text(index, encoding="utf-8")
    (root / "assets" / "app-abc123.js").write_text(APP_JS, encoding="utf-8")
    (root / "favicon.svg").write_text("<svg/>", encoding="utf-8")
    return root


@pytest.fixture
def nexus_build(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    build = _write_build(tmp_path / "nexus-dist")
    monkeypatch.setenv(NEXUS_UI_DIR_ENV, str(build))
    return build


@pytest.fixture
def no_build(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Neither the environment variable nor the default checkout build exists."""
    monkeypatch.delenv(NEXUS_UI_DIR_ENV, raising=False)
    checkout = tmp_path / "checkout"
    monkeypatch.setattr("jaeger_gateway.routes_nexus_ui.runtime_source_root", lambda: checkout)
    return checkout


@contextlib.asynccontextmanager
async def _served(tmp_path: Path, **extra: Any) -> AsyncIterator[tuple[TestClient, web.Application]]:
    store, hub = GatewayStore(tmp_path / "gateway.sqlite3"), SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *_: {})
    app = create_gateway_app(store=store, coordinator=coordinator, hub=hub, **extra)
    try:
        async with TestClient(TestServer(app)) as client:
            if APP_KEY_NEXUS_UI_DIR in app or extra.get("static_ui_dir"):
                password = "disposable test phrase"
                set_web_password(tmp_path, "sample", password)
                response = await client.post("/web/login",
                    headers={"Origin": str(client.make_url("/")).rstrip("/")},
                    data={"username": "sample", "password": password}, allow_redirects=False)
                assert response.status == 303
            yield client, app
    finally:
        coordinator.close()


@pytest.mark.asyncio
async def test_env_var_build_is_served_at_root_with_spa_fallback(tmp_path: Path, nexus_build: Path) -> None:
    async with _served(tmp_path) as (_, app):
        assert app[APP_KEY_NEXUS_UI_DIR] == nexus_build.resolve()
    assert nexus_ui_dir() == nexus_build.resolve()
    async with _served(tmp_path) as (client, _):
        for path in ("/", "/index.html", "/sessions/abc123", "/settings/models"):
            response = await client.get(path, headers=HTML)
            assert response.status == 200, path
            assert await response.text() == INDEX_HTML
            assert response.headers["Content-Type"].startswith("text/html")
            assert "no-store" in response.headers["Cache-Control"]
        # A no-preference client on a deep link still receives the document.
        assert (await client.get("/deep/link", headers={"Accept": "*/*"})).status == 200
        assert (await client.get("/")).status == 200  # no Accept header at all


@pytest.mark.asyncio
async def test_static_assets_from_the_build_are_served_as_files(tmp_path: Path, nexus_build: Path) -> None:
    async with _served(tmp_path) as (client, _):
        bundle = await client.get("/assets/app-abc123.js")
        assert bundle.status == 200
        assert await bundle.text() == APP_JS
        assert "javascript" in bundle.headers["Content-Type"]
        assert "immutable" in bundle.headers["Cache-Control"]
        icon = await client.get("/favicon.svg", headers=HTML)
        assert icon.status == 200
        assert (await icon.read()) == b"<svg/>"
        # Missing files fall back to the shell, never a directory listing.
        assert (await client.get("/assets/missing.js", headers=HTML)).status == 200


@pytest.mark.asyncio
async def test_existing_routes_health_and_websockets_keep_working(tmp_path: Path, nexus_build: Path) -> None:
    async with _served(tmp_path) as (client, _):
        # API route: JSON, not the shell.
        listed = await client.get("/v1/sessions", headers=HTML)
        assert listed.status == 200
        assert (await listed.json())["sessions"] == []
        # Unknown API endpoints stay machine-readable 404s.
        missing_api = await client.get("/v1/does-not-exist", headers=HTML)
        assert missing_api.status == 404
        assert (await missing_api.json())["error"] == "Endpoint not available."
        # Unknown /api/* endpoints are owned by the Hermes-compatible phone bridge:
        # unauthenticated callers get the Hermes 401 JSON, never the SPA shell.
        missing_phone_api = await client.get("/api/nothing", headers=HTML)
        assert missing_phone_api.status == 401
        assert "application/json" in missing_phone_api.headers["Content-Type"]
        assert (await missing_phone_api.json())["error"] == "unauthenticated"
        assert "Nexus shell" not in await missing_phone_api.text()
        # Health is the health handler's JSON.
        health = await client.get("/health", headers=HTML)
        assert health.status == 200
        body = await health.json()
        assert body["ok"] is True and body["service"] == "jaeger-gateway"
        # WebSocket upgrade on the canonical RPC path keeps working, and an unknown
        # upgrade path is a 404 rather than HTML.
        async with client.ws_connect(CANONICAL_WS_PATH, origin=str(client.make_url("/")).rstrip("/")) as ws:
            hello = await ws.receive_json(timeout=5)
            assert hello["method"] == "event"
        with pytest.raises(WSServerHandshakeError) as rejected:
            await client.ws_connect("/nowhere")
        assert rejected.value.status == 404
        # Non-GET methods and explicit non-HTML requests are not the shell.
        assert (await client.post("/")).status == 405
        assert (await client.get("/unknown/route", headers={"Accept": "application/json"})).status == 404


@pytest.mark.asyncio
async def test_default_checkout_build_is_used_when_env_var_is_unset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    checkout = tmp_path / "checkout"
    _write_build(checkout / "frontend" / "nexus" / "dist")
    monkeypatch.delenv(NEXUS_UI_DIR_ENV, raising=False)
    monkeypatch.setattr("jaeger_gateway.routes_nexus_ui.runtime_source_root", lambda: checkout)
    async with _served(tmp_path) as (client, app):
        assert app[APP_KEY_NEXUS_UI_DIR] == (checkout / "frontend" / "nexus" / "dist").resolve()
        response = await client.get("/")
        assert response.status == 200
        assert await response.text() == INDEX_HTML


@pytest.mark.asyncio
async def test_without_any_build_the_gateway_behaves_as_before(tmp_path: Path, no_build: Path) -> None:
    assert nexus_ui_dir() is None
    async with _served(tmp_path) as (client, app):
        assert APP_KEY_NEXUS_UI_DIR not in app
        assert (await client.get("/")).status == 404
        assert (await client.get("/v1/sessions")).status == 200


@pytest.mark.asyncio
async def test_legacy_static_ui_is_still_served_when_nexus_is_absent(tmp_path: Path, no_build: Path) -> None:
    legacy = tmp_path / "legacy-web"
    legacy.mkdir()
    (legacy / "index.html").write_text("<html>legacy studio</html>", encoding="utf-8")
    async with _served(tmp_path, static_ui_dir=legacy) as (client, _):
        response = await client.get("/")
        assert response.status == 200
        assert "legacy studio" in await response.text()


@pytest.mark.asyncio
async def test_nexus_replaces_the_legacy_static_ui_when_both_exist(tmp_path: Path, nexus_build: Path) -> None:
    legacy = tmp_path / "legacy-web"
    legacy.mkdir()
    (legacy / "index.html").write_text("<html>legacy studio</html>", encoding="utf-8")
    async with _served(tmp_path, static_ui_dir=legacy) as (client, _):
        response = await client.get("/")
        assert response.status == 200
        assert await response.text() == INDEX_HTML


def test_env_var_without_index_falls_back_to_default_then_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(NEXUS_UI_DIR_ENV, str(tmp_path / "missing"))
    checkout = tmp_path / "checkout"
    monkeypatch.setattr("jaeger_gateway.routes_nexus_ui.runtime_source_root", lambda: checkout)
    assert nexus_ui_dir() is None
    _write_build(checkout / "frontend" / "nexus" / "dist")
    assert nexus_ui_dir() == (checkout / "frontend" / "nexus" / "dist").resolve()


@pytest.mark.asyncio
async def test_paths_outside_the_build_directory_are_never_served(tmp_path: Path, nexus_build: Path) -> None:
    (tmp_path / "secret.txt").write_text("secret", encoding="utf-8")
    async with _served(tmp_path) as (client, _):
        for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/assets/../../secret.txt"):
            response = await client.get(path, headers=HTML)
            assert response.status in (200, 404)
            assert "secret" not in await response.text()


def test_spa_catch_all_is_registered_after_every_other_route(tmp_path: Path, nexus_build: Path) -> None:
    app = create_gateway_app(
        store=GatewayStore(tmp_path / "gateway.sqlite3"), coordinator=None, hub=SessionEventHub(),  # type: ignore[arg-type]
    )
    canonical = [route.resource.canonical for route in app.router.routes()]
    # aiohttp registers a HEAD twin for every GET: the Nexus SPA routes are the last resources.
    assert canonical[-4:] == ["/", "/", "/{tail}", "/{tail}"]
    assert canonical.count("/") == 2 and canonical.count("/{tail}") == 2
