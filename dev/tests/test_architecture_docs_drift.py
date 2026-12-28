"""Architecture documentation must match declared sibling dependencies and exports."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check_architecture_docs_drift.py"


def _load():
    spec = importlib.util.spec_from_file_location("check_architecture_docs_drift", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_all_forty_packages_have_readme() -> None:
    drift = _load()
    packages = drift.package_dirs()
    assert len(packages) == 40
    missing = [pkg.name for pkg in packages if not (pkg / "README.md").is_file()]
    assert missing == []


def test_readmes_match_declared_siblings_and_export_counts() -> None:
    drift = _load()
    issues = [issue for issue in drift.collect_issues() if "Section 8" not in issue]
    assert issues == []


def test_architecture_section_8_matches_declared_siblings() -> None:
    drift = _load()
    issues = [issue for issue in drift.collect_issues() if "Section 8" in issue or "packages, found" in issue]
    assert issues == []


def test_architecture_docs_have_no_drift() -> None:
    drift = _load()
    assert drift.collect_issues() == []
