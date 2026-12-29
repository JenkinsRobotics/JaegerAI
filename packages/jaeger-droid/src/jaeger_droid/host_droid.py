"""Droid Mode: connected host gimbal camera, microphone, and speakers (`EmbodimentPort`).

Connects Jaeger's singular intelligence to the physical peripherals attached to
its host computer (e.g. Insta360 Link 2 motorized UVC gimbal camera + mic +
Logi/Mac speakers) using the exact same ``jaeger_contracts.EmbodimentPort``
contract shared by Minecraft and the physical JP01 droid.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import platform
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Mapping

from .reflex import DroidReflexController
import logging

logger = logging.getLogger(__name__)

PARK_PAN_DEG: float = 0.0
PARK_TILT_DEG: float = -85.0
UVC_ARCSEC_PER_DEG: int = 3600


from .host_droid_actions import HostDroidActionsMixin
from .host_droid_discovery import (
    _parse_system_profiler_devices,
    _resolve_droid_ptz,
    discover_host_peripherals,
)


class HostDroidEmbodiment(HostDroidActionsMixin):
    """Droid Mode body adapter bridging host gimbal camera, mic, and speakers to EmbodimentPort."""

    name = "host_droid"
    PARK_PAN_DEG: float = PARK_PAN_DEG
    PARK_TILT_DEG: float = PARK_TILT_DEG

    def __init__(
        self,
        *,
        vision_buffer: Any = None,
        world_model: Any = None,
        probe_on_init: bool = False,
        on_reflex_event: Callable[[str, Mapping[str, Any]], None] | None = None,
        is_busy: Callable[[], bool] | None = None,
        auto_park_enabled: bool = True,
        idle_park_s: float = 1800.0,
        camera_stream_factory: Callable[[], Any] | None = None,
        people_registry: Any = None,
        estop_latch: Any = None,
        device_id: str = "primary_camera",
        camera_input: str = "0",
        motion_enabled: bool = True,
        require_explicit_arm: bool = False,
        auto_tracking_disabled: bool = True,
        park_pan_deg: float = PARK_PAN_DEG,
        park_tilt_deg: float = PARK_TILT_DEG,
    ) -> None:
        self._lock = threading.RLock()
        self._vision = vision_buffer
        self._world = world_model
        self._people_registry = people_registry
        self._estop_latch = estop_latch
        self._device_id = str(device_id or "primary_camera")
        self._camera_input = str(camera_input or "0")
        self._motion_enabled = bool(motion_enabled)
        self._require_explicit_arm = bool(require_explicit_arm)
        self._auto_tracking_disabled = bool(auto_tracking_disabled)
        self.PARK_PAN_DEG = float(park_pan_deg)
        self.PARK_TILT_DEG = float(park_tilt_deg)
        self._boot_id = (
            getattr(estop_latch, "boot_id", None)
            or f"boot_{int(time.time() * 1000) & 0xFFFFFFFF:08x}"
        )
        self._local_arm_epoch = 0 if require_explicit_arm else 1
        self._local_armed = not require_explicit_arm
        self._privacy_off = False
        self._last_wake_at: float = 0.0
        self._latest_detections: dict[str, Any] = {
            "ts": 0.0,
            "frame_size": [0, 0],
            "object_detector_ready": False,
            "faces": [],
            "objects": [],
            "semantic_ts": 0.0,
            "semantic_scene": "",
            "semantic_objects": [],
        }
        self._overlay_singleton: Any = None
        self._estop_latched = bool(getattr(estop_latch, "engaged", False))
        self._estop_reason = (
            str(estop_latch.status().get("reason") or "")
            if estop_latch is not None and getattr(estop_latch, "engaged", False)
            else ""
        )
        self._paused = self._estop_latched
        self._sleeping = False
        self._active_stream_proc: asyncio.subprocess.Process | None = None
        self._camera_stream_factory = camera_stream_factory
        self._shared_camera: Any = None
        self._pose = {"pan_deg": 0.0, "tilt_deg": 0.0, "zoom": 1.0, "tracking": False}
        self._requested_pose: dict[str, Any] = dict(self._pose)
        self._dispatched_pose: dict[str, Any] | None = None
        self._confirmed_pose: dict[str, Any] | None = None
        self._scanning = False
        self._last_dispatched_zoom = 1.0
        self._scan_stop = threading.Event()
        self._scan_thread: threading.Thread | None = None
        self._gesture_stop = threading.Event()
        self._gesture_thread: threading.Thread | None = None
        self._last_gesture_hw_at = 0.0
        self._last_gesture_name = ""
        self._devices = discover_host_peripherals(probe_system=probe_on_init)
        self._last_capture_at = 0.0
        self._action_count = 0
        self._last_track_move_at = 0.0
        self._track_ema_dx = 0.0
        self._track_ema_dy = 0.0
        self._track_vel_x = 0.0
        self._track_vel_y = 0.0
        self._track_last_obs_at = 0.0
        self.reflex = DroidReflexController(
            is_awake=lambda: not self._sleeping,
            is_estop=self._is_estop_engaged,
            is_busy=is_busy,
            sleep_fn=lambda: self.sleep(reason="idle_auto_park"),
            on_event=on_reflex_event,
            auto_park_enabled=auto_park_enabled,
            idle_park_s=idle_park_s,
        )
        if estop_latch is not None and hasattr(estop_latch, "register_stop"):
            estop_latch.register_stop("host_droid_stop", self._on_external_estop)
        if probe_on_init:
            self.sync_hardware_state()

    def _on_external_estop(self) -> None:
        with self._lock:
            self._scan_stop.set()
            self._gesture_stop.set()
            self._estop_latched = True
            self._local_armed = False
            self._local_arm_epoch += 1
            self._paused = True
            self._pose["tracking"] = False
            self._scanning = False
            self._kill_active_stream_locked()
            self._clear_volatile_buffers_locked()

    def _is_estop_engaged(self) -> bool:
        if self._estop_latch is not None and getattr(self._estop_latch, "engaged", False):
            return True
        return bool(self._estop_latched)

    def _estop_reason_str(self) -> str:
        if self._estop_latch is not None and getattr(self._estop_latch, "engaged", False):
            try:
                return str(self._estop_latch.status().get("reason") or self._estop_reason or "estop")
            except Exception as exc:  # noqa: BLE001
                logger.debug("_estop_reason_str: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                return self._estop_reason or "estop"
        return self._estop_reason

    @property
    def arm_epoch(self) -> int:
        if self._estop_latch is not None and hasattr(self._estop_latch, "arm_epoch"):
            return int(self._estop_latch.arm_epoch)
        return self._local_arm_epoch

    @property
    def motion_armed(self) -> bool:
        if not self._motion_enabled or self._is_estop_engaged():
            return False
        if self._estop_latch is not None and self._require_explicit_arm:
            return bool(getattr(self._estop_latch, "armed", False))
        return bool(self._local_armed)

    def _clear_volatile_buffers_locked(self) -> None:
        if self._vision is not None and hasattr(self._vision, "clear"):
            try:
                self._vision.clear()
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)
        self._latest_detections.update({"faces": [], "objects": [], "ts": 0.0})

    def sync_hardware_state(self) -> dict[str, Any] | None:
        """Read actual gimbal hardware pose and reconcile sleeping/parked state truthfully."""
        pose = self.read_gimbal_pose()
        if pose is None:
            return None
        with self._lock:
            self._pose["pan_deg"] = float(pose["pan_deg"])
            self._pose["tilt_deg"] = float(pose["tilt_deg"])
            self._pose["zoom"] = float(pose["zoom"])
            self._confirmed_pose = {
                "pan_deg": float(pose["pan_deg"]),
                "tilt_deg": float(pose["tilt_deg"]),
                "zoom": float(pose["zoom"]),
            }
            self._last_dispatched_zoom = float(pose["zoom"])
            # Physical gimbal privacy park tilts lens downward (~ -85°).
            if float(pose["tilt_deg"]) <= -75.0:
                self._sleeping = True
                self._paused = True
                self._pose["tracking"] = False
            else:
                self._sleeping = False
        return pose

    def latest_detections(self) -> dict[str, Any]:
        with self._lock:
            snap = dict(self._latest_detections)
            awake = not self._sleeping and not self._is_estop_engaged()
            stale = (time.time() - float(snap.get("ts") or 0.0)) > 2.5
        if awake and stale:
            sample = self.shared_camera_sample()
            if sample is not None and sample[0]:
                try:
                    if self._overlay_singleton is None:
                        from .person_overlay import PersonOverlay
                        self._overlay_singleton = PersonOverlay(
                            people_registry=self._people_registry,
                            on_detections=self._update_detections,
                            semantic_getter=self._semantic_snapshot,
                        )
                    self._overlay_singleton.render(sample[0])
                    with self._lock:
                        snap = dict(self._latest_detections)
                except Exception:  # noqa: BLE001
                    logger.debug("Suppressed exception", exc_info=True)
        return snap

    def _semantic_snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "semantic_ts": self._latest_detections.get("semantic_ts", 0.0),
                "semantic_scene": self._latest_detections.get("semantic_scene", ""),
                "semantic_objects": list(self._latest_detections.get("semantic_objects") or []),
            }

    def update_semantic_objects(self, *, scene: str = "", objects: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        with self._lock:
            self._latest_detections["semantic_ts"] = round(time.time(), 3)
            self._latest_detections["semantic_scene"] = str(scene or "")[:400]
            self._latest_detections["semantic_objects"] = list(objects or [])[:12]
            return dict(self._latest_detections)

    def _update_detections(self, snap: dict[str, Any]) -> None:
        with self._lock:
            self._latest_detections.update(snap)

    def _voice_enrolled(self) -> bool:
        env_state = (os.environ.get("JAEGER_STATE_DIR") or "").strip()
        state_dir = Path(env_state).expanduser() if env_state else (Path.home() / ".jaeger")
        return (state_dir / "droid-speaker.npy").is_file()

    def _step_face_tracking(self, offset: tuple[float, float] | None, *, now: float | None = None) -> bool:
        """Velocity-damped predictive pan/tilt tracking with anti-jitter deadband."""
        if offset is None:
            return False
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            if not self._pose.get("tracking") or self._sleeping or self._is_estop_engaged():
                return False
            dx, dy = float(offset[0]), float(offset[1])
            dt = max(0.05, min(1.5, ts - self._track_last_obs_at)) if self._track_last_obs_at > 0.0 else 0.35
            alpha = 0.45
            prev_dx, prev_dy = self._track_ema_dx, self._track_ema_dy
            self._track_ema_dx = alpha * dx + (1.0 - alpha) * prev_dx
            self._track_ema_dy = alpha * dy + (1.0 - alpha) * prev_dy
            if self._track_last_obs_at > 0.0:
                inst_vx = (self._track_ema_dx - prev_dx) / dt
                inst_vy = (self._track_ema_dy - prev_dy) / dt
                self._track_vel_x = 0.35 * inst_vx + 0.65 * self._track_vel_x
                self._track_vel_y = 0.35 * inst_vy + 0.65 * self._track_vel_y
            self._track_last_obs_at = ts

            if (ts - self._last_track_move_at) < 0.35:
                return False
            # Predict 140 ms ahead with damped velocity so moving speakers stay centered smoothly
            lead_s = 0.14
            pred_dx = self._track_ema_dx + self._track_vel_x * lead_s
            pred_dy = self._track_ema_dy + self._track_vel_y * lead_s
            if abs(pred_dx) < 0.08 and abs(pred_dy) < 0.08:
                return False
            pan_step = max(-8.0, min(8.0, -pred_dx * 20.0))
            tilt_step = max(-6.0, min(6.0, -pred_dy * 15.0))
            cur_pan = float(self._pose["pan_deg"])
            cur_tilt = float(self._pose["tilt_deg"])
            new_pan = max(-145.0, min(145.0, round(cur_pan + pan_step, 1)))
            new_tilt = max(-60.0, min(60.0, round(cur_tilt + tilt_step, 1)))
            # Hardware deadband prevents noisy PTZ gear micro-chatter
            if abs(new_pan - cur_pan) < 2.0 and abs(new_tilt - cur_tilt) < 2.0:
                return False
            zoom = float(self._pose["zoom"])
            self._last_track_move_at = ts
            self._pose["pan_deg"] = new_pan
            self._pose["tilt_deg"] = new_tilt
        return self._dispatch_gimbal_hw(pan=new_pan, tilt=new_tilt, zoom=zoom)

    def _kill_active_stream_locked(self) -> None:
        if self._shared_camera is not None:
            self._shared_camera.stop()
            self._shared_camera = None
        proc = self._active_stream_proc
        self._active_stream_proc = None
        if proc is not None and proc.returncode is None:
            try:
                proc.kill()
            except (ProcessLookupError, OSError) as exc:
                logger.debug("_kill_active_stream_locked: suppressed %s: %s", type(exc).__name__, exc)

    def refresh_devices(self) -> dict[str, Any]:
        found = discover_host_peripherals(probe_system=True)
        with self._lock:
            self._devices = found
        self.sync_hardware_state()
        return dict(found)

    def read_gimbal_pose(self) -> dict[str, Any] | None:
        """Query live hardware gimbal pan/tilt/zoom via `droid-ptz info` on demand."""
        ptz = _resolve_droid_ptz()
        if not ptz:
            return None
        try:
            res = subprocess.run([ptz, "info"], capture_output=True, text=True, timeout=3.0, check=False)
            if res.returncode != 0:
                return None
            raw_out = res.stdout
            raw_text = raw_out.decode("utf-8", "replace") if isinstance(raw_out, bytes) else str(raw_out or "")
            data = json.loads(raw_text)
            if not isinstance(data, dict) or not data.get("ok"):
                return None
            cur = data.get("pantilt_cur")
            pan_arcsec: int | None = None
            tilt_arcsec: int | None = None
            if isinstance(cur, (list, tuple)) and len(cur) >= 2:
                pan_arcsec, tilt_arcsec = int(cur[0]), int(cur[1])
            elif isinstance(cur, str) and "," in cur:
                parts = cur.split(",", 1)
                pan_arcsec, tilt_arcsec = int(parts[0].strip()), int(parts[1].strip())
            elif isinstance(cur, dict) and "pan" in cur and "tilt" in cur:
                pan_arcsec, tilt_arcsec = int(cur["pan"]), int(cur["tilt"])
            if pan_arcsec is None or tilt_arcsec is None:
                return None
            zoom_raw = data.get("zoom_cur")
            zoom = round(float(zoom_raw) / 100.0, 2) if zoom_raw is not None else float(self._pose["zoom"])
            return {
                "pan_deg": round(pan_arcsec / UVC_ARCSEC_PER_DEG, 2),
                "tilt_deg": round(tilt_arcsec / UVC_ARCSEC_PER_DEG, 2),
                "zoom": zoom,
                "pan_arcsec": pan_arcsec,
                "tilt_arcsec": tilt_arcsec,
                "raw": data,
            }
        except Exception as exc:  # noqa: BLE001
            logger.debug("read_gimbal_pose: suppressed %s: %s", type(exc).__name__, exc, exc_info=True)
            return None

    def observe(self) -> Mapping[str, Any]:
        with self._lock:
            estop_now = self._is_estop_engaged()
            camera_state = (
                "parked"
                if self._sleeping
                else ("streaming" if (self._active_stream_proc is not None or
                                      (self._shared_camera is not None and time.time() - self._last_capture_at < 1))
                      else "ready")
            )
            return {
                "embodiment": self.name,
                "device_id": self._device_id,
                "boot_id": self._boot_id,
                "arm_epoch": self.arm_epoch,
                "motion_enabled": self._motion_enabled,
                "motion_armed": self.motion_armed,
                "auto_tracking_disabled": self._auto_tracking_disabled,
                "privacy_off": self._privacy_off,
                "awake": not self._sleeping,
                "sleeping": self._sleeping,
                "camera": camera_state,
                "paused": self._paused,
                "estop_latched": estop_now,
                "estop_reason": self._estop_reason_str(),
                "pose": dict(self._pose),
                "requested_pose": dict(self._requested_pose),
                "dispatched_pose": dict(self._dispatched_pose) if self._dispatched_pose is not None else None,
                "confirmed_pose": dict(self._confirmed_pose) if self._confirmed_pose is not None else None,
                "scanning": self._scanning,
                "devices": dict(self._devices),
                "vision": self._vision.stats() if self._vision is not None else None,
                "voice_enrolled": self._voice_enrolled(),
                "action_count": self._action_count,
                "last_capture_at": self._last_capture_at,
                "reflex": self.reflex.status(),
            }

    def sleep(self, reason: str = "operator") -> dict[str, Any]:
        """Fail-safe privacy standby: ALWAYS stops capture/buffers; NEVER moves hardware under E-Stop."""
        with self._lock:
            self._scan_stop.set()
            self._gesture_stop.set()
            self._sleeping = True
            self._privacy_off = True
            self._paused = True
            self._pose["tracking"] = False
            self._scanning = False
            self._kill_active_stream_locked()
            self._clear_volatile_buffers_locked()
            self._action_count += 1
            estop_now = self._is_estop_engaged()
            if estop_now or not self._motion_enabled or not self.motion_armed:
                skip_reason = (
                    "estop_latched"
                    if estop_now
                    else ("motion_disabled" if not self._motion_enabled else "motion_disarmed")
                )
                return {
                    "ok": True,
                    "action": "sleep",
                    "awake": False,
                    "sleeping": True,
                    "privacy_off": True,
                    "camera": "parked",
                    "reason": reason,
                    "pose": dict(self._pose),
                    "hardware_dispatched": False,
                    "park_skipped_reason": skip_reason,
                    "command_state": "rejected" if estop_now else "accepted",
                    "boot_id": self._boot_id,
                    "arm_epoch": self.arm_epoch,
                }
            self._requested_pose = {"pan_deg": self.PARK_PAN_DEG, "tilt_deg": self.PARK_TILT_DEG, "zoom": 1.0}
            self._pose.update({"pan_deg": self.PARK_PAN_DEG, "tilt_deg": self.PARK_TILT_DEG, "zoom": 1.0})
            hw_dispatched = self._dispatch_gimbal_hw(pan=self.PARK_PAN_DEG, tilt=self.PARK_TILT_DEG, zoom=1.0)
            if hw_dispatched:
                self._dispatched_pose = dict(self._requested_pose)
            return {
                "ok": True,
                "action": "sleep",
                "awake": False,
                "sleeping": True,
                "privacy_off": True,
                "camera": "parked",
                "reason": reason,
                "pose": dict(self._pose),
                "requested_pose": dict(self._requested_pose),
                "dispatched_pose": dict(self._dispatched_pose) if hw_dispatched else None,
                "confirmed_pose": None,
                "command_state": "dispatched" if hw_dispatched else "accepted",
                "hardware_dispatched": hw_dispatched,
                "boot_id": self._boot_id,
                "arm_epoch": self.arm_epoch,
            }

    def wake(self, reason: str = "operator") -> dict[str, Any]:
        """Wake Droid capture (and center gimbal only when motion is enabled and armed). Blocked under E-Stop."""
        with self._lock:
            if self._is_estop_engaged():
                return {
                    "ok": False,
                    "error": f"estop_latched:{self._estop_reason_str()}",
                    "awake": False,
                    "sleeping": self._sleeping,
                    "command_state": "rejected",
                }
            was_sleeping = self._sleeping
            self._sleeping = False
            self._privacy_off = False
            self._paused = False
            self._action_count += 1
            self.reflex.touch(f"wake:{reason}")
            self._requested_pose = {"pan_deg": 0.0, "tilt_deg": 0.0, "zoom": 1.0}
            self._pose.update({"pan_deg": 0.0, "tilt_deg": 0.0, "zoom": 1.0})
            # Some UVC PTZ cameras require an open video stream before releasing hardware privacy park.
            if self._camera_stream_factory is not None:
                try:
                    if self._shared_camera is None:
                        self._shared_camera = self._camera_stream_factory()
                    self._shared_camera.start()
                    if was_sleeping:
                        time.sleep(0.25)
                except Exception:  # noqa: BLE001
                    logger.debug("Suppressed exception", exc_info=True)
            hw_dispatched = False
            if self._motion_enabled and self.motion_armed:
                hw_dispatched = self._dispatch_gimbal_hw(pan=0.0, tilt=0.0, zoom=1.0, reset=True)
                if hw_dispatched:
                    self._dispatched_pose = dict(self._requested_pose)
            if was_sleeping:
                self._last_wake_at = time.monotonic()
            return {
                "ok": True,
                "action": "wake",
                "awake": True,
                "sleeping": False,
                "privacy_off": False,
                "camera": "ready",
                "reason": reason,
                "pose": dict(self._pose),
                "requested_pose": dict(self._requested_pose),
                "dispatched_pose": dict(self._dispatched_pose) if hw_dispatched else None,
                "confirmed_pose": None,
                "command_state": "dispatched" if hw_dispatched else "accepted",
                "hardware_dispatched": hw_dispatched,
                "boot_id": self._boot_id,
                "arm_epoch": self.arm_epoch,
            }

    def wait_for_gimbal_settle(self, min_settle_s: float = 1.35) -> float:
        """If the camera just woke from privacy park, wait briefly for the gimbal to swing to 0 deg and focus."""
        with self._lock:
            woke_at = float(getattr(self, "_last_wake_at", 0.0) or 0.0)
        if woke_at <= 0.0:
            return 0.0
        elapsed = time.monotonic() - woke_at
        remaining = float(min_settle_s) - elapsed
        if remaining > 0.0:
            time.sleep(min(remaining, 2.0))
            return round(min(remaining, 2.0), 3)
        return 0.0

    @staticmethod
    def _run_droid_ptz(cmd: list[str]) -> bool:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=4.0, check=False)
        if res.returncode != 0:
            return False
        raw_out = res.stdout
        raw_text = raw_out.decode("utf-8", "replace").strip() if isinstance(raw_out, bytes) else str(raw_out or "").strip()
        if not raw_text:
            return True
        try:
            parsed = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            logger.debug("_run_droid_ptz: suppressed %s: %s", type(exc).__name__, exc)
            return False
        if isinstance(parsed, dict) and "ok" in parsed:
            return bool(parsed["ok"])
        return True

    def _dispatch_gimbal_hw(self, *, pan: float, tilt: float, zoom: float, reset: bool = False) -> bool:
        """Send gimbal command via `droid-ptz` (preferred) or `linkctl` fallback. Never moves under E-Stop."""
        if self._is_estop_engaged() or not self._motion_enabled or not self.motion_armed:
            return False
        ptz = _resolve_droid_ptz()
        if ptz:
            pan_arcsec = int(round(pan * UVC_ARCSEC_PER_DEG))
            tilt_arcsec = int(round(tilt * UVC_ARCSEC_PER_DEG))
            zoom_val = max(100, min(400, int(round(zoom * 100))))
            last_zoom_val = max(100, min(400, int(round(self._last_dispatched_zoom * 100))))
            need_zoom = reset or (zoom_val != last_zoom_val)
            try:
                if not self._run_droid_ptz([ptz, "abs", str(pan_arcsec), str(tilt_arcsec)]):
                    return False
                if need_zoom:
                    if not self._run_droid_ptz([ptz, "zoom", str(zoom_val)]):
                        return False
                    self._last_dispatched_zoom = zoom_val / 100.0
                return True
            except Exception as exc:  # noqa: BLE001
                logger.debug("_dispatch_gimbal_hw: suppressed %s: %s", type(exc).__name__, exc, exc_info=True)
                return False

        linkctl = shutil.which("linkctl")
        if linkctl:
            try:
                cmd = [linkctl, "reset"] if reset else [linkctl, "move", str(round(pan, 1)), str(round(tilt, 1))]
                res = subprocess.run(cmd, capture_output=True, timeout=3.0, check=False)
                return res.returncode == 0
            except Exception as exc:  # noqa: BLE001
                logger.debug("_dispatch_gimbal_hw: suppressed %s: %s", type(exc).__name__, exc, exc_info=True)
                return False
        return False

    def shared_camera_sample(self, *, after: float = 0, max_age_s: float = 0.5) -> tuple[bytes, float] | None:
        """Lazily open one producer for preview and grounded questions in the isolated prototype."""
        if self._camera_stream_factory is None:
            return None

        with self._lock:
            if self._sleeping or self._is_estop_engaged():
                return None
            cold = self._shared_camera is None
            if cold:
                self._shared_camera = self._camera_stream_factory()
            stream = self._shared_camera
            if not stream.start():
                return None
        sample = stream.latest_sample(wait_s=4.0 if cold else 2.0, after=after, max_age_s=max_age_s)
        with self._lock:
            if sample is None or self._shared_camera is not stream or self._sleeping or self._is_estop_engaged():
                return None
            raw, captured_at = sample
            if captured_at > self._last_capture_at:
                if self._vision is not None:
                    self._vision.push_frame(raw, source=f"{self._device_id}:{self._camera_input}", captured_at=captured_at)
                self._last_capture_at = captured_at
            return sample

    def close_camera(self) -> None:
        """Release capture without issuing a motor command."""
        with self._lock:
            self._kill_active_stream_locked()

    def checkpoint(self) -> Mapping[str, Any]:
        with self._lock:
            return {"ok": True, "pose": dict(self._pose), "action_count": self._action_count}

    def pause(self, reason: str = "preempted") -> Mapping[str, Any]:
        with self._lock:
            self._paused = True
            return {"ok": True, "reason": reason, "pose": dict(self._pose)}

    def estop(self, reason: str = "operator") -> Mapping[str, Any]:
        with self._lock:
            self._scan_stop.set()
            self._gesture_stop.set()
            self._estop_latched = True
            self._estop_reason = reason
            self._local_armed = False
            self._local_arm_epoch += 1
            self._paused = True
            self._pose["tracking"] = False
            self._scanning = False
            self._kill_active_stream_locked()
            self._clear_volatile_buffers_locked()
        if (
            self._estop_latch is not None
            and reason != "privacy_shutter"
            and not getattr(self._estop_latch, "engaged", False)
        ):
            self._estop_latch.engage(reason, source="operator")
        return {
            "ok": True,
            "estop_latched": True,
            "reason": reason,
            "boot_id": self._boot_id,
            "arm_epoch": self.arm_epoch,
        }

    def release_estop(self, *, source: str = "operator") -> None:
        if self._estop_latch is not None and getattr(self._estop_latch, "engaged", False):
            self._estop_latch.release(source=source)
        with self._lock:
            self._estop_latched = False
            self._estop_reason = ""
            if not self._require_explicit_arm:
                self._local_armed = True
            self._local_arm_epoch += 1

    def arm_motion(self, *, source: str = "operator") -> dict[str, Any]:
        if self._is_estop_engaged():
            return {"ok": False, "error": f"estop_latched:{self._estop_reason_str()}"}
        if self._estop_latch is not None and hasattr(self._estop_latch, "arm"):
            self._estop_latch.arm(source=source)
        with self._lock:
            self._motion_enabled = True
            self._local_armed = True
            self._local_arm_epoch += 1
            return {"ok": True, "armed": True, "boot_id": self._boot_id, "arm_epoch": self.arm_epoch}

    def disarm_motion(self, *, reason: str = "operator") -> dict[str, Any]:
        if self._estop_latch is not None and hasattr(self._estop_latch, "disarm"):
            self._estop_latch.disarm(reason=reason)
        with self._lock:
            self._local_armed = False
            self._local_arm_epoch += 1
            self._pose["tracking"] = False
            self._scan_stop.set()
            self._gesture_stop.set()
            return {"ok": True, "armed": False, "reason": reason, "boot_id": self._boot_id, "arm_epoch": self.arm_epoch}


__all__ = ["PARK_PAN_DEG", "PARK_TILT_DEG", "HostDroidEmbodiment", "discover_host_peripherals"]
