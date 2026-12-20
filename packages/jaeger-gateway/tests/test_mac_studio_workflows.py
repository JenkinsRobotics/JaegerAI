"""Unit tests for Phase 4 Mac Studio workflows (360 YouTube, Xcode/GitHub, Windows RDP & gaming)."""

from __future__ import annotations

from pathlib import Path

from jaeger_macos.windows_rdp_gaming import launch_allowed_target, list_automation_targets
from jaeger_orchestration.xcode_github_workflow import build_xcode_simulator_argv, check_dev_toolchain
from jaeger_youtube.insta360_pipeline import (
    build_videotoolbox_transcode_argv,
    scan_360_intake,
    transcode_youtube_export,
)


def test_insta360_intake_and_videotoolbox_command(tmp_path: Path) -> None:
    raw = tmp_path / "VID_20261219_001.insv"
    stitched = tmp_path / "stitched.mp4"
    raw.write_bytes(b"fake")
    stitched.write_bytes(b"fake")

    summary = scan_360_intake(tmp_path)
    assert str(raw) in summary.insv_files
    assert str(stitched) in summary.stitched_mp4_files

    out = tmp_path / "out.mp4"
    argv = build_videotoolbox_transcode_argv(stitched, out)
    assert "hevc_videotoolbox" in argv
    assert str(out) == argv[-1]

    dry = transcode_youtube_export(stitched, out, dry_run=True)
    assert dry["ok"] is True and dry["dry_run"] is True


def test_xcode_github_workflow_and_toolchain(tmp_path: Path) -> None:
    tc = check_dev_toolchain()
    assert tc["git"] is True
    argv = build_xcode_simulator_argv(tmp_path / "App.xcodeproj", target="App")
    assert argv[0] == "xcodebuild"
    assert "CODE_SIGNING_ALLOWED=NO" in argv


def test_windows_rdp_and_gaming_targets_guard() -> None:
    targets = list_automation_targets()
    keys = {t["key"] for t in targets}
    assert {"windows_app", "insta360_studio", "steam", "project_zomboid", "xcode"} <= keys
    assert all(t["guard_allowed"] is True for t in targets)

    bad = launch_allowed_target("keychain_access", dry_run=True)
    assert bad["ok"] is False
