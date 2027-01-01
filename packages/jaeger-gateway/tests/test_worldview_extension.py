"""Gateway integration tests for the modular Worldview extension (routes, WS translation, tools, isolation, and auth)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.canonical_ws_events import session_event
from jaeger_gateway.canonical_ws_helpers import CallerContext, translate_hub_event
from jaeger_gateway.coordinator import RunCoordinator
from jaeger_gateway.server import create_gateway_app
from jaeger_gateway.store import GatewayStore
from jaeger_gateway.stream import SessionEventHub
from jaeger_gateway.tools import make_tool_registrar
from jaeger_gateway.tools.tools_worldview import register_worldview_tools
from jaeger_tools import ToolRegistry
from jaeger_worldview import WorldviewService


@pytest.mark.asyncio
async def test_worldview_routes_owner_guard_no_store_and_session_isolation(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gw.sqlite3")
    hub = SessionEventHub()
    coord = RunCoordinator(store=store, hub=hub, executor=lambda *_a, **_kw: {"content": "ok"})
    svc = WorldviewService(enabled=True)
    from jaeger_gateway.plugin_runtime import PluginRuntime
    plugins = PluginRuntime(store)
    plugins.install("worldview")
    assert plugins.set_enabled("worldview", True)["loaded"]
    app = create_gateway_app(
        plugin_runtime=plugins,
        store=store,
        coordinator=coord,
        hub=hub,
        auth=GatewayAuthPolicy(allow_loopback_unauthenticated=True),
        worldview_provider=lambda: svc,
    )
    sess_a = store.create_session(title="Session A")["session_id"]
    sess_b = store.create_session(title="Session B")["session_id"]

    async with TestClient(TestServer(app)) as client:
        # 1. GET /v1/worldview/state returns deterministic offline fixtures + Cache-Control: no-store
        r = await client.get(f"/v1/worldview/state?session_id={sess_a}")
        assert r.status == 200
        assert r.headers.get("Cache-Control") == "no-store"
        data = await r.json()
        assert data["ok"] is True
        assert data["is_fixture"] is True and data["is_live"] is False
        assert len(data["events"]) == 6
        assert data["selected_event_id"] is None

        # 2. POST /v1/worldview/select persists selection per session and does NOT leak to sess_b
        r_sel = await client.post("/v1/worldview/select", json={"session_id": sess_a, "event_id": "wv-eq-tokyo-01"})
        assert r_sel.status == 200
        assert r_sel.headers.get("Cache-Control") == "no-store"
        sel_body = await r_sel.json()
        assert sel_body["selected_event"]["event_id"] == "wv-eq-tokyo-01"

        r_b = await client.get(f"/v1/worldview/state?session_id={sess_b}")
        assert (await r_b.json())["selected_event_id"] is None

        # 3. Unknown event ID fails safely with 404
        r_bad = await client.post("/v1/worldview/select", json={"session_id": sess_a, "event_id": "wv-does-not-exist"})
        assert r_bad.status == 404

        # 4. Focus command with NO attached client reports accepted=True, delivered=False, client_available=False
        r_cmd1 = await client.post(
            "/v1/worldview/command",
            json={"session_id": sess_a, "command": "worldview.focusEvent", "payload": {"event_id": "wv-eq-chile-03"}},
        )
        assert r_cmd1.status == 200
        rec1 = (await r_cmd1.json())["receipt"]
        assert rec1["accepted"] is True and rec1["delivered"] is False and rec1["applied"] is False
        assert rec1["client_available"] is False

        # 5. Attach client presence -> command delivered -> ack transitions to applied=True
        r_pres = await client.post("/v1/worldview/presence", json={"session_id": sess_a, "client_id": "ui-1", "action": "attach"})
        assert r_pres.status == 200
        r_cmd2 = await client.post(
            "/v1/worldview/command",
            json={"session_id": sess_a, "command": "worldview.focusEvent", "payload": {"event_id": "wv-eq-alaska-02"}},
        )
        assert r_cmd2.status == 200
        rec2 = (await r_cmd2.json())["receipt"]
        assert rec2["delivered"] is True and rec2["applied"] is False

        r_ack = await client.post(
            "/v1/worldview/ack",
            json={"session_id": sess_a, "command_id": rec2["command_id"], "applied": True},
        )
        assert r_ack.status == 200
        assert (await r_ack.json())["receipt"]["applied"] is True

        # 6. Disabling Worldview returns 503 cleanly without crashing Gateway health
        svc.set_enabled(False)
        r_dis = await client.get(f"/v1/worldview/state?session_id={sess_a}")
        assert r_dis.status == 503
        r_health = await client.get("/health")
        assert r_health.status == 200


def test_worldview_hub_event_translation_and_scoped_tools(tmp_path: Path) -> None:
    tr1 = translate_hub_event({"event": "worldview.eventSelected", "session_id": "s1", "payload": {"event_id": "wv-eq-tokyo-01"}, "generation": 1})
    assert tr1 is not None and tr1[0] == "worldview.eventSelected" and tr1[1]["event_id"] == "wv-eq-tokyo-01"

    tr2 = translate_hub_event({"event": "worldview.command", "session_id": "s1", "payload": {"command": "worldview.focusEvent", "command_id": "wvcmd_1", "event_id": "wv-eq-alaska-02"}, "generation": 1})
    assert tr2 is not None and tr2[0] == "worldview.command" and tr2[1]["command"] == "worldview.focusEvent"

    ev_frame = session_event(
        {"seq": 42, "event": "worldview.command", "session_id": "s1", "payload": {"request_id": "req_99", "command": "worldview.focusEvent", "command_id": "wvcmd_1", "event_id": "wv-eq-alaska-02"}, "generation": 1},
        session_id="s1",
        authority_epoch=1,
        caller=CallerContext(),
    )
    assert ev_frame is not None and ev_frame["event"] == "worldview.command" and ev_frame["payload"]["event_id"] == "wv-eq-alaska-02"

    hub = SessionEventHub()
    svc = WorldviewService(enabled=True)
    tools = ToolRegistry(workspace=tmp_path)
    rt = SimpleNamespace(portable_core=False, tools=tools, hub=hub, worldview=svc)
    reg = make_tool_registrar(rt)
    register_worldview_tools(rt, reg)

    names = {t["name"] for t in tools.list_tools()}
    assert {
        "worldview_get_selected_event",
        "worldview_list_events",
        "worldview_focus_event",
        "worldview_set_layer_visibility",
    } <= names

    res_list = tools.execute("worldview_list_events", {"session_id": "s1"})
    assert res_list.ok is True and "wv-eq-tokyo-01" in res_list.output

    res_focus = tools.execute("worldview_focus_event", {"session_id": "s1", "event_id": "wv-eq-chile-03"})
    assert res_focus.ok is True and "wv-eq-chile-03" in res_focus.output

    res_sel = tools.execute("worldview_get_selected_event", {"session_id": "s1"})
    assert res_sel.ok is True and "wv-eq-chile-03" in res_sel.output

    res_bad = tools.execute("worldview_focus_event", {"session_id": "s1", "event_id": "wv-invalid"})
    assert res_bad.ok is False

    res_layer = tools.execute("worldview_set_layer_visibility", {"session_id": "s1", "layer_id": "seismic", "visible": False})
    assert res_layer.ok is True and svc.get_state("s1")["visible_layers"]["seismic"] is False
