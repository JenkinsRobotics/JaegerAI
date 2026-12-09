"""Runtime config, git/version probing, device registry refresh, and shutdown cleanup helpers."""

from __future__ import annotations

import os
import subprocess
import tomllib
from pathlib import Path
from typing import Any

from jaeger_models import clear_llamacpp_scorer_cache


def _env_truthy(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes")


def probe_git_commit(workspace: Path) -> str | None:
    """Return current HEAD commit SHA of workspace if it is a git repo."""
    if not (workspace / ".git").exists():
        return None
    try:
        proc = subprocess.run(
            ["git", "-C", str(workspace), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=3.0,
            check=False,
        )
        if proc.returncode == 0:
            sha = proc.stdout.strip()
            return sha or None
    except Exception:  # noqa: BLE001
        pass
    return None


def probe_app_version(workspace: Path) -> str | None:
    """Return the booted JaegerAI release version from jaeger.toml or git tags."""
    manifest = workspace / "jaeger.toml"
    if manifest.is_file():
        try:
            data = tomllib.loads(manifest.read_text(encoding="utf-8"))
            ver = str((data.get("app") or {}).get("version") or "").strip()
            if ver:
                return ver
        except Exception:  # noqa: BLE001
            pass
    if (workspace / ".git").exists():
        try:
            proc = subprocess.run(
                ["git", "-C", str(workspace), "describe", "--tags", "--always"],
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
            if proc.returncode == 0:
                tag = proc.stdout.strip().lstrip("v")
                return tag or None
        except Exception:  # noqa: BLE001
            pass
    return None


def default_ui_dir() -> Path | None:
    cand = Path.home() / ".cache" / "jaeger" / "ui-rebuild-mainscreen" / "dist"
    return cand if cand.is_dir() else None


def refresh_device_registry(rt: Any) -> dict[str, Any]:
    raw = rt.droid.refresh_devices() if hasattr(rt.droid, "refresh_devices") else {}
    enumerated = {
        "cameras": raw.get("cameras") or [],
        "audio_inputs": raw.get("microphones") or [],
        "audio_outputs": raw.get("speakers") or [],
    }
    rt.device_registry.reconcile_host_probe(enumerated)
    return rt.device_registry.snapshot()


def close_runtime(rt: Any) -> None:
    rt._scheduler_stop.set()
    if getattr(rt, "_scheduler_thread", None) is not None:
        rt._scheduler_thread.join(timeout=3.0)
    if getattr(rt, "pty", None) is not None:
        rt.pty.close_all()
    for manager in getattr(rt, "_session_pty_managers", {}).values():
        manager.close_all()
    if getattr(rt, "mcp_oauth", None) is not None:
        rt.mcp_oauth.close()
    if getattr(rt, "browser_manager", None) is not None:
        rt.browser_manager.close()
    if getattr(rt, "sysmon", None) is not None:
        rt.sysmon.stop()
    if getattr(rt, "droid", None) is not None and getattr(rt.droid, "reflex", None) is not None:
        rt.droid.reflex.stop()
    if getattr(rt, "live_vision", None) is not None:
        rt.live_vision.stop(reason="gateway_shutdown")
        rt.droid.close_camera()
    if getattr(rt, "camera_hub", None) is not None:
        rt.camera_hub.stop(reason="gateway_shutdown")
    if getattr(rt, "headless_voice", None) is not None:
        rt.headless_voice.stop(reason="gateway_shutdown")
    if getattr(rt, "safety_supervisor", None) is not None:
        rt.safety_supervisor.stop_watchdog()
    if getattr(rt, "ros2_bridge", None) is not None:
        rt.ros2_bridge.stop()
    if getattr(rt, "spatial_world", None) is not None:
        rt.spatial_world.close()
    if getattr(rt, "minecraft", None) is not None:
        rt.minecraft.close()
    if getattr(rt, "subagents", None) is not None:
        rt.subagents.close()
    rt.mcp.close()
    rt.coordinator.close()
    try:
        clear_llamacpp_scorer_cache()
    except Exception:  # noqa: BLE001
        pass
