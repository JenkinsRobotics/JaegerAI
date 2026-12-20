"""Guarded macOS helpers for Windows App RDP and agent gaming targets (Steam / Project Zomboid)."""

from __future__ import annotations

import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .computer_guard import DEFAULT_DENY_APPS

ALLOWED_AUTOMATION_APPS: dict[str, Path] = {
    "windows_app": Path("/Applications/Windows App.app"),
    "insta360_studio": Path("/Applications/Insta360 Studio.app"),
    "steam": Path("/Applications/Steam.app"),
    "project_zomboid": Path.home() / "Applications" / "Project Zomboid.app",
    "xcode": Path("/Applications/Xcode.app"),
}


@dataclass(frozen=True)
class AppTargetStatus:
    key: str
    path: str
    installed: bool
    guard_allowed: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def list_automation_targets() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for key, app_path in sorted(ALLOWED_AUTOMATION_APPS.items()):
        app_name = app_path.stem.lower()
        rows.append(
            AppTargetStatus(
                key=key,
                path=str(app_path),
                installed=app_path.exists(),
                guard_allowed=app_name not in DEFAULT_DENY_APPS,
            ).to_dict()
        )
    return rows


def launch_allowed_target(key: str, *, dry_run: bool = False) -> dict[str, Any]:
    app_path = ALLOWED_AUTOMATION_APPS.get(key)
    if app_path is None:
        return {"ok": False, "error": f"Unknown automation target: '{key}'"}
    if app_path.stem.lower() in DEFAULT_DENY_APPS:
        return {"ok": False, "error": f"Blocked by computer_guard: '{app_path.stem}'"}
    if not app_path.exists():
        return {"ok": False, "error": f"App not installed: {app_path}"}
    argv = ["open", "-a", str(app_path)]
    if dry_run:
        return {"ok": True, "dry_run": True, "argv": argv}
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=10.0)
    return {"ok": proc.returncode == 0, "argv": argv, "stderr": proc.stderr.strip()}
