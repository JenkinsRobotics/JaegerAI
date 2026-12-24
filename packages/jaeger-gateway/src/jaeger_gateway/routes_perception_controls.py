"""Phase 4 Local Intelligence & Perception privacy/hardware controls (/v1/perception/policy)."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import platform
import tempfile
from pathlib import Path
from typing import Any

from aiohttp import web

from .routes_helpers import has_owner_access

logger = logging.getLogger(__name__)

DEFAULT_PERCEPTION_POLICY: dict[str, Any] = {
    "camera_enabled": False,
    "microphone_enabled": False,
    "raw_media_local_only": True,
    "allow_cloud_media_upload": False,
    "voice_face_auth_allowed": False,  # Security invariant: never authorize sensitive actions via voice/face ID alone
    "rolling_buffer_seconds": 15,
    "max_heavy_resident_models": 1,
    "experimental_features": {
        "watch_along": {"enabled": False, "experimental": True},
        "continuous_perception": {"enabled": False, "experimental": True},
        "speaker_identification": {"enabled": False, "experimental": True},
        "duplex_voice": {"enabled": False, "experimental": True},
    },
}


def _detect_hardware() -> dict[str, Any]:
    total_bytes = 0
    try:
        total_bytes = int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"))
    except (AttributeError, OSError, ValueError):
        total_bytes = 0
    mem_gb = round(total_bytes / (1024 ** 3), 1) if total_bytes else None
    return {
        "platform": platform.system(),
        "machine": platform.machine(),
        "memory_gb": mem_gb,
        "recommended_local_models": [
            {"id": "omlx:auto", "role": "perception_lightweight", "size_gb": 4.8},
            {"id": "LFM3-Omni-2B-MLX-4bit", "role": "audio_video_lightweight", "size_gb": 2.0},
        ],
        "max_heavy_resident_models": 1,
    }


def _load_policy(path: Path) -> dict[str, Any]:
    merged = json.loads(json.dumps(DEFAULT_PERCEPTION_POLICY))
    if path.is_file():
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                for key in ("camera_enabled", "microphone_enabled", "raw_media_local_only", "allow_cloud_media_upload"):
                    if key in saved:
                        merged[key] = saved[key] is True
                if "rolling_buffer_seconds" in saved:
                    merged["rolling_buffer_seconds"] = max(5, min(int(saved["rolling_buffer_seconds"]), 30))
                exp = saved.get("experimental_features")
                if isinstance(exp, dict):
                    for name, cfg in merged["experimental_features"].items():
                        if isinstance(exp.get(name), dict) and "enabled" in exp[name]:
                            cfg["enabled"] = bool(exp[name]["enabled"])
        except (OSError, ValueError, json.JSONDecodeError):
            logger.debug("Could not read perception policy at %s", path, exc_info=True)
    merged["voice_face_auth_allowed"] = False
    return merged


def _save_policy(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as fp:
        json.dump(data, fp)
    os.replace(fp.name, path)


POLICY_PATH = web.AppKey("perception_policy_path", Path)


def _policy_key_for_device(device: str) -> str:
    norm = str(device or "").strip().lower()
    if norm in ("mic", "microphone"):
        return "microphone_enabled"
    return f"{norm}_enabled"


def policy_capture_enabled(state_dir: Path | str | None, device: str) -> bool:
    """Fail-closed check against ``<state_dir>/perception_policy.json`` for runtime/tool paths."""
    if state_dir is None:
        return False
    policy_path = Path(state_dir) / "perception_policy.json"
    return _load_policy(policy_path).get(_policy_key_for_device(device)) is True


def capture_enabled(request: web.Request, device: str) -> bool:
    path = request.app.get(POLICY_PATH)
    return path is None or _load_policy(path).get(_policy_key_for_device(device)) is True


def register_perception_control_routes(app: web.Application, *, state_dir: Path, vision=None, voice=None) -> None:
    policy_path = state_dir / "perception_policy.json"

    app[POLICY_PATH] = policy_path

    async def perception_get(request: web.Request) -> web.Response:
        pol = await asyncio.to_thread(_load_policy, policy_path)
        hw = await asyncio.to_thread(_detect_hardware)
        return web.json_response({"ok": True, "policy": pol, "hardware": hw})

    async def perception_put(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        if not isinstance(body, dict):
            return web.json_response({"ok": False, "error": "JSON object required."}, status=400)
        cur = await asyncio.to_thread(_load_policy, policy_path)
        before = dict(cur)
        for key in ("camera_enabled", "microphone_enabled", "raw_media_local_only", "allow_cloud_media_upload"):
            if key in body:
                if type(body[key]) is not bool:
                    raise web.HTTPBadRequest(text="Use a boolean permission value.")
                cur[key] = body[key]
        if "rolling_buffer_seconds" in body:
            cur["rolling_buffer_seconds"] = max(5, min(int(body["rolling_buffer_seconds"]), 30))
        if isinstance(body.get("experimental_features"), dict):
            for name, cfg in cur["experimental_features"].items():
                incoming = body["experimental_features"].get(name)
                if isinstance(incoming, dict) and "enabled" in incoming:
                    cfg["enabled"] = bool(incoming["enabled"])
                elif isinstance(incoming, bool):
                    cfg["enabled"] = incoming
        # Hard security invariant: biometrics never authorize sensitive actions
        cur["voice_face_auth_allowed"] = False
        if cur["raw_media_local_only"] or not cur["allow_cloud_media_upload"]:
            cur.update(raw_media_local_only=True, allow_cloud_media_upload=False)
        await asyncio.to_thread(_save_policy, policy_path, cur)
        if before["camera_enabled"] and not cur["camera_enabled"] and vision:
            await asyncio.to_thread(vision["stop"], reason="permission_revoked")
        if before["microphone_enabled"] and not cur["microphone_enabled"] and voice:
            await asyncio.to_thread(voice.stop, reason="permission_revoked")
        return web.json_response({"ok": True, "policy": cur})

    app.router.add_get("/v1/perception/policy", perception_get)
    app.router.add_put("/v1/perception/policy", perception_put)
