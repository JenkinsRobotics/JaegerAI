"""Automated 360-degree YouTube production pipeline for Apple Silicon Mac Studio.

Coordinates:
1. Raw Insta360 (.insv) intake discovery + disk-space guard check.
2. Stitched MP4/ProRes post-processing via Apple Silicon hardware ffmpeg (h264/hevc_videotoolbox).
3. Stage metadata & review manifest before owner-approved YouTube upload.
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class VideoIntakeSummary:
    intake_dir: str
    insv_files: list[str]
    stitched_mp4_files: list[str]
    ffmpeg_available: bool
    insta360_studio_installed: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def scan_360_intake(intake_dir: Path) -> VideoIntakeSummary:
    target = intake_dir.expanduser()
    insv: list[str] = []
    mp4: list[str] = []
    if target.is_dir():
        insv = sorted(str(p) for p in target.rglob("*.insv"))
        mp4 = sorted(str(p) for p in target.rglob("*.mp4"))
    return VideoIntakeSummary(
        intake_dir=str(target),
        insv_files=insv,
        stitched_mp4_files=mp4,
        ffmpeg_available=bool(shutil.which("ffmpeg")),
        insta360_studio_installed=Path("/Applications/Insta360 Studio.app").exists(),
    )


def build_videotoolbox_transcode_argv(
    input_mp4: Path,
    output_mp4: Path,
    *,
    codec: str = "hevc_videotoolbox",
    bitrate: str = "35M",
    max_width: int = 3840,
) -> list[str]:
    """Build an Apple Silicon hardware-accelerated ffmpeg command for YouTube-ready exports."""
    ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
    return [
        ffmpeg_bin,
        "-y",
        "-i",
        str(input_mp4),
        "-vf",
        f"scale='min({max_width},iw)':-2",
        "-c:v",
        codec,
        "-b:v",
        bitrate,
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        str(output_mp4),
    ]


def transcode_youtube_export(
    input_mp4: Path,
    output_mp4: Path,
    *,
    dry_run: bool = False,
    timeout_s: float = 1800.0,
) -> dict[str, Any]:
    argv = build_videotoolbox_transcode_argv(input_mp4, output_mp4)
    if dry_run:
        return {"ok": True, "dry_run": True, "argv": argv}
    if not input_mp4.is_file():
        return {"ok": False, "error": f"Input file not found: {input_mp4}", "argv": argv}
    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout_s)
    return {
        "ok": proc.returncode == 0,
        "exit_code": proc.returncode,
        "output": str(output_mp4),
        "stderr": proc.stderr[-1000:],
    }
