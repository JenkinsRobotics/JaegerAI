"""Comprehensive tests for the Jenkins Robotics Marketplace Adapter Pack."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import subprocess
import sys
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
_GATEWAY_SRC = str(REPO_ROOT / "packages" / "jaeger-gateway" / "src")
if _GATEWAY_SRC not in sys.path:
    sys.path.insert(0, _GATEWAY_SRC)

from jaeger_gateway import GatewayStore  # noqa: E402
from jaeger_gateway.extension_slots import ExtensionSlotRegistry  # noqa: E402
from jaeger_gateway.plugin_runtime import PluginRuntime  # noqa: E402

PACK_ROOT = REPO_ROOT / "extensions" / "jenkins-robotics"

EXPECTED_SUITES: dict[str, tuple[str, tuple[str, ...]]] = {
    "aether-suite": (
        "jenkins-aether-suite",
        (
            "AetherStudio",
            "Aether-CAD",
            "Aether-Animation",
            "Aether-Video",
            "Aether-Vector",
            "Aether-Sketch",
            "Aether-Map",
            "Aether-IO",
        ),
    ),
    "jp01-robotics": (
        "jenkins-jp01-robotics",
        (
            "Jaeger-JP01",
            "JP01_Firmware",
            "JROS",
            "JaegerArena",
            "JaegerAvatar",
            "JaegerMatrixAnimations",
            "JaegerStudio",
            "Arduino-LD19",
            "Arduino-STServo",
            "SCServo_JR",
        ),
    ),
    "jenkins-fabrication": (
        "jenkins-fabrication",
        (
            "JenkinsCNC",
            "JenkinsCNCPostProcessor",
            "Duet2CNC",
            "Jenkins3D",
            "JenkinsSLA",
            "Autonomous_Rover",
            "TicTacToe_UR_Robot",
        ),
    ),
    "jenkins-studio-templates": (
        "jenkins-studio-templates",
        (
            "JenkinsRoboticsStudio",
            "JaegerAI-Website",
            "JenkinsRobotics.github.io",
            "JaegerTemplate",
            "template-design-project",
            "template-engineering-complex",
            "template-engineering-simple",
            "template-software-application",
        ),
    ),
}


def _load_base_module() -> Any:
    mod_name = "jaeger_jenkins_robotics_adapter_base"
    existing = sys.modules.get(mod_name)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(mod_name, str(PACK_ROOT / "_adapter_base.py"))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def _init_temp_git_repo(repo_dir: Path, *, remote_url: str = "") -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main", str(repo_dir)], check=True, capture_output=True, timeout=5)
    subprocess.run(["git", "-C", str(repo_dir), "config", "user.email", "test@jenkinsrobotics.local"], check=True, capture_output=True, timeout=5)
    subprocess.run(["git", "-C", str(repo_dir), "config", "user.name", "Test Bot"], check=True, capture_output=True, timeout=5)
    if remote_url:
        subprocess.run(["git", "-C", str(repo_dir), "remote", "add", "origin", remote_url], check=True, capture_output=True, timeout=5)
    (repo_dir / "README.md").write_text("# Test Repo\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo_dir), "add", "README.md"], check=True, capture_output=True, timeout=5)
    subprocess.run(["git", "-C", str(repo_dir), "commit", "-m", "initial"], check=True, capture_output=True, timeout=5)


class _CoreConnector:
    def dispatch_action(self, repo: str, action: str, payload: Any = None) -> dict[str, Any]:
        return {"provider": "core", "repo": repo, "action": action, "payload": payload}


def test_all_four_extensions_load_and_catalog_33_repos(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAEGER_REPOS_ROOT", str(tmp_path))
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    registry = ExtensionSlotRegistry(state_dir=tmp_path)
    registry.register_default("connector", "core-connector", _CoreConnector())

    runtime = PluginRuntime(store, plugins_dir=PACK_ROOT, slot_registry=registry)
    discovered = {item["id"]: item for item in runtime.list_installed()}
    assert set(EXPECTED_SUITES.keys()).issubset(discovered.keys())

    cataloged_repos: set[str] = set()
    for suite_id, (expected_slot, expected_repos) in EXPECTED_SUITES.items():
        info = runtime.set_enabled(suite_id, True)
        assert info["enabled"] is True
        assert info["loaded"] is True
        assert info["healthy"] is True
        assert info["error"] == ""
        assert len(info["tools"]) == 3

        registry.select_active("connector", expected_slot)
        resolved = registry.resolve("connector")
        assert resolved is not None
        assert resolved.name == expected_slot
        assert resolved.plugin_id == suite_id
        assert resolved.priority == 50

        specs = resolved.impl.list_specs()
        repo_names = tuple(item["name"] for item in specs)
        assert repo_names == expected_repos
        for spec in specs:
            assert spec["suite"] == suite_id
            assert spec["description"]
            assert len(spec["capabilities"]) >= 1
            cataloged_repos.add(spec["name"])

    assert len(cataloged_repos) == 33


def test_installed_vs_missing_detection_with_git_metadata(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAEGER_REPOS_ROOT", str(tmp_path))
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    registry = ExtensionSlotRegistry(state_dir=tmp_path)
    runtime = PluginRuntime(store, plugins_dir=PACK_ROOT, slot_registry=registry)
    runtime.set_enabled("jp01-robotics", True)
    registry.select_active("connector", "jenkins-jp01-robotics")

    jros_dir = tmp_path / "JROS"
    jros_dir.mkdir(parents=True, exist_ok=True)
    (jros_dir / "pyproject.toml").write_text("[project]\nname='jros'\n", encoding="utf-8")
    (jros_dir / "scripts").mkdir()
    _init_temp_git_repo(jros_dir, remote_url="https://github.com/JenkinsRobotics/JROS.git")
    subprocess.run(["git", "-C", str(jros_dir), "add", "pyproject.toml"], check=True, capture_output=True, timeout=5)
    subprocess.run(["git", "-C", str(jros_dir), "commit", "-m", "add pyproject"], check=True, capture_output=True, timeout=5)

    summary = registry.invoke_safe("connector", "dispatch_action", "*", "status")
    assert summary["suite"] == "jp01-robotics"
    assert summary["repos_root"] == str(tmp_path)
    assert summary["total"] == 10
    assert summary["installed_count"] == 1
    assert summary["missing_count"] == 9

    jros_probe = registry.invoke_safe("connector", "dispatch_action", "JROS", "probe")
    assert jros_probe["status"] == "installed"
    assert jros_probe["installed"] is True
    assert jros_probe["healthy"] is True
    assert "pyproject.toml" in jros_probe["markers"]
    assert "scripts" in jros_probe["entrypoints"]
    assert jros_probe["git"]["is_git_repo"] is True
    assert jros_probe["git"]["branch"] == "main"
    assert len(jros_probe["git"]["commit"]) >= 7
    assert jros_probe["git"]["dirty"] is False
    assert jros_probe["git"]["remote_url"] == "https://github.com/JenkinsRobotics/JROS.git"

    # Dirty working tree detection
    (jros_dir / "untracked.txt").write_text("dirty\n", encoding="utf-8")
    dirty_probe = registry.invoke_safe("connector", "dispatch_action", "JROS", "probe")
    assert dirty_probe["git"]["dirty"] is True

    # Missing repo detection
    missing_probe = registry.invoke_safe("connector", "dispatch_action", "Jaeger-JP01", "probe")
    assert missing_probe["status"] == "missing"
    assert missing_probe["installed"] is False
    assert missing_probe["git"] is None
    assert missing_probe["markers"] == []


def test_install_repo_is_strictly_fail_closed_and_supports_injected_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("JAEGER_REPOS_ROOT", str(tmp_path))
    base = _load_base_module()

    calls: list[list[str]] = []

    def _fake_runner(cmd: list[str]) -> dict[str, Any]:
        calls.append(list(cmd))
        return {"returncode": 0, "stdout": "cloned ok", "stderr": ""}

    specs = (
        base.RepoSpec(
            name="AetherStudio",
            suite="aether-suite",
            description="Unified Aether studio",
            remote_url="https://github.com/JenkinsRobotics/AetherStudio.git",
            capabilities=("studio_host",),
        ),
        base.RepoSpec(
            name="Aether-Video",
            suite="aether-suite",
            description="Local video repo",
            remote_url="",
            capabilities=("video_editing",),
        ),
    )
    adapter = base.RepoAdapterBase("aether-suite", specs, runner=_fake_runner)

    # Plan install is purely read-only
    plan = adapter.plan_install("AetherStudio")
    assert plan["requires_owner_approval"] is True
    assert plan["dry_run"] is True
    assert plan["already_installed"] is False
    assert plan["clone_cmd"] == [
        "git",
        "clone",
        "https://github.com/JenkinsRobotics/AetherStudio.git",
        str(tmp_path / "AetherStudio"),
    ]
    assert not (tmp_path / "AetherStudio").exists()
    assert calls == []

    # Fail-closed when owner_approved=False (both dry_run=True and dry_run=False)
    for dry_run in (True, False):
        denied = adapter.install_repo("AetherStudio", owner_approved=False, dry_run=dry_run)
        assert denied["ok"] is False
        assert denied["executed"] is False
        assert denied["requires_owner_approval"] is True
    assert calls == []

    # Fail-closed via dispatch_action default payload
    denied_dispatch = adapter.dispatch_action("AetherStudio", "install")
    assert denied_dispatch["ok"] is False
    assert denied_dispatch["requires_owner_approval"] is True
    assert calls == []

    # Approved dry_run still does not execute
    approved_dry = adapter.install_repo("AetherStudio", owner_approved=True, dry_run=True)
    assert approved_dry["ok"] is True
    assert approved_dry["executed"] is False
    assert approved_dry["dry_run"] is True
    assert calls == []

    # Local-only repo without remote_url refuses cleanly
    no_remote = adapter.install_repo("Aether-Video", owner_approved=True, dry_run=False)
    assert no_remote["ok"] is False
    assert no_remote["executed"] is False
    assert calls == []

    # Explicit owner_approved=True AND dry_run=False invokes injected runner
    executed = adapter.install_repo("AetherStudio", owner_approved=True, dry_run=False)
    assert executed["ok"] is True
    assert executed["executed"] is True
    assert executed["dry_run"] is False
    assert executed["returncode"] == 0
    assert executed["stdout"] == "cloned ok"
    assert calls == [
        [
            "git",
            "clone",
            "https://github.com/JenkinsRobotics/AetherStudio.git",
            str(tmp_path / "AetherStudio"),
        ]
    ]

    # Already installed repo skips runner
    (tmp_path / "AetherStudio").mkdir()
    already = adapter.install_repo("AetherStudio", owner_approved=True, dry_run=False)
    assert already["ok"] is True
    assert already["executed"] is False
    assert len(calls) == 1


def test_teardown_and_disable_revert_connector_slot_to_core_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("JAEGER_REPOS_ROOT", str(tmp_path))
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    registry = ExtensionSlotRegistry(state_dir=tmp_path)
    registry.register_default("connector", "core-connector", _CoreConnector())

    runtime = PluginRuntime(store, plugins_dir=PACK_ROOT, slot_registry=registry)
    runtime.set_enabled("jenkins-fabrication", True)
    registry.select_active("connector", "jenkins-fabrication")
    active = registry.resolve("connector")
    assert active is not None
    assert active.name == "jenkins-fabrication"
    assert active.is_default is False

    # Disabling calls teardown() and unregisters the plugin's slot, reverting to core default
    disabled = runtime.set_enabled("jenkins-fabrication", False)
    assert disabled["enabled"] is False
    assert disabled["loaded"] is False

    reverted = registry.resolve("connector")
    assert reverted is not None
    assert reverted.name == "core-connector"
    assert reverted.is_default is True

    slots_summary = registry.list_slots("connector")["slots"]["connector"]
    provider_names = [p["name"] for p in slots_summary["providers"]]
    assert "jenkins-fabrication" not in provider_names
    assert "core-connector" in provider_names
