"""Host peripheral discovery (UVC cameras, microphones, speakers, and droid-ptz CLI)."""

from __future__ import annotations

import json
import logging
import os
import platform
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def _resolve_droid_ptz() -> str | None:
    """Resolve the local `droid-ptz` UVC gimbal CLI if installed and executable.

    Checks explicit env override -> active JAEGER_STATE_DIR -> canonical ~/.jaeger fallback -> PATH,
    preventing silent hardware_dispatched=False when Gateway runs under an alternate state_dir.
    """
    external = os.environ.get("JAEGER_DROID_PTZ_BIN", "").strip()
    if external:
        path = Path(external).expanduser()
        return str(path) if path.is_absolute() and path.is_file() and os.access(path, os.X_OK) else None
    candidates: list[Path] = []
    env_state = (os.environ.get("JAEGER_STATE_DIR") or "").strip()
    if env_state:
        candidates.append(Path(env_state).expanduser() / "droid" / "bin" / "droid-ptz")
    canonical = Path.home() / ".jaeger" / "droid" / "bin" / "droid-ptz"
    if canonical not in candidates:
        candidates.append(canonical)
    for candidate in candidates:
        try:
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
        except OSError:
            logger.debug("Handled exception in host_droid_discovery", exc_info=True)
            continue
    return shutil.which("droid-ptz")


def _parse_system_profiler_devices(text: str, *, kind: str) -> list[dict[str, Any]]:
    devices: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        stripped = line.strip()
        if stripped in ("Camera:", "Audio:", "Devices:"):
            continue
        if stripped.endswith(":") and ":" not in stripped[:-1] and indent in (4, 8):
            if current is not None:
                devices.append(current)
            name = stripped[:-1].strip()
            low = name.lower()
            is_gimbal = any(k in low for k in ("insta360 link", "obsbot", "ptz", "gimbal"))
            current = {"name": name, "kind": kind, "gimbal_capable": is_gimbal, "properties": {}}
        elif current is not None and ":" in stripped:
            k, v = stripped.split(":", 1)
            current["properties"][k.strip()] = v.strip()
            if "vendorid_11802" in v.lower():
                current["gimbal_capable"] = True
                current["gimbal_driver"] = "insta360_link_uvc_xu"
    if current is not None:
        devices.append(current)
    return devices


def discover_host_peripherals(*, probe_system: bool = True) -> dict[str, Any]:
    """Discover connected host cameras, motorized gimbals, microphones, and speakers."""
    cameras: list[dict[str, Any]] = []
    audio_inputs: list[dict[str, Any]] = []
    audio_outputs: list[dict[str, Any]] = []

    if probe_system and platform.system() == "Darwin" and shutil.which("system_profiler"):
        try:
            cam_out = subprocess.run(
                ["system_profiler", "SPCameraDataType"],
                capture_output=True,
                text=True,
                timeout=4.0,
                check=False,
            ).stdout
            cameras = _parse_system_profiler_devices(cam_out, kind="camera")
        except Exception:  # noqa: BLE001
            logger.debug("Handled exception in host_droid_discovery", exc_info=True)
            cameras = []
        try:
            aud_out = subprocess.run(
                ["system_profiler", "SPAudioDataType"],
                capture_output=True,
                text=True,
                timeout=4.0,
                check=False,
            ).stdout
            for dev in _parse_system_profiler_devices(aud_out, kind="audio"):
                props = dev.get("properties") or {}
                if props.get("Input Channels"):
                    audio_inputs.append(dev)
                if props.get("Output Channels"):
                    audio_outputs.append(dev)
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)

    gimbal = next((c for c in cameras if c.get("gimbal_capable")), None)
    return {
        "platform": platform.system(),
        "cameras": cameras,
        "gimbal_camera": gimbal,
        "microphones": audio_inputs,
        "speakers": audio_outputs,
        "tools": {
            "droid_ptz": bool(_resolve_droid_ptz()),
            "ffmpeg": bool(shutil.which("ffmpeg")),
            "linkctl": bool(shutil.which("linkctl")),
            "uvc_util": bool(shutil.which("uvc-util")),
        },
        "probed_at": time.time(),
    }


