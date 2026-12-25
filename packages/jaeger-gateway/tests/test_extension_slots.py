"""Tests for typed swappable extension slots (ExtensionSlotRegistry + PluginRuntime + HTTP routes)."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from unittest.mock import Mock

from aiohttp.test_utils import TestClient, TestServer
import pytest

from jaeger_gateway import GatewayAuthPolicy, GatewayStore, create_gateway_app
from jaeger_gateway.extension_slots import ExtensionSlotRegistry, SLOT_TYPES, SlotRegistration
from jaeger_gateway.plugin_runtime import PluginRuntime
from jaeger_gateway.routes_extension_slots import SLOT_REGISTRY_KEY
from jaeger_gateway.workspace_extensions import scaffold_extension, test_extension as run_extension_test


class _CoreGuardrail:
    def check(self, text: str) -> dict[str, object]:
        return {"provider": "core", "allowed": True, "text": text}


class _StrictGuardrail:
    def check(self, text: str) -> dict[str, object]:
        return {"provider": "strict", "allowed": "bad" not in text, "text": text}


class _BrokenGuardrail:
    def check(self, text: str) -> dict[str, object]:
        raise RuntimeError(f"guardrail exploded on {text!r}")


def test_slot_types_and_invalid_slot_rejection(tmp_path: Path):
    expected = {
        "guardrail",
        "router",
        "orchestrator",
        "engine",
        "sandbox",
        "connector",
        "channel",
        "skill_importer",
        "optimizer",
        "browser_grounding",
        "speech",
        "native_accel",
    }
    assert SLOT_TYPES == frozenset(expected)

    reg = ExtensionSlotRegistry(state_dir=tmp_path)
    with pytest.raises(ValueError, match="Unsupported slot_type"):
        reg.register_default("not_a_slot", "core", _CoreGuardrail())
    with pytest.raises(ValueError, match="Unsupported slot_type"):
        reg.register_slot("not_a_slot", "addon", _StrictGuardrail(), plugin_id="p1")
    with pytest.raises(ValueError, match="Unsupported slot_type"):
        reg.select_active("not_a_slot", "addon")
    with pytest.raises(ValueError, match="Unsupported slot_type"):
        reg.resolve("not_a_slot")
    with pytest.raises(ValueError, match="Unsupported slot_type"):
        reg.invoke_safe("not_a_slot", "check", "hi")
    with pytest.raises(ValueError, match="Unsupported slot_type"):
        reg.list_slots("not_a_slot")
    with pytest.raises(ValueError, match="reserved"):
        reg.register_slot("guardrail", "default", _StrictGuardrail(), plugin_id="p1")


def test_slot_registration_hotswap_and_persistence_across_reload(tmp_path: Path):
    reg = ExtensionSlotRegistry(state_dir=tmp_path)
    default_entry = reg.register_default(
        "guardrail",
        "core-guardrail",
        _CoreGuardrail(),
        description="Built-in guardrail",
        capabilities=("baseline",),
    )
    assert isinstance(default_entry, SlotRegistration)
    assert default_entry.is_default is True

    addon_entry = reg.register_slot(
        "guardrail",
        "strict-guardrail",
        _StrictGuardrail(),
        plugin_id="strict-plugin",
        priority=200,
        description="Strict keyword filter",
        capabilities=("keyword_block",),
    )
    assert addon_entry.is_default is False
    assert reg.resolve("guardrail") is default_entry

    # Hot-swap to addon
    active = reg.select_active("guardrail", "strict-guardrail")
    assert active is addon_entry
    assert reg.invoke_safe("guardrail", "check", "bad input") == {
        "provider": "strict",
        "allowed": False,
        "text": "bad input",
    }

    # Verify persistence file
    state_path = tmp_path / "extension_slots.json"
    assert state_path.is_file()
    persisted = json.loads(state_path.read_text(encoding="utf-8"))
    assert persisted == {"active_slots": {"guardrail": "strict-guardrail"}}

    # Reload a fresh registry from the same state_dir
    reloaded = ExtensionSlotRegistry(state_dir=tmp_path)
    reloaded_default = reloaded.register_default("guardrail", "core-guardrail", _CoreGuardrail())
    # Before addon registers, resolve safely falls back to core default
    assert reloaded.resolve("guardrail") is reloaded_default
    # Once addon registers again, persisted selection takes effect immediately
    reloaded_addon = reloaded.register_slot(
        "guardrail",
        "strict-guardrail",
        _StrictGuardrail(),
        plugin_id="strict-plugin",
    )
    assert reloaded.resolve("guardrail") is reloaded_addon

    # Clearing via "" or "default" reverts to built-in default and updates persistence
    assert reloaded.select_active("guardrail", "default") is reloaded_default
    assert reloaded.resolve("guardrail") is reloaded_default
    assert json.loads(state_path.read_text(encoding="utf-8")) == {"active_slots": {}}

    reloaded.select_active("guardrail", "strict-guardrail")
    assert reloaded.select_active("guardrail", "") is reloaded_default


def test_invoke_safe_fault_isolation_and_automatic_fallback(tmp_path: Path, caplog):
    reg = ExtensionSlotRegistry(state_dir=tmp_path)
    reg.register_default("guardrail", "core-guard", _CoreGuardrail())
    broken = reg.register_slot("guardrail", "broken-guard", _BrokenGuardrail(), plugin_id="broken-plugin")
    reg.select_active("guardrail", "broken-guard")

    with caplog.at_level(logging.WARNING):
        res = reg.invoke_safe("guardrail", "check", "hello")

    assert res == {"provider": "core", "allowed": True, "text": "hello"}
    assert broken.healthy is False
    assert broken.fault_count == 1
    assert "guardrail exploded" in broken.last_error
    assert any("falling back to core default" in rec.message for rec in caplog.records)

    # Subsequent resolve skips the unhealthy addon and directly returns the core default
    resolved = reg.resolve("guardrail")
    assert resolved is not None
    assert resolved.is_default is True
    assert resolved.name == "core-guard"

    # Also verify __call__ dispatch with fallback
    reg.register_default("router", "core-router", lambda prompt: f"core:{prompt}")
    bad_router = reg.register_slot(
        "router",
        "bad-router",
        lambda _prompt: (_ for _ in ()).throw(ValueError("router crash")),
        plugin_id="bad-router-plugin",
    )
    reg.select_active("router", "bad-router")
    assert reg.invoke_safe("router", "__call__", "ping") == "core:ping"
    assert bad_router.healthy is False
    assert bad_router.fault_count == 1


def test_plugin_runtime_register_slot_and_auto_revert_on_disable_and_uninstall(tmp_path: Path):
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    rt = PluginRuntime(store, plugins_dir=tmp_path / "plugins")
    rt.slot_registry.register_default("guardrail", "core-guard", _CoreGuardrail())

    entry_source = '''
class _PluginGuardrail:
    def check(self, text):
        return {"provider": "plugin-guard", "allowed": "nope" not in text, "text": text}

def register(ctx):
    ctx.register_slot(
        "guardrail",
        "plugin-guard",
        _PluginGuardrail(),
        priority=150,
        description="Plugin guardrail",
        capabilities=("keyword_check",),
    )

def teardown():
    pass
'''
    test_source = '''
import importlib.util
from pathlib import Path

class _Ctx:
    def __init__(self):
        self.config = {}
        self.slots = []
    def register_slot(self, slot_type, name, impl, **_kw):
        self.slots.append((slot_type, name, impl))

def test_slot_registration():
    ep = Path(__file__).parent / "extension.py"
    spec = importlib.util.spec_from_file_location("slot_ext", str(ep))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    ctx = _Ctx()
    mod.register(ctx)
    assert len(ctx.slots) == 1
'''

    scaffold_extension(
        rt,
        plugin_id="guard-ext",
        name="Guard Extension",
        entry_source=entry_source,
        test_source=test_source,
    )
    validation = run_extension_test(rt, "guard-ext")
    assert validation["ok"] is True

    # Enable plugin -> slot becomes available
    enabled = rt.set_enabled("guard-ext", True)
    assert enabled["loaded"] is True
    assert enabled["slots"] == [{"slot_type": "guardrail", "name": "plugin-guard"}]

    rt.slot_registry.select_active("guardrail", "plugin-guard")
    assert rt.slot_registry.invoke_safe("guardrail", "check", "nope")["allowed"] is False

    # Disable plugin -> slot unregistered & active_slots automatically reverted to core default
    rt.set_enabled("guard-ext", False)
    resolved = rt.slot_registry.resolve("guardrail")
    assert resolved is not None and resolved.is_default is True
    assert rt.slot_registry.invoke_safe("guardrail", "check", "nope")["provider"] == "core"
    summary = rt.slot_registry.list_slots("guardrail")["slots"]["guardrail"]
    assert summary["configured"] == "default"
    assert [p["name"] for p in summary["providers"]] == ["core-guard"]

    # Re-enable, select, then uninstall -> also reverts cleanly to core default
    rt.set_enabled("guard-ext", True)
    rt.slot_registry.select_active("guardrail", "plugin-guard")
    assert rt.slot_registry.resolve("guardrail").name == "plugin-guard"
    rt.uninstall("guard-ext")
    assert rt.slot_registry.resolve("guardrail").is_default is True


def test_partial_register_failure_cleans_up_slots(tmp_path: Path):
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    rt = PluginRuntime(store, plugins_dir=tmp_path / "plugins")
    rt.slot_registry.register_default("guardrail", "core-guard", _CoreGuardrail())

    entry_source = '''
def register(ctx):
    ctx.register_slot("guardrail", "half-baked", object())
    raise RuntimeError("boom after register_slot")
'''
    scaffold_extension(rt, plugin_id="half-ext", name="Half", entry_source=entry_source)
    state = rt.set_enabled("half-ext", True)
    assert state["loaded"] is False
    assert state["healthy"] is False
    providers = rt.slot_registry.list_slots("guardrail")["slots"]["guardrail"]["providers"]
    assert [p["name"] for p in providers] == ["core-guard"]


@pytest.mark.asyncio
async def test_extension_slots_http_routes_auth_and_hotswap(tmp_path: Path):
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    runtime = PluginRuntime(store, plugins_dir=tmp_path / "plugins")
    runtime.slot_registry.register_default("guardrail", "core-guard", _CoreGuardrail())
    runtime.slot_registry.register_slot(
        "guardrail",
        "strict-guard",
        _StrictGuardrail(),
        plugin_id="strict-ext",
        priority=200,
    )

    app = create_gateway_app(
        store=store,
        coordinator=Mock(),
        hub=Mock(),
        auth=GatewayAuthPolicy(
            tokens={
                "owner-tok": "owner:loopback",
                "remote-owner-tok": "owner:remote",
                "guest-tok": "guest:test",
            }
        ),
        plugin_runtime=runtime,
    )
    assert app[SLOT_REGISTRY_KEY] is runtime.slot_registry

    owner_headers = {"Authorization": "Bearer owner-tok"}
    remote_headers = {"Authorization": "Bearer remote-owner-tok"}
    guest_headers = {"Authorization": "Bearer guest-tok"}

    async with TestClient(TestServer(app)) as client:
        # Auth checks
        assert (await client.get("/v1/plugins/slots")).status == 401
        assert (await client.get("/v1/plugins/slots", headers=guest_headers)).status == 403
        assert (await client.get("/v1/plugins/slots", headers=remote_headers)).status == 200
        assert (
            await client.put("/v1/plugins/slots/guardrail", headers=remote_headers, json={"name": "strict-guard"})
        ).status == 403
        assert (await client.delete("/v1/plugins/slots/guardrail", headers=remote_headers)).status == 403

        # List all slots
        resp = await client.get("/v1/plugins/slots", headers=owner_headers)
        assert resp.status == 200
        data = await resp.json()
        assert data["ok"] is True
        assert set(data["slot_types"]) == SLOT_TYPES
        assert data["slots"]["guardrail"]["active"] == "core-guard"
        assert data["slots"]["guardrail"]["active_is_default"] is True

        # Filtered list + invalid slot_type
        filtered = await client.get("/v1/plugins/slots?slot_type=guardrail", headers=owner_headers)
        assert filtered.status == 200
        fdata = await filtered.json()
        assert fdata["slot_types"] == ["guardrail"]
        assert (await client.get("/v1/plugins/slots?slot_type=bogus", headers=owner_headers)).status == 400

        # Hot-swap via PUT
        swap = await client.put(
            "/v1/plugins/slots/guardrail",
            headers=owner_headers,
            json={"name": "strict-guard"},
        )
        assert swap.status == 200
        sdata = await swap.json()
        assert sdata["ok"] is True
        assert sdata["slot"]["active"] == "strict-guard"
        assert sdata["slot"]["active_is_default"] is False

        # Error cases on PUT
        assert (
            await client.put("/v1/plugins/slots/guardrail", headers=owner_headers, json={"name": "missing"})
        ).status == 404
        assert (
            await client.put("/v1/plugins/slots/bogus", headers=owner_headers, json={"name": "strict-guard"})
        ).status == 400
        assert (
            await client.put("/v1/plugins/slots/guardrail", headers=owner_headers, json={"name": 123})
        ).status == 400
        assert (
            await client.put("/v1/plugins/slots/guardrail", headers=owner_headers, data="plain")
        ).status == 415

        # Revert to core default via DELETE
        reset = await client.delete("/v1/plugins/slots/guardrail", headers=owner_headers)
        assert reset.status == 200
        rdata = await reset.json()
        assert rdata["ok"] is True
        assert rdata["slot"]["active"] == "core-guard"
        assert rdata["slot"]["active_is_default"] is True
        assert (await client.delete("/v1/plugins/slots/bogus", headers=owner_headers)).status == 400
