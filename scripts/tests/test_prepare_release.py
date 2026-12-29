"""Unit tests for scripts/prepare_release.py."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from scripts import prepare_release as pr


def test_validate_release_passes_on_repo() -> None:
    report = pr.validate_release(pr.REPO_ROOT)
    assert report.ok, f"Unexpected errors: {report.errors}"
    assert report.canonical_version == report.nexus_version
    assert len(report.package_versions) >= 35
    assert report.commit_count > 0


def test_validate_release_catches_version_mismatch_and_builds_notes(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "test"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True)

    (tmp_path / "jaeger_ai").mkdir()
    (tmp_path / "jaeger_ai" / "__init__.py").write_text('__version__ = "0.2.0"\n', encoding="utf-8")
    (tmp_path / "frontend" / "nexus").mkdir(parents=True)
    (tmp_path / "frontend" / "nexus" / "package.json").write_text(json.dumps({"version": "0.1.9"}), encoding="utf-8")
    (tmp_path / "packages" / "jaeger-demo").mkdir(parents=True)
    (tmp_path / "packages" / "jaeger-demo" / "pyproject.toml").write_text(
        '[project]\nname = "jaeger-demo"\nversion = "0.1.0"\n', encoding="utf-8"
    )
    for doc in pr.REQUIRED_DOCS:
        (tmp_path / doc).write_text("Version 0.2.0\n", encoding="utf-8")

    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "feat(core): initial release"], cwd=tmp_path, check=True)

    bad = pr.validate_release(tmp_path)
    assert not bad.ok
    assert any("package.json" in e for e in bad.errors)

    (tmp_path / "frontend" / "nexus" / "package.json").write_text(json.dumps({"version": "0.2.0"}), encoding="utf-8")
    out_file = tmp_path / "notes.md"
    rc = pr.main(["--repo-root", str(tmp_path), "--output", str(out_file)])
    assert rc == 0
    notes = out_file.read_text(encoding="utf-8")
    assert "v0.2.0" in notes
    assert "feat(core): initial release" in notes
