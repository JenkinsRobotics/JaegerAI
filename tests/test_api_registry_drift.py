"""Tests for scripts/refresh_api_registry.py --check drift detection."""

from __future__ import annotations

import copy
import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "refresh_api_registry.py"


def _load_refresh_module():
    spec = importlib.util.spec_from_file_location("refresh_api_registry_under_test", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_api_registry_check_passes_on_clean_tree() -> None:
    mod = _load_refresh_module()
    reg = json.loads(mod.REGISTRY_JSON.read_text(encoding="utf-8"))
    stubs = json.loads(mod.STUBS_JSON.read_text(encoding="utf-8"))
    errors = mod.validate(reg, stubs, check_drift=True)
    assert errors == []


def test_api_registry_check_catches_missing_ownership_file() -> None:
    mod = _load_refresh_module()
    reg = json.loads(mod.REGISTRY_JSON.read_text(encoding="utf-8"))
    stubs = json.loads(mod.STUBS_JSON.read_text(encoding="utf-8"))
    mutated = copy.deepcopy(reg)
    for entry in mutated["entries"]:
        if entry.get("ownership", {}).get("file"):
            entry["ownership"]["file"] = "packages/jaeger-gateway/src/jaeger_gateway/does_not_exist_drift.py"
            break
    errors = mod.validate(mutated, stubs, check_drift=True)
    assert any("ownership.file" in e for e in errors)


def test_api_registry_check_catches_missing_proposed_file() -> None:
    mod = _load_refresh_module()
    reg = json.loads(mod.REGISTRY_JSON.read_text(encoding="utf-8"))
    stubs = json.loads(mod.STUBS_JSON.read_text(encoding="utf-8"))
    mutated = copy.deepcopy(reg)
    for entry in mutated["entries"]:
        if entry.get("ownership", {}).get("proposed_file"):
            entry["ownership"]["proposed_file"] = "packages/jaeger-gateway/src/jaeger_gateway/billing_disabled.py"
            break
    errors = mod.validate(mutated, stubs, check_drift=True)
    assert any("ownership.proposed_file" in e for e in errors)


def test_api_registry_check_catches_csv_tamper_and_missing_csv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load_refresh_module()
    reg = json.loads(mod.REGISTRY_JSON.read_text(encoding="utf-8"))
    stubs = json.loads(mod.STUBS_JSON.read_text(encoding="utf-8"))

    tampered_csv = tmp_path / "registry.csv"
    with mod.REGISTRY_CSV.open("r", encoding="utf-8", newline="") as handle:
        original = handle.read()
    tampered_csv.write_text(original.replace("behavior_verified", "tampered_level", 1), encoding="utf-8")
    monkeypatch.setattr(mod, "REGISTRY_CSV", tampered_csv)
    errors = mod.validate(reg, stubs, check_drift=True)
    assert any("registry.csv drifted" in e for e in errors)

    tampered_csv.unlink()
    errors_missing = mod.validate(reg, stubs, check_drift=True)
    assert any("missing CSV export" in e for e in errors_missing)


def test_api_registry_check_catches_verified_flip() -> None:
    mod = _load_refresh_module()
    reg = json.loads(mod.REGISTRY_JSON.read_text(encoding="utf-8"))
    stubs = json.loads(mod.STUBS_JSON.read_text(encoding="utf-8"))
    mutated = copy.deepcopy(reg)
    for entry in mutated["entries"]:
        if not entry.get("verified"):
            entry["verified"] = True
            break
    errors = mod.validate(mutated, stubs, check_drift=True)
    assert any("verified/verification_level mismatch" in e for e in errors)


def test_api_registry_check_catches_repo_status_drift() -> None:
    mod = _load_refresh_module()
    reg = json.loads(mod.REGISTRY_JSON.read_text(encoding="utf-8"))
    stubs = json.loads(mod.STUBS_JSON.read_text(encoding="utf-8"))
    mutated = copy.deepcopy(reg)
    for entry in mutated["entries"]:
        if entry["surface"] == "Web routes" and entry.get("repo_status") == "registered":
            entry["repo_status"] = "absent"
            break
    errors = mod.validate(mutated, stubs, check_drift=True)
    assert any("repo_status drift" in e for e in errors)


def test_api_registry_check_catches_bogus_revision() -> None:
    mod = _load_refresh_module()
    reg = json.loads(mod.REGISTRY_JSON.read_text(encoding="utf-8"))
    stubs = json.loads(mod.STUBS_JSON.read_text(encoding="utf-8"))
    mutated = copy.deepcopy(reg)
    # A well-formed hash that is absent locally (shallow clone) or rewritten
    # (squash/rebase) must not fail; only a malformed revision fails.
    mutated["revision"] = "deadbeef0"
    errors = mod.validate(mutated, stubs, check_drift=True)
    assert not any("invalid revision" in e for e in errors)

    mutated["revision"] = "not-a-commit"
    errors = mod.validate(mutated, stubs, check_drift=True)
    assert any("invalid revision" in e for e in errors)


def test_api_registry_check_catches_source_route_removal(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load_refresh_module()
    reg = json.loads(mod.REGISTRY_JSON.read_text(encoding="utf-8"))
    stubs = json.loads(mod.STUBS_JSON.read_text(encoding="utf-8"))

    orig_scan = mod._scan_gateway_sources

    def _scan_without_cron():
        scan = orig_scan()
        scan["reg_routes"] = {r for r in scan["reg_routes"] if r[1] != "/api/cron/jobs"}
        scan["reg_paths"] = {p for p in scan["reg_paths"] if p != "/api/cron/jobs"}
        scan["route_files"] = {k: v for k, v in scan["route_files"].items() if k[1] != "/api/cron/jobs"}
        scan["path_files"] = {k: v for k, v in scan["path_files"].items() if k != "/api/cron/jobs"}
        return scan

    monkeypatch.setattr(mod, "_scan_gateway_sources", _scan_without_cron)
    errors = mod.validate(reg, stubs, check_drift=True)
    assert any("repo_status drift" in e for e in errors)


def test_api_registry_check_catches_unmapped_disk_package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load_refresh_module()
    reg = json.loads(mod.REGISTRY_JSON.read_text(encoding="utf-8"))
    stubs = json.loads(mod.STUBS_JSON.read_text(encoding="utf-8"))

    fake_pkgs = tmp_path / "packages"
    fake_pkgs.mkdir()
    for p in mod.PACKAGES_DIR.iterdir():
        if p.is_dir() and p.name.startswith("jaeger-"):
            (fake_pkgs / p.name).mkdir()
    (fake_pkgs / "jaeger-zzz-drift").mkdir()
    monkeypatch.setattr(mod, "PACKAGES_DIR", fake_pkgs)

    errors = mod.validate(reg, stubs, check_drift=True)
    assert any("packages mismatch with disk" in e for e in errors)
    assert any("PACKAGE_DOMAIN_MAP" in e for e in errors)


def test_api_registry_check_catches_established_owner_pointing_at_other_existing_file() -> None:
    mod = _load_refresh_module()
    reg = json.loads(mod.REGISTRY_JSON.read_text(encoding="utf-8"))
    stubs = json.loads(mod.STUBS_JSON.read_text(encoding="utf-8"))
    mutated = copy.deepcopy(reg)
    found = False
    for entry in mutated["entries"]:
        if entry.get("name") == "GET /api/plugins/kanban/boards":
            entry["ownership"]["file"] = "packages/jaeger-orchestration/src/jaeger_orchestration/board.py"
            entry["ownership"]["module"] = "jaeger_orchestration.board"
            found = True
            break
    assert found
    errors = mod.validate(mutated, stubs, check_drift=True)
    assert any("established ownership drift" in error for error in errors)
