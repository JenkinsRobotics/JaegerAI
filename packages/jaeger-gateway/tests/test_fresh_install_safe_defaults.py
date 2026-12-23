"""Regression tests proving fresh installs default to safe approval & sandboxed execution."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from jaeger_contracts import AutonomyMode
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.runtime_modules.execution_mode_service import get_execution_mode, parse_autonomy_mode


def test_fresh_install_defaults_to_safe_approval_and_sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A brand-new state_dir must never start in yolo, full_access, or unconfined mode."""
    monkeypatch.delenv("JAEGER_AUTONOMY_MODE", raising=False)
    monkeypatch.delenv("JAEGER_ELEVATED", raising=False)

    state_dir = tmp_path / "fresh_state"
    ws = tmp_path / "fresh_ws"
    ws.mkdir()

    rt = ModularGatewayRuntime(state_dir=state_dir, workspace=ws)
    try:
        mode_info = get_execution_mode(rt)
        assert mode_info["autonomy_mode"] == AutonomyMode.WORKSPACE_SANDBOX.value
        assert mode_info["autonomy_mode"] != "full_access"
        assert mode_info["elevated"] is False
        assert rt._elevated_mode is False  # noqa: SLF001
        if sys.platform == "darwin":
            assert mode_info["sandbox"] == "macos_seatbelt"
            assert mode_info["sandbox"] != "unconfined"
        assert parse_autonomy_mode("default") == AutonomyMode.WORKSPACE_SANDBOX
    finally:
        rt.close()


def test_explicit_owner_execution_mode_persists_without_override(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An explicit owner choice saved in execution_mode.json is respected across restarts."""
    monkeypatch.delenv("JAEGER_AUTONOMY_MODE", raising=False)
    monkeypatch.delenv("JAEGER_ELEVATED", raising=False)

    state_dir = tmp_path / "owner_state"
    state_dir.mkdir(parents=True, exist_ok=True)
    ws = tmp_path / "owner_ws"
    ws.mkdir()
    (state_dir / "execution_mode.json").write_text(
        json.dumps({"autonomy_mode": "full_access", "elevated": True}),
        encoding="utf-8",
    )

    rt = ModularGatewayRuntime(state_dir=state_dir, workspace=ws)
    try:
        mode_info = get_execution_mode(rt)
        assert mode_info["autonomy_mode"] == "full_access"
        assert mode_info["elevated"] is True
    finally:
        rt.close()


def test_corrupt_execution_mode_file_fails_closed_to_safe_default(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unreadable or corrupt execution_mode.json must fail closed to safe approval mode."""
    monkeypatch.delenv("JAEGER_AUTONOMY_MODE", raising=False)
    monkeypatch.delenv("JAEGER_ELEVATED", raising=False)

    state_dir = tmp_path / "corrupt_state"
    state_dir.mkdir(parents=True, exist_ok=True)
    ws = tmp_path / "corrupt_ws"
    ws.mkdir()
    (state_dir / "execution_mode.json").write_text("{not-valid-json", encoding="utf-8")

    rt = ModularGatewayRuntime(state_dir=state_dir, workspace=ws)
    try:
        assert rt._autonomy_mode == AutonomyMode.WORKSPACE_SANDBOX  # noqa: SLF001
        assert rt._elevated_mode is False  # noqa: SLF001
    finally:
        rt.close()


def test_no_legacy_default_gemma4_paths_alias() -> None:
    """Legacy hardcoded Gemma default helper alias must stay removed."""
    import jaeger_models
    from jaeger_models import llama_server

    assert not hasattr(jaeger_models, "default_gemma4_paths")
    assert not hasattr(llama_server, "default_gemma4_paths")
    assert callable(jaeger_models.default_local_gguf_paths)
