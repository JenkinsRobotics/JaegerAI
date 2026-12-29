"""Tests for macOS Developer ID release pipeline and macos_app.py Info.plist / signing options."""

from __future__ import annotations

import os
import plistlib
import subprocess
from pathlib import Path

import pytest

from jaeger_ai import macos_app

ROOT = Path(__file__).resolve().parents[2]
RELEASE_SCRIPT = ROOT / "dev" / "scripts" / "macos_release.sh"
DEV_ID_FP = "1111111111111111111111111111111111111111"
LOCAL_FP = "2222222222222222222222222222222222222222"


def test_detect_developer_id_identity_found(monkeypatch: pytest.MonkeyPatch) -> None:
    sample = (
        f'  1) {LOCAL_FP} "JenkinsRobotics Development"\n'
        f'  2) {DEV_ID_FP} "Developer ID Application: Jenkins Robotics (TEAM12345)"\n'
        "     2 valid identities found\n"
    )
    monkeypatch.setattr(macos_app.sys, "platform", "darwin")
    monkeypatch.setattr(
        macos_app.subprocess,
        "run",
        lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 0, stdout=sample, stderr=""),
    )
    found = macos_app.detect_developer_id_identity()
    assert found == (DEV_ID_FP, "Developer ID Application: Jenkins Robotics (TEAM12345)")


def test_detect_developer_id_identity_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    sample = f'  1) {LOCAL_FP} "JenkinsRobotics Development"\n     1 valid identities found\n'
    monkeypatch.setattr(macos_app.sys, "platform", "darwin")
    monkeypatch.setattr(
        macos_app.subprocess,
        "run",
        lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 0, stdout=sample, stderr=""),
    )
    assert macos_app.detect_developer_id_identity() is None


def test_build_app_injects_appcast_keys_and_timestamp(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    recorded_cmds: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        cmd_list = list(cmd)
        recorded_cmds.append(cmd_list)
        if cmd_list[:2] == ["xcrun", "swiftc"]:
            out_idx = cmd_list.index("-o") + 1
            Path(cmd_list[out_idx]).write_bytes(b"fake-macho")
        return subprocess.CompletedProcess(cmd_list, 0, stdout="", stderr="")

    monkeypatch.setenv("JAEGER_MACOS_SIGN_IDENTITY", DEV_ID_FP)
    monkeypatch.setattr(macos_app.subprocess, "run", fake_run)

    app = macos_app.build_app(
        "http://127.0.0.1:33418/",
        tmp_path,
        feed_url="https://updates.example.invalid/appcast.xml",
        public_ed_key="dGVzdC1wdWJsaWMta2V5",
        timestamp=True,
    )

    info = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
    assert info["SUFeedURL"] == "https://updates.example.invalid/appcast.xml"
    assert info["SUPublicEDKey"] == "dGVzdC1wdWJsaWMta2V5"

    codesign_cmds = [c for c in recorded_cmds if c[0] == "/usr/bin/codesign" and "--sign" in c]
    assert len(codesign_cmds) == 1
    assert "--options" in codesign_cmds[0]
    assert "runtime" in codesign_cmds[0]
    assert "--timestamp" in codesign_cmds[0]
    assert "--entitlements" in codesign_cmds[0]


def test_release_script_syntax_valid() -> None:
    assert RELEASE_SCRIPT.is_file()
    assert os.access(RELEASE_SCRIPT, os.X_OK)
    proc = subprocess.run(["bash", "-n", str(RELEASE_SCRIPT)], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr

