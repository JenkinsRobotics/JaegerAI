"""Tests for the pinned, reviewed plugin catalog, license gate, and lifecycle flows."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from jaeger_skills import (
    PluginAlreadyInstalledError,
    PluginCatalog,
    PluginCatalogEntry,
    PluginCatalogGate,
    PluginHashMismatchError,
    PluginLicenseError,
    PluginLifecycleManager,
    PluginNotInCatalogError,
    PluginNotInstalledError,
    PluginRemovedError,
    PluginReviewError,
    RemovedPluginEntry,
    check_plugin_license,
    compute_plugin_sha256,
    load_plugin_catalog,
)

REPO_ROOT = Path(__file__).resolve().parents[3]


def _build_plugin_bundle(base: Path, pid: str, version: str, license_str: str | None, code: str) -> Path:
    pdir = base / f"{pid}-{version}"
    pdir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "id": pid,
        "name": f"Test {pid}",
        "version": version,
        "entry": "extension.py",
    }
    if license_str is not None:
        manifest["license"] = license_str
    (pdir / "plugin.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    (pdir / "extension.py").write_text(code, encoding="utf-8")
    return pdir


@pytest.mark.parametrize(
    "expr",
    ["Apache-2.0", "MIT", "BSD-2-Clause", "BSD-3-Clause", "ISC", "MPL-2.0", "BSD-2-Clause AND Apache-2.0"],
)
def test_license_policy_allows_permissive_spdx(expr: str) -> None:
    res = check_plugin_license(expr)
    assert res.allowed is True, res.reason


@pytest.mark.parametrize(
    "expr",
    [
        "AGPL-3.0",
        "AGPL-3.0-only",
        "AGPL-3.0-or-later",
        "GPL-2.0",
        "GPL-2.0-only",
        "GPL-3.0-or-later",
        "GPLv3",
        "GNU General Public License v3",
        "Apache-2.0 AND GPL-3.0-only",
        "UNLICENSED",
        "NONE",
        "NOASSERTION",
        "Proprietary",
        "Unknown-Custom-1.0",
        "",
        None,
    ],
)
def test_license_policy_blocks_agpl_gpl_unlicensed_and_unknown(expr: str | None) -> None:
    res = check_plugin_license(expr)
    assert res.allowed is False


def test_bundled_curated_catalog_verifies_all_real_repo_extensions() -> None:
    catalog = load_plugin_catalog()
    assert len(catalog) == 16
    gate = PluginCatalogGate(catalog)
    for entry in catalog.list_entries(review_status="reviewed"):
        assert entry.source.startswith("in-tree:")
        rel_dir = entry.source.removeprefix("in-tree:")
        decision = gate.verify_directory(entry.id, REPO_ROOT / rel_dir)
        assert decision.allowed is True, f"{entry.id} failed verification: {decision.reason}"


def test_install_blocks_hash_mismatch_license_unreviewed_removed_and_unknown(tmp_path: Path) -> None:
    src = tmp_path / "sources"
    plugins_dir = tmp_path / "installed"

    good_dir = _build_plugin_bundle(src, "demo-ok", "1.0.0", "Apache-2.0", "def register(ctx): pass\n")
    good_sha = compute_plugin_sha256(good_dir)

    pending_dir = _build_plugin_bundle(src, "demo-pending", "1.0.0", "MIT", "def register(ctx): pass\n")
    pending_sha = compute_plugin_sha256(pending_dir)

    gpl_dir = _build_plugin_bundle(src, "demo-gpl", "1.0.0", "GPL-3.0-only", "def register(ctx): pass\n")
    gpl_sha = compute_plugin_sha256(gpl_dir)

    agpl_dir = _build_plugin_bundle(src, "demo-agpl", "1.0.0", "AGPL-3.0-or-later", "def register(ctx): pass\n")
    agpl_sha = compute_plugin_sha256(agpl_dir)

    unlic_dir = _build_plugin_bundle(src, "demo-unlic", "1.0.0", "UNLICENSED", "def register(ctx): pass\n")
    unlic_sha = compute_plugin_sha256(unlic_dir)

    catalog = PluginCatalog(
        entries=[
            PluginCatalogEntry("demo-ok", "1.0.0", good_sha, "local:demo-ok", "Apache-2.0", "reviewed"),
            PluginCatalogEntry("demo-pending", "1.0.0", pending_sha, "local:demo-pending", "MIT", "pending"),
            PluginCatalogEntry("demo-gpl", "1.0.0", gpl_sha, "local:demo-gpl", "GPL-3.0-only", "reviewed"),
            PluginCatalogEntry("demo-agpl", "1.0.0", agpl_sha, "local:demo-agpl", "AGPL-3.0-or-later", "reviewed"),
            PluginCatalogEntry("demo-unlic", "1.0.0", unlic_sha, "local:demo-unlic", "UNLICENSED", "reviewed"),
            PluginCatalogEntry("demo-revoked", "1.0.0", good_sha, "local:demo-revoked", "MIT", "reviewed"),
        ],
        removed=[RemovedPluginEntry("demo-revoked", "CVE-2026-0001 revoked")],
    )
    mgr = PluginLifecycleManager(catalog, plugins_dir)

    # Unknown plugin blocked
    with pytest.raises(PluginNotInCatalogError):
        mgr.install("unknown-plugin", good_dir)

    # Unreviewed plugin blocked
    with pytest.raises(PluginReviewError):
        mgr.install("demo-pending", pending_dir)

    # GPL, AGPL, and unlicensed plugins blocked
    with pytest.raises(PluginLicenseError):
        mgr.install("demo-gpl", gpl_dir)
    with pytest.raises(PluginLicenseError):
        mgr.install("demo-agpl", agpl_dir)
    with pytest.raises(PluginLicenseError):
        mgr.install("demo-unlic", unlic_dir)

    # Kill-listed plugin blocked
    with pytest.raises(PluginRemovedError):
        mgr.install("demo-revoked", good_dir)

    # Hash mismatch blocked and leaves no partial install
    tampered_dir = _build_plugin_bundle(src, "demo-ok-bad", "1.0.0", "Apache-2.0", "def register(ctx): return 999\n")
    with pytest.raises(PluginHashMismatchError):
        mgr.install("demo-ok", tampered_dir)
    assert not (plugins_dir / "demo-ok").exists()


def test_install_update_verify_and_clean_remove_flow(tmp_path: Path) -> None:
    src = tmp_path / "sources"
    plugins_dir = tmp_path / "installed"

    v1_dir = _build_plugin_bundle(src, "alpha", "1.0.0", "Apache-2.0", "VERSION = 1\n")
    v1_sha = compute_plugin_sha256(v1_dir)
    v2_dir = _build_plugin_bundle(src, "alpha", "2.0.0", "Apache-2.0", "VERSION = 2\n")
    v2_sha = compute_plugin_sha256(v2_dir)

    cat_v1 = PluginCatalog([
        PluginCatalogEntry("alpha", "1.0.0", v1_sha, "local:alpha@1.0.0", "Apache-2.0", "reviewed"),
    ])
    mgr = PluginLifecycleManager(cat_v1, plugins_dir)

    # Install v1
    rec1 = mgr.install("alpha", v1_dir)
    assert rec1.version == "1.0.0"
    assert rec1.sha256 == v1_sha
    assert mgr.verify_installed("alpha").allowed is True

    # Duplicate install rejected
    with pytest.raises(PluginAlreadyInstalledError):
        mgr.install("alpha", v1_dir)

    # Failed update (hash mismatch against v2 pin) preserves v1 intact
    cat_v2 = PluginCatalog([
        PluginCatalogEntry("alpha", "2.0.0", v2_sha, "local:alpha@2.0.0", "Apache-2.0", "reviewed"),
    ])
    bad_v2 = _build_plugin_bundle(src, "alpha-bad", "2.0.0", "Apache-2.0", "VERSION = 999\n")
    with pytest.raises(PluginHashMismatchError):
        mgr.update("alpha", bad_v2, catalog=cat_v2)
    assert (plugins_dir / "alpha" / "extension.py").read_text(encoding="utf-8") == "VERSION = 1\n"

    # Valid update to v2 succeeds atomically
    rec2 = mgr.update("alpha", v2_dir, catalog=cat_v2)
    assert rec2.version == "2.0.0"
    assert rec2.sha256 == v2_sha
    assert (plugins_dir / "alpha" / "extension.py").read_text(encoding="utf-8") == "VERSION = 2\n"
    assert mgr.verify_installed("alpha").allowed is True

    # Post-install disk tampering is caught by verify_installed
    (plugins_dir / "alpha" / "extension.py").write_text("TAMPERED = True\n", encoding="utf-8")
    tampered_decision = mgr.verify_installed("alpha")
    assert tampered_decision.allowed is False
    assert tampered_decision.code == "hash_mismatch"

    # Clean removal deletes files and state
    removed = mgr.remove("alpha")
    assert removed == {"id": "alpha", "removed": True}
    assert not (plugins_dir / "alpha").exists()
    assert mgr.list_installed() == ()

    # Removing again raises PluginNotInstalledError
    with pytest.raises(PluginNotInstalledError):
        mgr.remove("alpha")
