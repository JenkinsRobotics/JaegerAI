"""Tests for H53 Gateway plugin runtime, curated catalog, settings integration, and routes."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import Mock

from aiohttp.test_utils import TestClient, TestServer
import pytest

from jaeger_gateway import GatewayAuthPolicy, GatewayStore, create_gateway_app
from jaeger_gateway.extensions import ExtensionRegistry
from jaeger_gateway.navigation_market import read_market
from jaeger_gateway.plugin_runtime import PluginRuntime


def _make_app(tmp_path: Path):
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    runtime = PluginRuntime(store, plugins_dir=tmp_path / "plugins")
    app = create_gateway_app(
        store=store,
        coordinator=Mock(),
        hub=Mock(),
        auth=GatewayAuthPolicy(tokens={"owner-tok": "owner:loopback", "remote-owner-tok": "owner:remote", "guest-tok": "guest:test"}),
        plugin_runtime=runtime,
    )
    return app, store, runtime


@pytest.mark.asyncio
async def test_plugin_catalog_install_enable_hook_settings_and_uninstall(tmp_path: Path):
    app, _store, runtime = _make_app(tmp_path)
    owner_headers = {"Authorization": "Bearer owner-tok"}
    remote_owner_headers = {"Authorization": "Bearer remote-owner-tok"}
    guest_headers = {"Authorization": "Bearer guest-tok"}

    async with TestClient(TestServer(app)) as client:
        assert (await client.get("/v1/plugins/catalog")).status == 401
        assert (await client.get("/v1/plugins/catalog", headers=guest_headers)).status == 403
        assert (await client.get("/v1/plugins/catalog", headers=remote_owner_headers)).status == 200
        assert (await client.post("/v1/plugins/install", headers=remote_owner_headers, json={"plugin_id": "context-annotator"})).status == 403

        resp = await client.get("/v1/plugins/catalog", headers=owner_headers)
        assert resp.status == 200
        body = await resp.json()
        assert body["ok"] is True
        ids = [item["id"] for item in body["catalog"]]
        assert "audit-logger" in ids and "context-annotator" in ids

        filtered = await client.get("/v1/plugins/catalog?category=observability&q=audit", headers=owner_headers)
        assert filtered.status == 200
        fbody = await filtered.json()
        assert [item["id"] for item in fbody["catalog"]] == ["audit-logger"]

        inst = await client.post("/v1/plugins/install", headers=owner_headers, json={"plugin_id": "context-annotator"})
        assert inst.status == 201
        ibody = await inst.json()
        assert ibody["plugin"]["id"] == "context-annotator"
        assert ibody["plugin"]["installed"] is True
        assert ibody["plugin"]["enabled"] is False
        assert ibody["plugin"]["loaded"] is False
        assert (tmp_path / "plugins" / "context-annotator" / "plugin.json").is_file()

        dup = await client.post("/v1/plugins/install", headers=owner_headers, json={"plugin_id": "context-annotator"})
        assert dup.status == 409

        en = await client.put("/v1/plugins/context-annotator", headers=owner_headers, json={"enabled": True})
        assert en.status == 200
        ebody = await en.json()
        assert ebody["plugin"]["enabled"] is True
        assert ebody["plugin"]["loaded"] is True
        assert ebody["plugin"]["healthy"] is True
        assert "on_message" in ebody["plugin"]["hooks"]

        upd = await client.put(
            "/v1/plugins/context-annotator/settings",
            headers=owner_headers,
            json={"values": {"tag": "ops", "attach_timestamp": False}},
        )
        assert upd.status == 200
        ubody = await upd.json()
        assert ubody["plugin"]["config"] == {"tag": "ops", "attach_timestamp": False}

        hook = await client.post(
            "/v1/plugins/hooks/on_message/test",
            headers=owner_headers,
            json={"payload": {"text": "hello world"}},
        )
        assert hook.status == 200
        hbody = await hook.json()
        assert hbody["invoked"] == 1
        assert hbody["results"][0]["plugin_id"] == "context-annotator"
        assert hbody["results"][0]["ok"] is True
        assert hbody["results"][0]["output"] == {"tag": "ops", "preview": "[ops] hello world"}

        sread = await client.post("/v1/settings/read", headers=owner_headers, json={"tab": "plugins"})
        assert sread.status == 200
        sr = (await sread.json())["result"]
        assert sr["profile"] == "default"
        assert sr["profiles"] == ["default"]
        assert [p["key"] for p in sr["plugins"]] == ["context-annotator"]
        assert sr["plugins"][0]["settings_schema"][0]["value"] == "ops"

        sact = await client.post(
            "/v1/settings/action",
            headers=owner_headers,
            json={"tab": "plugins", "action": "settings", "input": {"key": "context-annotator", "values": {"tag": "nexus"}}},
        )
        assert sact.status == 200
        assert (await sact.json())["result"]["plugin"]["config"]["tag"] == "nexus"

        bad_type = await client.put(
            "/v1/plugins/context-annotator/settings",
            headers=owner_headers,
            json={"values": {"attach_timestamp": "yes"}},
        )
        assert bad_type.status == 400
        bad_secret = await client.put(
            "/v1/plugins/context-annotator/settings",
            headers=owner_headers,
            json={"values": {"api_key": "nope"}},
        )
        assert bad_secret.status == 400

        rel = await client.post("/v1/plugins/context-annotator/reload", headers=owner_headers)
        assert rel.status == 200
        assert (await rel.json())["plugin"]["loaded"] is True

        dis = await client.put("/v1/plugins/context-annotator", headers=owner_headers, json={"enabled": False})
        assert dis.status == 200
        assert (await dis.json())["plugin"]["loaded"] is False
        assert (await client.post("/v1/plugins/context-annotator/reload", headers=owner_headers)).status == 409

        un = await client.delete("/v1/plugins/context-annotator", headers=owner_headers)
        assert un.status == 200
        assert not (tmp_path / "plugins" / "context-annotator").exists()
        assert runtime.list_installed() == []


def test_plugin_fault_isolation_and_path_guards(tmp_path: Path):
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    plugins_dir = tmp_path / "plugins"
    plugins_dir.mkdir()

    broken = plugins_dir / "broken-plug"
    broken.mkdir()
    (broken / "plugin.json").write_text(
        json.dumps({"id": "broken-plug", "name": "Broken", "entry": "plugin.py", "hooks": ["on_message"]}),
        encoding="utf-8",
    )
    (broken / "plugin.py").write_text("def register(ctx):\n    raise RuntimeError('boom')\n", encoding="utf-8")

    escape = plugins_dir / "escape-plug"
    escape.mkdir()
    (escape / "plugin.json").write_text(
        json.dumps({"id": "escape-plug", "name": "Escape", "entry": "../outside.py"}),
        encoding="utf-8",
    )

    rt = PluginRuntime(store, plugins_dir=plugins_dir)
    installed = {p["id"]: p for p in rt.list_installed()}
    assert installed["escape-plug"]["healthy"] is False
    assert "escapes" in installed["escape-plug"]["error"]

    state = rt.set_enabled("broken-plug", True)
    assert state["enabled"] is True
    assert state["loaded"] is False
    assert state["healthy"] is False
    assert "boom" in state["error"]

    rt.install("session-metrics")
    good = rt.set_enabled("session-metrics", True)
    assert good["loaded"] is True and good["healthy"] is True
    res = rt.dispatch_hook("on_message", {"text": "hi"})
    assert res["invoked"] == 1
    assert res["results"][0] == {"plugin_id": "session-metrics", "ok": True, "output": {"hook": "on_message", "count": 1}}


def test_read_market_includes_catalog_plugins(tmp_path: Path):
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    reg = ExtensionRegistry(store, probes={"kanban": lambda: True})
    rt = PluginRuntime(store, plugins_dir=tmp_path / "plugins")
    result = read_market(store, {"kind": "plugins"}, extensions=reg, plugin_runtime=rt)
    assert result["catalog_available"] is True
    by_id = {item["id"]: item for item in result["items"]}
    assert by_id["kanban"]["installed"] is True
    assert by_id["kanban"]["installable"] is False
    assert by_id["audit-logger"]["installed"] is False
    assert by_id["audit-logger"]["installable"] is True
