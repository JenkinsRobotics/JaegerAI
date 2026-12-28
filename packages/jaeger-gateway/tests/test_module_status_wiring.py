"""Unit and integration tests for Gateway module_status adapter and read-only agent tool."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from jaeger_events import EventBus
from jaeger_gateway.global_events import GlobalEventBus
from jaeger_gateway.modules import ModuleToggleRegistry
from jaeger_gateway.runtime_modules.module_status_adapter import (
    MODULE_STATUS_FLAG,
    GatewayModuleStatusAdapter,
    init_module_status_adapter,
    is_module_status_enabled,
)
from jaeger_gateway.tools import make_tool_registrar
from jaeger_gateway.tools.tools_module_status import register_module_status_tools
from jaeger_loop.toolsets import get_default_status_filter, set_default_status_filter
from jaeger_tools import ToolRegistry

REPO_ROOT = Path(__file__).resolve().parents[3]


def _make_stub_runtime(tmp_path: Path) -> Any:
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    workspace = tmp_path / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    rt = SimpleNamespace(
        state_dir=state_dir,
        workspace=workspace,
        portable_core=False,
        _runtime_source_root=REPO_ROOT,
        _boot_git_commit="test-commit-sha",
        events=EventBus(),
        global_bus=GlobalEventBus(),
        modules=ModuleToggleRegistry(state_dir),
        tools=ToolRegistry(workspace=workspace),
        module_status=None,
    )
    return rt


def _invoke_tool(rt: Any, name: str, args: dict[str, Any]) -> dict[str, Any]:
    spec = rt.tools.get_spec(name)
    assert spec is not None, f"Tool {name!r} was not registered"
    res = spec.handler(args)
    assert res.ok, f"Tool {name!r} failed: {res.error}"
    return json.loads(res.output)


def test_is_module_status_enabled_flag_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(MODULE_STATUS_FLAG, raising=False)
    assert is_module_status_enabled() is False

    for falsy in ("", "0", "false", "FALSE", "no", "off", "random"):
        monkeypatch.setenv(MODULE_STATUS_FLAG, falsy)
        assert is_module_status_enabled() is False

    for truthy in ("1", "true", "TRUE", "yes", "Yes", " on "):
        monkeypatch.setenv(MODULE_STATUS_FLAG, truthy)
        assert is_module_status_enabled() is True


def test_flag_off_is_complete_noop(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(MODULE_STATUS_FLAG, raising=False)
    set_default_status_filter(None)
    rt = _make_stub_runtime(tmp_path)

    adapter = init_module_status_adapter(rt)
    assert adapter is None
    assert rt.module_status is None
    assert get_default_status_filter() is None
    assert not (rt.state_dir / "module_status.sqlite3").exists()

    reg = make_tool_registrar(rt)
    register_module_status_tools(rt, reg)
    assert rt.tools.get_spec("module_status") is None


def test_flag_on_wiring_ingestion_tools_and_proposals(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(MODULE_STATUS_FLAG, "1")
    rt = _make_stub_runtime(tmp_path)

    adapter = init_module_status_adapter(rt)
    assert isinstance(adapter, GatewayModuleStatusAdapter)
    assert rt.module_status is adapter
    assert get_default_status_filter() is adapter.service
    assert (rt.state_dir / "module_status.sqlite3").is_file()

    try:
        # D2: startup ingests committed on-disk readiness receipts automatically.
        initial_contracts_count = len(adapter.ledger.list_for_module("jaeger-contracts"))
        assert adapter.ledger.count() >= 1

        # 1. EventBus ingestion: unverified claim without receipt is ignored.
        rt.events.publish(
            "package.test_result",
            {
                "module": "jaeger-contracts",
                "outcome": "pass",
                # Intentionally missing receipt_ref / command / counts.
            },
            session_id="default",
        )
        assert len(adapter.ledger.list_for_module("jaeger-contracts")) == initial_contracts_count

        # 2. EventBus ingestion: verified receipt event creates evidence and updates health.
        rt.events.publish(
            "package.test_result",
            {
                "module": "jaeger-contracts",
                "command": "pytest packages/jaeger-contracts",
                "passed": 12,
                "failed": 0,
                "exit_code": 0,
                "receipt_ref": "receipt-contracts-001",
            },
            session_id="default",
        )
        contracts_ev = adapter.ledger.list_for_module("jaeger-contracts")
        assert len(contracts_ev) == initial_contracts_count + 1
        assert contracts_ev[0].receipt_ref == "receipt-contracts-001"

        # 3. GlobalEventBus ingestion: verified failing receipt event creates failing evidence.
        initial_status_count = len(adapter.ledger.list_for_module("jaeger-status"))
        rt.global_bus.publish(
            "package.test_result",
            {
                "module": "jaeger-status",
                "command": "pytest packages/jaeger-status",
                "passed": 10,
                "failed": 2,
                "exit_code": 1,
                "receipt_ref": "receipt-status-fail-001",
            },
        )
        status_ev = adapter.ledger.list_for_module("jaeger-status")
        assert len(status_ev) == initial_status_count + 1
        assert status_ev[0].outcome.value == "fail"

        # 4. Register read-only module_status tool and verify ToolSpec metadata.
        reg = make_tool_registrar(rt)
        register_module_status_tools(rt, reg)
        spec = rt.tools.get_spec("module_status")
        assert spec is not None
        assert spec.read_only is True
        assert spec.tier == "read_only"
        assert spec.source == "jaeger-status"

        # 5. mode="all": returns all 40 packages with evidence_ids field present.
        all_resp = _invoke_tool(rt, "module_status", {"mode": "all"})
        assert all_resp["ok"] is True
        assert all_resp["mode"] == "all"
        assert all_resp["total_modules"] == 40
        assert len(all_resp["modules"]) == 40
        for entry in all_resp["modules"]:
            assert "evidence_ids" in entry
            assert isinstance(entry["evidence_ids"], list)

        # 6. mode="module": returns updated status with evidence_ids for jaeger-contracts.
        mod_resp = _invoke_tool(rt, "module_status", {"mode": "module", "module": "jaeger-contracts"})
        assert mod_resp["ok"] is True
        assert mod_resp["mode"] == "module"
        mod_data = mod_resp["module"]
        assert mod_data["module"] == "jaeger-contracts"
        assert mod_data["health"] == "healthy"
        assert contracts_ev[0].evidence_id in mod_data["evidence_ids"]

        # 7. mode="impact": returns affected modules, transitive dependents, and owner approval for jaeger-loop.
        impact_resp = _invoke_tool(
            rt,
            "module_status",
            {"mode": "impact", "paths": ["packages/jaeger-loop/src/jaeger_loop/loop.py"]},
        )
        assert impact_resp["ok"] is True
        assert impact_resp["mode"] == "impact"
        impact = impact_resp["impact"]
        assert "jaeger-loop" in impact["affected_modules"]
        assert "jaeger-gateway" in impact["transitive_dependents"]
        assert impact["requires_owner_approval"] is True
        assert any("jaeger-loop" in r for r in impact["approval_reasons"])

        # 8. mode="priorities": returns advisory repair priorities with evidence_ids.
        prio_resp = _invoke_tool(rt, "module_status", {"mode": "priorities"})
        assert prio_resp["ok"] is True
        assert prio_resp["mode"] == "priorities"
        assert prio_resp["advisory_only"] is True
        priorities = prio_resp["priorities"]
        assert len(priorities) >= 1
        status_prio = next((p for p in priorities if p["module"] == "jaeger-status"), None)
        assert status_prio is not None
        assert status_prio["health"] == "failing"
        assert status_ev[0].evidence_id in status_prio["evidence_ids"]
        assert adapter.repair_recommendations() == priorities

        # 9. Validation errors for missing module / invalid mode.
        missing_mod = _invoke_tool(rt, "module_status", {"mode": "module"})
        assert missing_mod["ok"] is False
        bad_mode = _invoke_tool(rt, "module_status", {"mode": "set_status"})
        assert bad_mode["ok"] is False

        # 10. learning_gap_proposals(): returns proposal-only CapabilityProposals.
        proposals = adapter.learning_gap_proposals()
        assert len(proposals) >= 1
        for proposal in proposals:
            artifact = proposal.get("suggested_artifact") or {}
            assert artifact.get("proposal_only") is True
            assert artifact.get("requires_owner_approval") is True
            assert artifact.get("source") == "jaeger-status"
    finally:
        adapter.close()
    assert get_default_status_filter() is None


def test_disabled_modules_provider_respects_toggle_registry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(MODULE_STATUS_FLAG, "true")
    rt = _make_stub_runtime(tmp_path)
    rt.modules.set_module("worldview", False)
    rt.modules.set_module("finance_life", False)

    adapter = init_module_status_adapter(rt)
    assert adapter is not None
    try:
        disabled = adapter._disabled_modules()
        assert "jaeger-worldview" in disabled
        assert {"jaeger-finance", "jaeger-shopping", "jaeger-travel"}.issubset(disabled)

        wv_status = adapter.service.status_answer("jaeger-worldview")[0]
        assert wv_status.health.value == "disabled"
    finally:
        adapter.close()
    assert get_default_status_filter() is None


def test_close_unsubscribes_listeners(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(MODULE_STATUS_FLAG, "1")
    rt = _make_stub_runtime(tmp_path)
    adapter = init_module_status_adapter(rt)
    assert adapter is not None
    assert len(adapter._unsubscribers) == 2
    assert get_default_status_filter() is adapter.service

    adapter.close()
    assert adapter._unsubscribers == []
    assert get_default_status_filter() is None

    # Publishing after close must not raise or attempt writes to the closed ledger.
    rt.events.publish(
        "package.test_result",
        {
            "module": "jaeger-contracts",
            "command": "pytest packages/jaeger-contracts",
            "passed": 1,
            "failed": 0,
            "exit_code": 0,
            "receipt_ref": "receipt-after-close",
        },
        session_id="default",
    )
    rt.global_bus.publish(
        "package.test_result",
        {
            "module": "jaeger-contracts",
            "command": "pytest packages/jaeger-contracts",
            "passed": 1,
            "failed": 0,
            "exit_code": 0,
            "receipt_ref": "receipt-global-after-close",
        },
    )
