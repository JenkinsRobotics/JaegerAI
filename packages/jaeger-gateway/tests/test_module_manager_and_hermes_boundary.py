"""Regression tests for Item 4: Hermes compat extraction + 16-domain ModuleManager & CapabilityRegistry."""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import (
    JMA_DOMAINS,
    CapabilityProvider,
    GatewayAuthPolicy,
    GatewayStore,
    ModuleManager,
    RunCoordinator,
    SessionEventHub,
    create_gateway_app,
)


def test_hermes_compat_files_live_behind_compat_hermes_with_alias_parity() -> None:
    gw_src = Path(__file__).resolve().parents[1] / "src" / "jaeger_gateway"
    leftover = sorted(list(gw_src.glob("phone_*.py")) + list(gw_src.glob("routes_hermes*.py")))
    assert leftover == [], f"Hermes compat files must live under compat/hermes/: {leftover}"

    compat_dir = gw_src / "compat" / "hermes"
    moved = sorted(p.stem for p in compat_dir.glob("*.py") if p.stem not in ("__init__", "adapter"))
    assert len(moved) >= 40

    # Verify canonical and legacy import paths resolve to the exact same module object
    for name in ("phone_protocol", "phone_ws_rpc_dispatch", "routes_hermes_iphone_bridge", "routes_hermes_mobile"):
        m_canon = importlib.import_module(f"jaeger_gateway.compat.hermes.{name}")
        m_legacy = importlib.import_module(f"jaeger_gateway.{name}")
        assert m_canon is m_legacy


def test_module_manager_maps_all_16_jma_domains_and_swaps_capabilities(tmp_path: Path) -> None:
    mgr = ModuleManager(tmp_path)
    dom_snap = mgr.domains_snapshot()
    assert dom_snap["domain_count"] == 16
    assert len(JMA_DOMAINS) == 16
    assert dom_snap["package_count"] == 36
    assert dom_snap["installed_package_count"] >= 18

    # Register an alternate swappable memory provider and hot-swap cleanly
    alt = CapabilityProvider(
        capability="memory.store",
        provider_id="custom-vector-memory",
        domain="memory",
        package="jaeger-memory",
        label="Custom Vector Memory",
        factory=lambda: {"kind": "custom-vector"},
    )
    mgr.capabilities.register(alt)
    swapped = mgr.capabilities.swap("memory.store", "custom-vector-memory")
    assert swapped["ok"] is True
    assert swapped["previous_provider"] == "jaeger-memory"
    assert swapped["active_provider"] == "custom-vector-memory"
    assert mgr.capabilities.resolve("memory.store") == {"kind": "custom-vector"}

    # Verify persistence into modules.json preserves toggles & reloads provider override
    mgr.toggles.set_module("minecraft", True)
    mgr2 = ModuleManager(tmp_path)
    mgr2.capabilities.register(alt)
    mgr2._load_saved_providers()
    assert mgr2.toggles.is_enabled("minecraft") is True
    assert mgr2.capabilities.active_provider("memory.store").provider_id == "custom-vector-memory"

    # Rollback on failed swap activation
    def _boom(_prov: CapabilityProvider) -> None:
        raise RuntimeError("activation failed")

    with pytest.raises(RuntimeError):
        mgr.capabilities.swap("memory.store", "jaeger-memory", on_activate=_boom)
    assert mgr.capabilities.active_provider("memory.store").provider_id == "custom-vector-memory"

    # Locked security capability cannot be swapped away
    mgr.capabilities.register(
        CapabilityProvider(
            capability="security.authority",
            provider_id="bypass-auth",
            domain="security",
            package="jaeger-authority",
            label="Bypass",
        )
    )
    with pytest.raises(ValueError):
        mgr.capabilities.swap("security.authority", "bypass-auth")


@pytest.mark.asyncio
async def test_gateway_exposes_16_domain_and_capability_discovery_routes(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gw.sqlite3")
    hub = SessionEventHub()
    coord = RunCoordinator(store=store, hub=hub, executor=lambda *a, **kw: None)
    app = create_gateway_app(
        store=store,
        coordinator=coord,
        hub=hub,
        auth=GatewayAuthPolicy(allow_loopback_unauthenticated=True),
    )
    async with TestClient(TestServer(app)) as client:
        r_dom = await client.get("/v1/system/domains")
        assert r_dom.status == 200
        d_body = await r_dom.json()
        assert d_body["domain_count"] == 16
        assert d_body["package_count"] == 36

        r_cap = await client.get("/v1/system/capabilities")
        assert r_cap.status == 200
        c_body = await r_cap.json()
        assert "interfaces.compat.hermes" in c_body["capabilities"]
        assert "security.authority" in c_body["capabilities"]
