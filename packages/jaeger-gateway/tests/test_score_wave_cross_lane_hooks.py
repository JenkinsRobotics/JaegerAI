"""Focused integration tests for Score-Raise Wave cross-lane hooks."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from jaeger_gateway.modules import ModuleToggleRegistry, default_voice_duplex_enabled
from jaeger_gateway.plugin_runtime import check_plugin_allowed
from jaeger_gateway.runtime_modules.live_work_sources import build_sources
from jaeger_gateway.runtime_modules.turn_model_router import (
    get_provider_health_monitor,
    get_task_model_router,
    resolve_task_route,
)


def test_hook1_plugin_spdx_gate_blocks_gpl_and_allows_apache(tmp_path: Path) -> None:
    pdir = tmp_path / "sample-plugin"
    pdir.mkdir()
    (pdir / "plugin.json").write_text(json.dumps({"id": "sample-plugin", "license": "GPL-3.0-only"}), encoding="utf-8")
    allowed, reason = check_plugin_allowed("sample-plugin", pdir, manifest_license="GPL-3.0-only")
    assert allowed is False
    assert "SPDX" in reason

    allowed_ok, reason_ok = check_plugin_allowed("sample-plugin", pdir, manifest_license="Apache-2.0")
    assert allowed_ok is True
    assert reason_ok == ""


def test_hook2_voice_duplex_default_off_without_receipt(tmp_path: Path) -> None:
    assert default_voice_duplex_enabled(tmp_path) is False
    reg = ModuleToggleRegistry(state_dir=tmp_path)
    assert reg.is_enabled("voice_duplex") is False


def test_hook3_turn_model_router_wires_health_and_task_router(tmp_path: Path) -> None:
    rt = SimpleNamespace(state_dir=tmp_path)
    health = get_provider_health_monitor(rt)
    assert health is rt.provider_health
    router = get_task_model_router(rt)
    assert router is rt.task_model_router
    chain, _attempts = resolve_task_route(rt, task_kind="chat")
    assert isinstance(chain, list)


def test_hook4_live_work_sources_wires_lane_c_callbacks() -> None:
    rt = SimpleNamespace(task_board=None, global_bus=None, coordinator=None, store=None, modules=None)
    sources = build_sources(rt)
    assert sources.run_links is not None
    assert sources.plan_artifacts is not None
    assert sources.plan_supervision is not None
    assert sources.run_links() == {}
    assert sources.plan_artifacts("plan-1") == {}
    assert sources.plan_supervision("plan-1") is None
