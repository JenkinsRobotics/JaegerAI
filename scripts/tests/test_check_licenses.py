"""Unit tests for scripts/check_licenses.py."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import check_licenses as cl


def test_classify_license_blocks_gpl_agpl_lgpl_and_unknown() -> None:
    assert cl.classify_license("Apache-2.0") == "ok"
    assert cl.classify_license("MIT") == "ok"
    assert cl.classify_license("BSD-3-Clause") == "ok"
    assert cl.classify_license("Apache-2.0 OR MIT") == "ok"
    assert cl.classify_license("MIT OR GPL-3.0-only") == "ok"
    assert cl.classify_license("LGPL-3.0-only OR GPL-2.0-only") == "lgpl"
    assert cl.classify_license("LGPL-2.1-only") == "lgpl"
    assert cl.classify_license("GPL-3.0-only") == "gpl"
    assert cl.classify_license("GNU General Public License v3 (GPLv3)") == "gpl"
    assert cl.classify_license("AGPL-3.0-only") == "agpl"
    assert cl.classify_license("GNU Affero General Public License v3") == "agpl"
    assert cl.classify_license("") == "unknown"
    assert cl.classify_license("UNKNOWN") == "unknown"
    assert cl.classify_license("UNLICENSED") == "unknown"


def test_first_party_pyproject_and_package_json_checks(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "root"\nlicense = "Apache-2.0"\n', encoding="utf-8")
    bad_pkg = tmp_path / "packages" / "jaeger-bad"
    bad_pkg.mkdir(parents=True)
    (bad_pkg / "pyproject.toml").write_text('[project]\nname = "jaeger-bad"\nlicense = "MIT"\n', encoding="utf-8")

    findings = cl.check_first_party_pyprojects(tmp_path)
    assert len(findings) == 1
    assert findings[0].target == "packages/jaeger-bad/pyproject.toml"
    assert findings[0].category == "first_party_mismatch"

    (tmp_path / "package.json").write_text(
        json.dumps({"name": "ui", "private": False, "license": "MIT"}), encoding="utf-8"
    )
    allow = {"vendored_packages": {}, "python_packages": {}, "npm_packages": {}}
    pkg_findings = cl.check_package_jsons(tmp_path, allow)
    cats = {f.category for f in pkg_findings}
    assert cats == {"first_party_mismatch", "not_private"}


def test_npm_lockfile_detects_gpl_and_unknown(tmp_path: Path) -> None:
    lock = {
        "packages": {
            "": {"name": "app"},
            "node_modules/good": {"version": "1.0.0", "license": "MIT"},
            "node_modules/bad-gpl": {"version": "2.0.0", "license": "GPL-3.0-only"},
            "node_modules/no-lic": {"version": "0.1.0"},
        }
    }
    (tmp_path / "package-lock.json").write_text(json.dumps(lock), encoding="utf-8")
    allow = {"vendored_packages": {}, "python_packages": {}, "npm_packages": {}}
    scanned, findings = cl.check_npm_lockfiles(tmp_path, allow)
    assert scanned == 3
    by_cat = {f.category for f in findings}
    assert by_cat == {"gpl", "unknown"}


def test_allowlist_requires_reason(tmp_path: Path) -> None:
    bad = tmp_path / "allow.json"
    bad.write_text(json.dumps({"python_packages": {"foo": {"license": "MIT", "reason": ""}}}), encoding="utf-8")
    with pytest.raises(ValueError, match="reason"):
        cl.load_allowlist(bad)


def test_repo_manifests_and_npm_lockfiles_pass() -> None:
    rc = cl.main(["--repo-root", str(cl.REPO_ROOT), "--allowlist", str(cl.DEFAULT_ALLOWLIST)])
    assert rc == 0
