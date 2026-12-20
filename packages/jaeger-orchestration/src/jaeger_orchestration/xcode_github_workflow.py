"""Reusable Xcode app-building and GitHub PR workflow helpers for Jaeger orchestration."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class BuildWorkflowResult:
    ok: bool
    command: list[str]
    exit_code: int | None
    summary: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def build_xcode_simulator_argv(
    xcodeproj: Path,
    *,
    target: str,
    configuration: str = "Debug",
    build_root: Path = Path("/tmp/JaegerXcodeBuild"),
) -> list[str]:
    return [
        "xcodebuild",
        "-project",
        str(xcodeproj),
        "-target",
        target,
        "-configuration",
        configuration,
        "-sdk",
        "iphonesimulator",
        f"SYMROOT={build_root / 'sym'}",
        f"OBJROOT={build_root / 'obj'}",
        "CODE_SIGNING_ALLOWED=NO",
        "build",
    ]


def check_dev_toolchain() -> dict[str, Any]:
    return {
        "git": bool(shutil.which("git")),
        "gh": bool(shutil.which("gh")),
        "xcodebuild": bool(shutil.which("xcodebuild")),
        "agy": bool(shutil.which("agy") or Path("~/.gemini/bin/agy").expanduser().exists()),
        "codex": bool(shutil.which("codex")),
        "hermes": bool(shutil.which("hermes") or Path("~/.local/bin/hermes").expanduser().exists()),
    }


def run_xcode_build(xcodeproj: Path, *, target: str, dry_run: bool = False, timeout_s: float = 300.0) -> BuildWorkflowResult:
    argv = build_xcode_simulator_argv(xcodeproj, target=target)
    if dry_run:
        return BuildWorkflowResult(ok=True, command=argv, exit_code=0, summary="dry_run")
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout_s)
    tail = "\n".join((proc.stdout + "\n" + proc.stderr).splitlines()[-8:])
    return BuildWorkflowResult(ok=proc.returncode == 0, command=argv, exit_code=proc.returncode, summary=tail)
