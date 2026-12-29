"""Unified multimodal voice+vision turn attachment & pan/tilt spatial room landmark map.

Extracted from `runtime.py` as part of the JaegerAI Product-Engineering Refactor
(Owns: hot-frame attachment from SharedCameraHub into live voice/visual turns +
 persistent pan/tilt room landmark memory;
 Must Not Own: camera capture processes, gimbal actuation, or LLM provider I/O).
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
import re
import threading
import time
from typing import Any
import logging

logger = logging.getLogger(__name__)

_VISUAL_PROMPT_RE = re.compile(
    r"\b(?:what\s+do\s+you\s+see|see\s+right\s+now|look\s+at|on\s+my\s+desk|in\s+the\s+room|"
    r"who\s+is\s+here|holding|wearing|behind\s+me|what\s+is\s+this|what'?s\s+that|can\s+you\s+see)\b",
    re.IGNORECASE,
)


def should_attach_hot_vision_frame(prompt: str, *, voice_mode: bool = False) -> bool:
    """Return True when a hot camera frame should be fused directly into the conversational turn."""
    if voice_mode:
        return True
    return bool(_VISUAL_PROMPT_RE.search(prompt or ""))


def attach_hot_vision_frame(
    runtime: Any,
    *,
    prompt: str,
    images: list[str] | None,
    voice_mode: bool = False,
    max_age_s: float = 2.5,
) -> tuple[list[str], bool, str]:
    """Attach the latest hot SharedCameraHub JPEG frame into the turn with 0 ms camera re-init.

    Strictly fail-closed: returns untouched images when E-Stop is active, Droid is sleeping,
    privacy_off is set, or explicit images were already supplied.
    """
    existing = list(images or [])
    if existing:
        return existing, False, "caller_images_present"
    if not should_attach_hot_vision_frame(prompt, voice_mode=voice_mode):
        return existing, False, "not_visual_or_voice"

    estop = getattr(runtime, "estop_latch", None)
    if estop is not None and getattr(estop, "engaged", False):
        return existing, False, "estop_engaged"

    droid = getattr(runtime, "droid", None)
    if droid is not None:
        try:
            obs = droid.observe()
            if obs.get("sleeping") or obs.get("estop_latched") or obs.get("privacy_off"):
                return existing, False, "droid_sleeping_or_privacy_off"
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)

    raw_jpeg: bytes | None = None
    hub = getattr(runtime, "camera_hub", None)
    if hub is not None and hasattr(hub, "latest_frame"):
        try:
            frame = hub.latest_frame(max_age_s=max_age_s)
            if frame is not None and getattr(frame, "raw_bytes", None):
                raw_jpeg = bytes(frame.raw_bytes)
        except Exception:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            raw_jpeg = None

    if raw_jpeg is None and droid is not None and hasattr(droid, "shared_camera_sample"):
        try:
            sample = droid.shared_camera_sample(max_age_s=max_age_s)
            if sample is not None and sample[0]:
                raw_jpeg = bytes(sample[0])
        except Exception:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            raw_jpeg = None

    if not raw_jpeg:
        return existing, False, "no_hot_frame"

    encoded = base64.b64encode(raw_jpeg).decode("ascii")
    return [encoded], True, "attached_hot_frame"


class PanTiltLandmarkMap:
    """Persistent pan/tilt-indexed spatial room memory (e.g. pan -45 deg = desk, -85 deg = stairs)."""

    def __init__(self, path: Path, *, bucket_deg: float = 15.0) -> None:
        self._path = Path(path)
        self._bucket_deg = max(5.0, float(bucket_deg))
        self._lock = threading.Lock()
        self._landmarks: dict[str, dict[str, Any]] = {}
        self._load()

    def _bucket_key(self, pan_deg: float, tilt_deg: float) -> str:
        b = self._bucket_deg
        p = int(round(float(pan_deg) / b) * b)
        t = int(round(float(tilt_deg) / b) * b)
        return f"pan:{p:+d},tilt:{t:+d}"

    def _load(self) -> None:
        if not self._path.is_file():
            return
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self._landmarks = {str(k): dict(v) for k, v in data.items() if isinstance(v, dict)}
        except Exception:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            self._landmarks = {}

    def _save_locked(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._landmarks, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(self._path)

    def record_landmark(
        self,
        *,
        pan_deg: float,
        tilt_deg: float,
        description: str,
        objects: list[str] | None = None,
    ) -> dict[str, Any]:
        clean_desc = str(description or "").strip()[:300]
        if not clean_desc:
            raise ValueError("Landmark description is required")
        key = self._bucket_key(pan_deg, tilt_deg)
        entry = {
            "sector": key,
            "pan_deg": round(float(pan_deg), 1),
            "tilt_deg": round(float(tilt_deg), 1),
            "description": clean_desc,
            "objects": [str(o).strip() for o in (objects or []) if str(o).strip()][:12],
            "updated_at": round(time.time(), 3),
        }
        with self._lock:
            self._landmarks[key] = entry
            self._save_locked()
        return dict(entry)

    def lookup_sector(self, *, pan_deg: float, tilt_deg: float) -> dict[str, Any] | None:
        key = self._bucket_key(pan_deg, tilt_deg)
        with self._lock:
            row = self._landmarks.get(key)
            return dict(row) if row is not None else None

    def summarize_room(self, *, limit: int = 8) -> str:
        with self._lock:
            rows = sorted(
                self._landmarks.values(),
                key=lambda r: float(r.get("updated_at") or 0.0),
                reverse=True,
            )[: max(1, int(limit))]
        if not rows:
            return ""
        parts = [
            f"- pan {r['pan_deg']:+.0f}°, tilt {r['tilt_deg']:+.0f}°: {r['description']}"
            for r in rows
        ]
        return "Known room landmarks (by gimbal angle):\n" + "\n".join(parts)

    def all_landmarks(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(v) for v in self._landmarks.values()]


__all__ = [
    "PanTiltLandmarkMap",
    "attach_hot_vision_frame",
    "should_attach_hot_vision_frame",
]
