"""Unit tests for scripts/check_licenses.py and shared plugin_catalog SPDX policy."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import check_licenses as cl


@pytest.mark.parametrize(
    "spdx",
    [
        "MIT",
        "MIT-0",
        "Apache-2.0",
        "BSD-2-Clause",
        "BSD-3-Clause",
        "0BSD",
        "ISC",
        "Zlib",
        "Unicode-DFS-2016",
        "Unicode-3.0",
        "PSF-2.0",
        "Python-2.0",
        "MPL-2.0",
        "CC0-1.0",
        "Unlicense",
        "BlueOak-1.0.0",
        "BSL-1.0",
    ],
)
def test_allowed_commercial_ok_permissive_spdx(spdx: str) -> None:
    dec = cl.evaluate_license(spdx)
    assert dec.allowed is True, dec.reason


@pytest.mark.parametrize(
    "denied",
    [
        "GPL-2.0-only",
        "GPL-3.0-or-later",
        "AGPL-3.0-only",
        "LGPL-2.1-only",
        "LGPL-3.0-only",
        "CC-BY-4.0",
        "CC-BY-3.0",
        "CC-BY-NC-4.0",
        "CC-BY-ND-4.0",
        "CC-BY-SA-4.0",
        "SSPL-1.0",
        "BUSL-1.1",
        "Elastic-2.0",
        "Apache-2.0 WITH Commons-Clause",
        "OpenRAIL",
        "llama3.2",
        "gemma-terms",
        "nvidia-open-model",
        "Proprietary",
        "Custom-Restrictive-1.0",
        "UNKNOWN",
        "UNLICENSED",
        "",
    ],
)
def test_denied_license_families_fail_for_code_and_assets(denied: str) -> None:
    assert cl.evaluate_license(denied, allow_asset_licenses=False).allowed is False
    assert cl.evaluate_license(denied, allow_asset_licenses=True).allowed is False


def test_missing_license_fails() -> None:
    assert cl.evaluate_license(None).allowed is False
    assert cl.evaluate_license("   ").allowed is False


def test_spdx_expressions_or_and_with_and_parens() -> None:
    assert cl.evaluate_license("MIT OR GPL-3.0-only").allowed is True
    assert cl.evaluate_license("GPL-3.0-only OR AGPL-3.0-only").allowed is False
    assert cl.evaluate_license("MIT AND Apache-2.0").allowed is True
    assert cl.evaluate_license("MIT AND GPL-3.0-only").allowed is False
    assert cl.evaluate_license("(MIT OR GPL-3.0-only) AND BSD-2-Clause").allowed is True
    assert cl.evaluate_license("(CC-BY-4.0 OR GPL-3.0-only) AND MIT").allowed is False
    assert cl.evaluate_license("Apache-2.0 WITH LLVM-exception").allowed is True
    assert cl.evaluate_license("GPL-2.0-only WITH Classpath-exception-2.0").allowed is False
    assert cl.evaluate_license("MIT WITH Unknown-Custom-Exception").allowed is False


def test_lgpl_allowed_only_when_unmodified_true(tmp_path: Path) -> None:
    # Direct evaluation
    assert cl.evaluate_license("LGPL-3.0-only", unmodified=False).allowed is False
    assert cl.evaluate_license("LGPL-3.0-only", unmodified=True).allowed is True
    assert cl.evaluate_license("LGPL-2.1-or-later", unmodified=True).allowed is True
    # GPL/AGPL stay denied even with unmodified=True
    assert cl.evaluate_license("GPL-3.0-only", unmodified=True).allowed is False
    assert cl.evaluate_license("AGPL-3.0-only", unmodified=True).allowed is False

    # Allowlist loader enforces unmodified=true for LGPL
    bad_lgpl = tmp_path / "bad_lgpl.json"
    bad_lgpl.write_text(
        json.dumps({"python_packages": {"paramiko": {"license": "LGPL-2.1-or-later", "reason": "SSH"}}}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="unmodified=true"):
        cl.load_allowlist(bad_lgpl)

    good_lgpl = tmp_path / "good_lgpl.json"
    good_lgpl.write_text(
        json.dumps(
            {"python_packages": {"paramiko": {"license": "LGPL-2.1-or-later", "unmodified": True, "reason": "SSH"}}}
        ),
        encoding="utf-8",
    )
    loaded = cl.load_allowlist(good_lgpl)
    assert loaded["python_packages"]["paramiko"]["unmodified"] is True


def test_allowlist_requires_reason_and_blocks_gpl_and_denied_packages(tmp_path: Path) -> None:
    no_reason = tmp_path / "no_reason.json"
    no_reason.write_text(json.dumps({"python_packages": {"foo": {"license": "MIT", "reason": ""}}}), encoding="utf-8")
    with pytest.raises(ValueError, match="reason"):
        cl.load_allowlist(no_reason)

    blanket_gpl = tmp_path / "blanket_gpl.json"
    blanket_gpl.write_text(
        json.dumps({"python_packages": {"foo": {"license": "GPL-3.0-only", "reason": "want it"}}}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="disallowed license"):
        cl.load_allowlist(blanket_gpl)

    denied_pkg = tmp_path / "denied_pkg.json"
    denied_pkg.write_text(
        json.dumps({"python_packages": {"phonemizer-fork": {"license": "MIT", "reason": "override attempt"}}}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="explicitly denied"):
        cl.load_allowlist(denied_pkg)


def test_first_party_pyproject_and_npm_lockfile_checks(tmp_path: Path) -> None:
    policy = cl.load_policy()
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "root"\nlicense = "Apache-2.0"\n', encoding="utf-8")
    bad_pkg = tmp_path / "packages" / "jaeger-bad"
    bad_pkg.mkdir(parents=True)
    (bad_pkg / "pyproject.toml").write_text('[project]\nname = "jaeger-bad"\nlicense = "MIT"\n', encoding="utf-8")
    assert len(cl.check_first_party_pyprojects(tmp_path)) == 1

    lock = {
        "packages": {
            "": {"name": "app"},
            "node_modules/good": {"version": "1.0.0", "license": "MIT"},
            "node_modules/bad-ccby": {"version": "2.0.0", "license": "CC-BY-4.0"},
            "node_modules/no-lic": {"version": "0.1.0"},
        }
    }
    (tmp_path / "package-lock.json").write_text(json.dumps(lock), encoding="utf-8")
    allow = {"vendored_packages": {}, "python_packages": {}, "npm_packages": {}}
    scanned, findings = cl.check_npm_lockfiles(tmp_path, allow, policy)
    assert scanned == 3
    assert {f.category for f in findings} == {"cc_by_denied", "proprietary_or_unknown"}


def test_plugin_catalog_shares_license_policy() -> None:
    from jaeger_skills import plugin_catalog as pc

    policy = cl.load_policy()
    assert set(pc.ALLOWED_LICENSES.values()) == set(policy["code_map"].values())
    assert pc.check_plugin_license("CC-BY-4.0").allowed is False
    assert pc.check_plugin_license("LGPL-3.0-only").allowed is False
    assert pc.check_plugin_license("SSPL-1.0").allowed is False
    assert pc.check_plugin_license("llama3.2").allowed is False
    assert pc.check_plugin_license("Apache-2.0 WITH LLVM-exception").allowed is True
    assert pc.check_plugin_license("(MIT OR GPL-3.0-only) AND BSD-2-Clause").allowed is True


def test_repo_manifests_and_npm_lockfiles_pass() -> None:
    rc = cl.main(["--repo-root", str(cl.REPO_ROOT), "--allowlist", str(cl.DEFAULT_ALLOWLIST)])
    assert rc == 0
