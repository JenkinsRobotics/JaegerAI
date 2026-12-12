"""Cross-platform installability & OS portability checks (Windows, macOS, Linux)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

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


@pytest.mark.skipif(not Path("/bin/sh").is_file(), reason="POSIX shell required")
def test_generated_droid_ptz_shell_syntax() -> None:
    # bash -n on the installer treats the generated shell script as literal text.
    setup = (REPO_ROOT / "scripts/setup.sh").read_text(encoding="utf-8")
    _, marker, rest = setup.partition('cat > "${droid_bin}/droid-ptz" <<\'SHIM\'')
    assert marker
    shim, end, _ = rest.partition("\n")[2].partition("\nSHIM\n")
    assert end and shim.startswith("#!/bin/sh\n")
    parsed = subprocess.run(["/bin/sh", "-n"], input=shim, text=True, capture_output=True, check=False)
    assert parsed.returncode == 0, parsed.stderr
    assert 'awk "BEGIN' not in shim
