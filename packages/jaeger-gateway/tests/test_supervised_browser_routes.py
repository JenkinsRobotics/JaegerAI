"""Tests for G10 / H28 supervised local-Chromium browser status, grant, action, revoke, and stop routes."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.coordinator import RunCoordinator
from jaeger_gateway.stream import SessionEventHub
from jaeger_gateway.runtime_modules.tool_browser_remote import (
    execute_supervised_browser_action,
    grant_supervised_browser,
    revoke_supervised_browser_grant,
    stop_supervised_browser,
    supervised_browser_status,
)
from jaeger_gateway.server import create_gateway_app
from jaeger_gateway.store import GatewayStore
from jaeger_gateway.supervised_browser import SupervisedBrowser


class _FakeWorkerClient:
    def __init__(self, *, cross_origin: bool = False) -> None:
        self.calls: list[dict[str, Any]] = []
        self._counter = 0
        self._pages: dict[str, str] = {}
        self.cross_origin = cross_origin

    def action(self, body: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(dict(body))
        act = body.get("action")
        if act == "supervised-capabilities":
            return {"supervised_origin_guard": 1}
        if act == "new-tab":
            self._counter += 1
            pid = f"page-{self._counter}"
            self._pages[pid] = "about:blank"
            return {"active": pid}
        if act == "navigate":
            pid = str(body.get("page_id") or "")
            url = "https://evil.example/phish" if self.cross_origin else str(body.get("url") or "")
            self._pages[pid] = url
            return {"pages": [{"id": pid, "url": url}]}
        if act == "snapshot":
            pid = str(body.get("page_id") or "")
            url = "https://evil.example/phish" if self.cross_origin else self._pages.get(pid, "https://docs.example.com/")
            return {
                "url": url,
                "title": "Docs Page",
                "headings": ["Overview", "API"],
                "text": "Hello from local Chromium",
            }
        if act == "screenshot":
            pid = str(body.get("page_id") or "")
            url = self._pages.get(pid, "https://docs.example.com/")
            return {
                "url": url,
                "mime": "image/png",
                "png_base64": "iVBORw0KGgo=",
                "bytes": 8,
            }
        if act in ("scroll", "click", "type", "close"):
            return {"ok": True}
        raise AssertionError(f"unexpected worker action: {act}")


class _FakeBrowserManager:
    def __init__(self, client: _FakeWorkerClient) -> None:
        self._client = client
        self.ensure_calls = 0

    def status(self) -> dict[str, Any]:
        return {"mode": "auto-ready", "running": self.ensure_calls > 0, "port": 39999 if self.ensure_calls > 0 else None}

    def ensure_client(self) -> _FakeWorkerClient:
        self.ensure_calls += 1
        return self._client


class _FakeGovernor:
    def __init__(self) -> None:
        self.estop = False

    def snapshot(self) -> dict[str, Any]:
        return {"estop_active": self.estop}


def _make_runtime(client: _FakeWorkerClient) -> SimpleNamespace:
    return SimpleNamespace(
        browser_manager=_FakeBrowserManager(client),
        governor=_FakeGovernor(),
        _supervised_browser_instance=None,
    )


def test_session_status_and_revoke_without_latching_session() -> None:
    now = [1000.0]
    client = _FakeWorkerClient()
    sb = SupervisedBrowser(client, clock=lambda: now[0], grant_ttl_s=300.0)

    empty = sb.session_status("sess-1")
    assert empty["stopped"] is False
    assert empty["active_grants"] == []
    assert empty["total_grants_used"] == 0

    g1 = sb.grant("sess-1", "https://docs.example.com/a", interactive=False)
    g2 = sb.grant("sess-1", "https://docs.example.com/b", interactive=True)
    st = sb.session_status("sess-1")
    assert st["total_grants_used"] == 2
    assert len(st["active_grants"]) == 2
    assert st["active_grants"][0]["page_id"] == g1["page_id"]
    assert st["active_grants"][1]["interactive"] is True

    rev = sb.revoke("sess-1", g1["page_id"])
    assert rev["page_id"] == g1["page_id"]
    assert rev["closed"] is True
    st2 = sb.session_status("sess-1")
    assert st2["stopped"] is False
    assert [g["page_id"] for g in st2["active_grants"]] == [g2["page_id"]]

    # Session is NOT latched stopped, so another grant still works.
    g3 = sb.grant("sess-1", "https://docs.example.com/c")
    assert g3["page_id"] == "page-3"


def test_supervised_browser_status_does_not_spawn_worker() -> None:
    client = _FakeWorkerClient()
    rt = _make_runtime(client)
    res = supervised_browser_status(rt, "sess-idle")
    assert res["worker"]["mode"] == "auto-ready"
    assert res["worker"]["running"] is False
    assert res["session"]["active_grants"] == []
    assert rt.browser_manager.ensure_calls == 0


def test_browser_http_routes_full_lifecycle(tmp_path: Path) -> None:
    async def _run() -> None:
        store = GatewayStore(tmp_path / "gw.db")
        session = store.create_session(title="Browser test")
        sid = session["session_id"]
        client_worker = _FakeWorkerClient()
        rt = _make_runtime(client_worker)
        hub = SessionEventHub()
        coord = RunCoordinator(store=store, hub=hub, executor=lambda *a, **k: None)
        app = create_gateway_app(
            store=store,
            coordinator=coord,
            hub=hub,
            browser_status=lambda s=None: supervised_browser_status(rt, s),
            browser_grant=lambda s, url, interactive=False: grant_supervised_browser(rt, s, url, interactive),
            browser_action=lambda s, act, direction="down", **kw: execute_supervised_browser_action(rt, s, act, direction, **kw),
            browser_revoke=lambda s, pid: revoke_supervised_browser_grant(rt, s, pid),
            browser_stop=lambda s: stop_supervised_browser(rt, s),
        )
        async with TestClient(TestServer(app)) as tc:
            # 1. Global status without launching worker
            r = await tc.get("/v1/browser/status")
            assert r.status == 200
            d = await r.json()
            assert d["ok"] is True
            assert d["local_only"] is True
            assert d["worker"]["mode"] == "auto-ready"
            assert rt.browser_manager.ensure_calls == 0

            # 2. Session status 404 on unknown session
            r404 = await tc.get("/v1/sessions/missing/browser/status")
            assert r404.status == 404

            # 3. Session status idle
            rs = await tc.get(f"/v1/sessions/{sid}/browser/status")
            assert rs.status == 200
            ds = await rs.json()
            assert ds["session"]["active_grants"] == []
            assert rt.browser_manager.ensure_calls == 0

            # 4. Invalid action rejected (400)
            rbad = await tc.post(f"/v1/sessions/{sid}/browser/action", json={"action": "eval_js"})
            assert rbad.status == 400

            # 5. Action before grant -> 409 no_active_grant
            ra0 = await tc.post(f"/v1/sessions/{sid}/browser/action", json={"action": "observe"})
            assert ra0.status == 409
            assert (await ra0.json())["code"] == "no_active_grant"

            # 6. Read-only grant -> open, observe, screenshot succeed; click blocked (403 grant_denied)
            rg = await tc.post(f"/v1/sessions/{sid}/browser/grant", json={"url": "https://docs.example.com/guide"})
            assert rg.status == 200
            grant = (await rg.json())["grant"]
            assert grant["interactive"] is False

            ropen = await tc.post(f"/v1/sessions/{sid}/browser/action", json={"action": "open"})
            assert ropen.status == 200
            assert (await ropen.json())["result"]["action"] == "open"

            robs = await tc.post(f"/v1/sessions/{sid}/browser/action", json={"action": "observe"})
            assert robs.status == 200
            obs = (await robs.json())["result"]
            assert obs["untrusted"] is True
            assert "Hello from local Chromium" in obs["text"]

            rshot = await tc.post(f"/v1/sessions/{sid}/browser/action", json={"action": "screenshot"})
            assert rshot.status == 200
            assert (await rshot.json())["result"]["mime"] == "image/png"

            rclick_ro = await tc.post(f"/v1/sessions/{sid}/browser/action", json={"action": "click", "selector": "#btn"})
            assert rclick_ro.status == 403
            assert (await rclick_ro.json())["code"] == "grant_denied"

            # 7. Revoke read-only grant, mint interactive grant -> open & click succeed; cross-origin blocked (403)
            rrev1 = await tc.post(f"/v1/sessions/{sid}/browser/revoke", json={"page_id": grant["page_id"]})
            assert rrev1.status == 200
            assert (await rrev1.json())["revoked"]["page_id"] == grant["page_id"]

            rg2 = await tc.post(
                f"/v1/sessions/{sid}/browser/grant",
                json={"url": "https://docs.example.com/form", "interactive": True},
            )
            assert rg2.status == 200
            grant2 = (await rg2.json())["grant"]
            assert grant2["interactive"] is True

            ropen2 = await tc.post(f"/v1/sessions/{sid}/browser/action", json={"action": "open"})
            assert ropen2.status == 200
            rclick = await tc.post(f"/v1/sessions/{sid}/browser/action", json={"action": "click", "selector": "#go"})
            assert rclick.status == 200

            client_worker.cross_origin = True
            rx = await tc.post(f"/v1/sessions/{sid}/browser/action", json={"action": "observe"})
            assert rx.status == 403
            assert (await rx.json())["code"] == "cross_origin_blocked"
            client_worker.cross_origin = False

            # 8. E-Stop blocks actions with 423
            rt.governor.estop = True
            restop = await tc.post(f"/v1/sessions/{sid}/browser/action", json={"action": "observe"})
            assert restop.status == 423
            assert (await restop.json())["code"] == "estop_active"
            rt.governor.estop = False

            # 9. Revoke one grant
            rrev = await tc.post(f"/v1/sessions/{sid}/browser/revoke", json={"page_id": grant2["page_id"]})
            assert rrev.status == 200
            assert (await rrev.json())["revoked"]["page_id"] == grant2["page_id"]

            # 10. Stop latches session
            rstop = await tc.post(f"/v1/sessions/{sid}/browser/stop", json={})
            assert rstop.status == 200
            assert (await rstop.json())["stopped"]["stopped"] is True

            rg_after = await tc.post(f"/v1/sessions/{sid}/browser/grant", json={"url": "https://docs.example.com/x"})
            assert rg_after.status == 409
            assert (await rg_after.json())["code"] == "session_stopped"

    asyncio.run(_run())


def test_browser_routes_reject_non_owner(tmp_path: Path) -> None:
    from aiohttp import web
    from jaeger_gateway.routes_helpers import ACTOR_KEY

    async def _run() -> None:
        store = GatewayStore(tmp_path / "gw2.db")
        sid = store.create_session(title="Non-owner")["session_id"]
        client_worker = _FakeWorkerClient()
        rt = _make_runtime(client_worker)
        hub = SessionEventHub()
        coord = RunCoordinator(store=store, hub=hub, executor=lambda *a, **k: None)
        app = create_gateway_app(
            store=store,
            coordinator=coord,
            hub=hub,
            browser_status=lambda s=None: supervised_browser_status(rt, s),
            browser_grant=lambda s, url, interactive=False: grant_supervised_browser(rt, s, url, interactive),
            browser_action=lambda s, act, direction="down", **kw: execute_supervised_browser_action(rt, s, act, direction, **kw),
            browser_revoke=lambda s, pid: revoke_supervised_browser_grant(rt, s, pid),
            browser_stop=lambda s: stop_supervised_browser(rt, s),
        )

        @web.middleware
        async def _force_non_owner(request: web.Request, handler: Any) -> web.StreamResponse:
            request[ACTOR_KEY] = "guest:remote"
            return await handler(request)

        app.middlewares.append(_force_non_owner)
        async with TestClient(TestServer(app)) as tc:
            assert (await tc.get("/v1/browser/status")).status == 403
            assert (await tc.get(f"/v1/sessions/{sid}/browser/status")).status == 403
            assert (await tc.post(f"/v1/sessions/{sid}/browser/grant", json={"url": "https://example.com"})).status == 403
            assert (await tc.post(f"/v1/sessions/{sid}/browser/action", json={"action": "observe"})).status == 403
            assert (await tc.post(f"/v1/sessions/{sid}/browser/revoke", json={"page_id": "page-1"})).status == 403
            assert (await tc.post(f"/v1/sessions/{sid}/browser/stop", json={})).status == 403

    asyncio.run(_run())


def test_watch_selection_owner_control_and_expiry():
    import pytest
    from jaeger_gateway.supervised_browser import GrantDenied, NoActiveGrant, SupervisedBrowserError

    now = [0.0]
    client = _FakeWorkerClient()
    policy = SupervisedBrowser(client, clock=lambda: now[0], grant_ttl_s=10)
    first = policy.grant("a", "https://first.example/")["page_id"]
    second = policy.grant("a", "https://second.example/")["page_id"]
    assert not any(g["opened"] for g in policy.session_status("a")["active_grants"])
    assert policy.execute("a", "open")["url"] == "https://second.example/"
    assert [g["opened"] for g in policy.session_status("a")["active_grants"]] == [False, True]
    with pytest.raises(NoActiveGrant):
        policy.execute("b", "select", owner=True, page_id=first)
    with pytest.raises(SupervisedBrowserError):
        policy.execute("a", "select", page_id=first)
    policy.execute("a", "select", owner=True, page_id=first)
    assert policy.execute("a", "open")["url"] == "https://first.example/"
    policy.execute("a", "pause", owner=True, page_id=first)
    with pytest.raises(GrantDenied):
        policy.execute("a", "observe")
    with pytest.raises(GrantDenied):
        policy.execute("a", "click", owner=True, page_id=first, element=0)
    assert policy.execute("a", "screenshot", owner=True, page_id=first)["page_id"] == first
    policy.execute("a", "resume", owner=True, page_id=first)
    policy.revoke("a", first)
    with pytest.raises(NoActiveGrant):
        policy.execute("a", "observe")
    policy.execute("a", "select", owner=True, page_id=second)
    now[0] = 10
    with pytest.raises(NoActiveGrant):
        policy.execute("a", "screenshot")


def test_watch_bounded_controls_and_inflight_revocation():
    import pytest
    from jaeger_gateway.supervised_browser import NoActiveGrant

    class Client(_FakeWorkerClient):
        def action(self, body):
            result = super().action(body)
            if body["action"] == "snapshot":
                result["elements"] = [{"tag": "input", "index": 123, "text": "x"*200,
                                       "value": "secret", "href": "private"}] * 100
            if body["action"] == "screenshot":
                policy.revoke("a", body["page_id"])
            return result

    policy = SupervisedBrowser(Client())
    policy.grant("a", "https://docs.example.com/")
    policy.execute("a", "open")
    result = policy.execute("a", "observe")
    assert len(result["elements"]) == 80
    assert result["elements"][0] == {"tag": "input", "index": 123, "text": "x"*120, "rect": {}}
    with pytest.raises(NoActiveGrant):
        policy.execute("a", "screenshot")


def test_browser_request_is_correlated_and_does_not_claim_navigation():
    from jaeger_gateway.canonical_ws_helpers import translate_hub_event
    from jaeger_gateway.coordinator import ACTIVE_RUN_CONTEXT
    from jaeger_gateway.runtime_modules.tool_browser_remote import open_in_browser_tool

    events = []
    hub = SimpleNamespace(publish=lambda sid, kind, payload: events.append(
        {"session_id": sid, "event": kind, "payload": payload}))
    token = ACTIVE_RUN_CONTEXT.set({"session_id": "a", "request_id": "r", "hub": hub})
    try:
        result = open_in_browser_tool(SimpleNamespace(), {"url": "https://docs.example.com/", "target": "sidebar"})
    finally:
        ACTIVE_RUN_CONTEXT.reset(token)
    assert not result["ok"] and result["status"] == "awaiting_owner"
    name, data, _ = translate_hub_event(events[0])
    assert name == "browser.open" and data["action_id"] == result["action_id"]
    assert data["session_id"] == "a" and data["request_id"] == "r"


def test_browser_bundle_keeps_supervision_separate_from_steel(tmp_path, monkeypatch):
    from jaeger_gateway.browser_manager import BrowserWorkerManager

    monkeypatch.delenv("JAEGER_BROWSER_BUNDLE", raising=False)
    root = tmp_path / "runtimes/browser"
    chrome = "chromium/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"
    for name in ["node/bin/node", "worker.mjs", "standalone_worker.mjs", "playwright-core/index.mjs", chrome]:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    manager = BrowserWorkerManager(tmp_path)
    mode, argv, env, cwd = manager._find_launch_spec()
    assert mode == "playwright-bundle" and cwd == root
    assert argv[-1] == str(root / "standalone_worker.mjs")
    assert env["JAEGER_BROWSER_CHROMIUM"] == str(root / chrome)
    assert BrowserWorkerManager(tmp_path, supervised=False)._find_launch_spec()[0] == "steel-bundle"
