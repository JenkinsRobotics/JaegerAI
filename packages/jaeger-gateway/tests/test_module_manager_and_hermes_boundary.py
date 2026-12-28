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
    assert dom_snap["package_count"] == 40
    assert dom_snap["installed_package_count"] >= 18
    all_domain_packages = {pkg["name"] for dom in dom_snap["domains"] for pkg in dom["packages"]}
    for expected_pkg in ("jaeger-finance", "jaeger-shopping", "jaeger-travel", "jaeger-status"):
        assert expected_pkg in all_domain_packages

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
        assert d_body["package_count"] == 40

        r_cap = await client.get("/v1/system/capabilities")
        assert r_cap.status == 200
        c_body = await r_cap.json()
        assert "interfaces.compat.hermes" in c_body["capabilities"]
        assert "security.authority" in c_body["capabilities"]


def test_capability_registry_never_treats_installed_as_healthy_without_evidence(tmp_path: Path) -> None:
    from jaeger_contracts.status import HealthState, MaturityLevel, ModuleStatus
    from jaeger_gateway import CapabilityRegistry

    # Without health_check or status_port, an installed package MUST report unknown/False.
    reg_plain = CapabilityRegistry()
    reg_plain.register(
        CapabilityProvider(
            capability="observability.status",
            provider_id="jaeger-status",
            domain="observability",
            package="jaeger-status",
            label="Module Status",
            default_active=True,
        )
    )
    reg_plain.register(
        CapabilityProvider(
            capability="automation.missing",
            provider_id="jaeger-nonexistent-pkg",
            domain="automation",
            package="jaeger-nonexistent-pkg",
            label="Missing Pkg",
            default_active=True,
        )
    )
    reg_plain.register(
        CapabilityProvider(
            capability="automation.checked_ok",
            provider_id="checked-ok",
            domain="automation",
            package="jaeger-status",
            label="Checked OK",
            health_check=lambda: True,
            default_active=True,
        )
    )
    reg_plain.register(
        CapabilityProvider(
            capability="automation.checked_fail",
            provider_id="checked-fail",
            domain="automation",
            package="jaeger-status",
            label="Checked Fail",
            health_check=lambda: False,
            default_active=True,
        )
    )
    snap = reg_plain.snapshot()["capabilities"]

    p_unknown = snap["observability.status"]["providers"][0]
    assert p_unknown["installed"] is True
    assert p_unknown["healthy"] is False
    assert p_unknown["health_state"] == "unknown"

    p_missing = snap["automation.missing"]["providers"][0]
    assert p_missing["installed"] is False
    assert p_missing["healthy"] is False
    assert p_missing["health_state"] == "not_installed"

    p_ok = snap["automation.checked_ok"]["providers"][0]
    assert p_ok["installed"] is True
    assert p_ok["healthy"] is True
    assert p_ok["health_state"] == "healthy"

    p_fail = snap["automation.checked_fail"]["providers"][0]
    assert p_fail["installed"] is True
    assert p_fail["healthy"] is False
    assert p_fail["health_state"] == "failing"

    # With status_port evidence, CapabilityRegistry and ModuleManager report evidence-backed health.
    class _StubStatusPort:
        def __init__(self, states: dict[str, HealthState]) -> None:
            self._states = states

        def status_answer(self, module: str | None = None) -> tuple[ModuleStatus, ...]:
            state = self._states.get(module or "", HealthState.UNKNOWN)
            return (
                ModuleStatus(
                    module=module or "unknown",
                    maturity=MaturityLevel.UNIT_TESTED,
                    health=state,
                ),
            )

    port = _StubStatusPort(
        {
            "jaeger-status": HealthState.HEALTHY,
            "jaeger-events": HealthState.DEGRADED,
        }
    )
    mgr = ModuleManager(tmp_path, status_port=port)  # type: ignore[arg-type]
    mgr_snap = mgr.capabilities.snapshot()["capabilities"]

    st_prov = mgr_snap["observability.status"]["providers"][0]
    assert st_prov["installed"] is True
    assert st_prov["healthy"] is True
    assert st_prov["health_state"] == "healthy"

    ev_prov = mgr_snap["observability.events"]["providers"][0]
    assert ev_prov["installed"] is True
    assert ev_prov["healthy"] is False
    assert ev_prov["health_state"] == "degraded"


def test_register_system_admin_routes_wires_status_port_behind_feature_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """routes_system_admin passes status_port to ModuleManager only when JAEGER_MODULE_STATUS_ENABLED is ON."""
    from aiohttp import web
    from jaeger_contracts import HealthState, MaturityLevel, ModuleStatus
    from jaeger_gateway.routes_system_admin import (
        MODULE_MANAGER_KEY,
        register_system_admin_routes,
    )

    class _DummyStore:
        def __init__(self, db_path: Path) -> None:
            self.db_path = db_path

    class _StubStatusPort:
        def status_answer(self, module: str | None = None) -> tuple[ModuleStatus, ...]:
            state = HealthState.HEALTHY if module == "jaeger-status" else HealthState.UNKNOWN
            return (
                ModuleStatus(
                    module=module or "unknown",
                    maturity=MaturityLevel.UNIT_TESTED,
                    health=state,
                ),
            )

    store = _DummyStore(tmp_path / "gateway.sqlite3")
    port = _StubStatusPort()

    # Flag OFF: behavior unchanged (status_port ignored -> health_state remains "unknown")
    monkeypatch.delenv("JAEGER_MODULE_STATUS_ENABLED", raising=False)
    app_off = web.Application()
    register_system_admin_routes(app_off, store=store, started_at=0.0, status_port=port)
    snap_off = app_off[MODULE_MANAGER_KEY].capabilities.snapshot()["capabilities"]
    prov_off = snap_off["observability.status"]["providers"][0]
    assert prov_off["installed"] is True
    assert prov_off["healthy"] is False
    assert prov_off["health_state"] == "unknown"

    # Flag ON: status_port is wired into ModuleManager -> evidence-backed health state returned
    monkeypatch.setenv("JAEGER_MODULE_STATUS_ENABLED", "1")
    app_on = web.Application()
    register_system_admin_routes(app_on, store=store, started_at=0.0, status_port=port)
    snap_on = app_on[MODULE_MANAGER_KEY].capabilities.snapshot()["capabilities"]
    prov_on = snap_on["observability.status"]["providers"][0]
    assert prov_on["installed"] is True
    assert prov_on["healthy"] is True
    assert prov_on["health_state"] == "healthy"
