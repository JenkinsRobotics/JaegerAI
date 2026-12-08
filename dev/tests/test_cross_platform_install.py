"""Cross-platform installability & OS portability checks (Windows, macOS, Linux)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_cross_platform_installers_and_launchers_exist() -> None:
    for rel in ("install.sh", "install.ps1", "jaeger", "jaeger.cmd", "scripts/setup.py", "scripts/install-core.py"):
        p = REPO_ROOT / rel
        assert p.is_file(), f"Missing cross-platform installer/launcher: {rel}"


def test_setup_py_dry_run_all_profiles() -> None:
    for profile in ("core", "business", "companion", "droid", "full"):
        proc = subprocess.run(
            [sys.executable, "-B", str(REPO_ROOT / "scripts" / "setup.py"), "--profile", profile, "--dry-run"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=True,
        )
        assert f"Profile: {profile}" in proc.stdout
        assert "jaeger-gateway" in proc.stdout
        assert "jaeger-tools" in proc.stdout


def test_windows_launcher_uses_external_venv_and_no_bytecode() -> None:
    cmd_text = (REPO_ROOT / "jaeger.cmd").read_text(encoding="utf-8")
    assert r"Scripts\python.exe" in cmd_text
    assert "PYTHONDONTWRITEBYTECODE=1" in cmd_text
    assert ".cache\\jaeger\\pycache" in cmd_text

    ps1_text = (REPO_ROOT / "install.ps1").read_text(encoding="utf-8")
    assert "scripts\\setup.py" in ps1_text
    assert "--profile" in ps1_text
