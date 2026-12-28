"""Camera frame capture, streaming, gesture playback, and action dispatch mixin for HostDroidEmbodiment."""

from __future__ import annotations

import asyncio
import base64
import logging
import re
import shutil
import subprocess
import threading
import time
from typing import Any, AsyncIterator, Mapping

logger = logging.getLogger(__name__)


class HostDroidActionsMixin:
    """Mixin providing camera capture/streaming, gimbal gestures, and EmbodimentPort.act()."""

    def capture_frame(self, *, device_index: str | None = None, summary: str = "", include_preview: bool = False) -> dict[str, Any]:
        """Capture a single JPEG frame into RollingFrameBuffer."""
        effective_device = str(self._camera_input if device_index is None else device_index)
        with self._lock:
            if self._is_estop_engaged():
                return {"ok": False, "error": f"estop_latched:{self._estop_reason_str()}"}
            if self._sleeping:
                return {"ok": False, "error": "droid_sleeping"}
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            return {"ok": False, "error": "ffmpeg_not_installed"}
        try:
            proc = subprocess.run(
                [
                    ffmpeg,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "avfoundation",
                    "-framerate",
                    "30",
                    "-video_size",
                    "1280x720",
                    "-i",
                    f"{effective_device}:none",
                    "-vf",
                    "select=gte(n\\,4),scale=1280:-2",
                    "-q:v",
                    "4",
                    "-frames:v",
                    "1",
                    "-f",
                    "image2pipe",
                    "-vcodec",
                    "mjpeg",
                    "pipe:1",
                ],
                capture_output=True,
                timeout=7.0,
                check=False,
            )
            raw = proc.stdout or b""
            if proc.returncode != 0 or not raw:
                err = (proc.stderr or b"").decode("utf-8", "replace").strip()[:240]
                return {"ok": False, "error": err or "camera_capture_returned_empty"}
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception in host_droid_actions", exc_info=True)
            return {"ok": False, "error": str(exc)}

        now = time.time()
        meta: dict[str, Any] = {"bytes": len(raw), "captured_at": now}
        if self._vision is not None:
            frame = self._vision.push_frame(raw, source=f"{self._device_id}:{effective_device}", summary=summary)
            meta = frame.to_metadata()
        if self._world is not None:
            self._world.record_perception(
                modality="camera",
                kind="host_droid_frame",
                payload=meta,
                salience=0.7 if meta.get("scene_changed", True) else 0.2,
            )
        with self._lock:
            self._last_capture_at = now
        result = {"ok": True, "frame": meta}
        if include_preview:
            result["preview"] = base64.b64encode(raw).decode("ascii")
        return result

    async def stream_camera(self) -> AsyncIterator[bytes]:
        """Read a continuous, bounded MJPEG feed from the host camera."""
        if self._camera_stream_factory is not None:
            from .person_overlay import PersonOverlay

            overlay = PersonOverlay(
                people_registry=self._people_registry,
                on_detections=self._update_detections,
                semantic_getter=self._semantic_snapshot,
            )
            previous = 0.0
            while sample := await asyncio.to_thread(self.shared_camera_sample, after=previous):
                raw, previous = sample
                rendered = await asyncio.to_thread(overlay.render, raw)
                if self._pose.get("tracking"):
                    await asyncio.to_thread(self._step_face_tracking, overlay.primary_face_offset())
                yield rendered
            return
        with self._lock:
            if self._is_estop_engaged() or self._sleeping:
                return
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg is None:
            raise RuntimeError("ffmpeg is unavailable")
        proc = await asyncio.create_subprocess_exec(
            ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "avfoundation",
            "-framerate", "30", "-video_size", "1280x720", "-pix_fmt", "yuyv422", "-i", f"{self._camera_input}:none",
            "-vf", "fps=12,scale=640:-2", "-c:v", "mjpeg", "-f", "image2pipe", "pipe:1",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
        aborted = False
        with self._lock:
            if self._is_estop_engaged() or self._sleeping:
                aborted = True
            else:
                self._active_stream_proc = proc
        if aborted:
            if proc.returncode is None:
                try:
                    proc.kill()
                except (ProcessLookupError, OSError):
                    logger.debug("Suppressed exception in host_droid_actions", exc_info=True)
            await proc.communicate()
            return
        assert proc.stdout is not None
        from .person_overlay import PersonOverlay
        overlay = PersonOverlay(
            people_registry=self._people_registry,
            on_detections=self._update_detections,
            semantic_getter=self._semantic_snapshot,
        )
        buffer = bytearray()
        try:
            while chunk := await asyncio.wait_for(proc.stdout.read(65536), timeout=6):
                with self._lock:
                    if self._is_estop_engaged() or self._sleeping:
                        return
                buffer.extend(chunk)
                while (end := buffer.find(b"\xff\xd9")) >= 0:
                    frame = bytes(buffer[:end + 2])
                    del buffer[:end + 2]
                    with self._lock:
                        if self._is_estop_engaged() or self._sleeping:
                            return
                        if frame.startswith(b"\xff\xd8"):
                            if self._vision is not None:
                                self._vision.push_frame(frame, source=f"{self._device_id}:{self._camera_input}")
                            self._last_capture_at = time.time()
                    if frame.startswith(b"\xff\xd8"):
                        rendered = await asyncio.to_thread(overlay.render, frame)
                        if self._pose.get("tracking"):
                            await asyncio.to_thread(self._step_face_tracking, overlay.primary_face_offset())
                        yield rendered
                if len(buffer) > 2_000_000:
                    raise RuntimeError("Camera frame exceeds preview buffer")
        finally:
            with self._lock:
                if self._active_stream_proc is proc:
                    self._active_stream_proc = None
            if proc.returncode is None:
                try:
                    proc.kill()
                except (ProcessLookupError, OSError):
                    logger.debug("Suppressed exception in host_droid_actions", exc_info=True)
            await proc.communicate()

    def _run_look_around(
        self,
        waypoints: list[tuple[float, float]],
        dwell_s: float,
        restore_tracking: bool,
        stop_ev: threading.Event,
    ) -> None:
        try:
            for pan, tilt in waypoints:
                if stop_ev.is_set():
                    break
                with self._lock:
                    if self._is_estop_engaged() or self._sleeping:
                        break
                    zoom = float(self._pose["zoom"])
                    self._pose.update({"pan_deg": pan, "tilt_deg": tilt})
                self._dispatch_gimbal_hw(pan=pan, tilt=tilt, zoom=zoom)
                if stop_ev.wait(dwell_s):
                    break
        finally:
            with self._lock:
                if self._scan_stop is stop_ev:
                    self._scanning = False
                    if restore_tracking and not self._sleeping and not self._is_estop_engaged() and not stop_ev.is_set():
                        self._pose["tracking"] = True

    def cancel_gesture(self) -> None:
        """Immediately cancel any queued multi-step gimbal gesture (e.g. on barge-in or E-Stop)."""
        with self._lock:
            self._gesture_stop.set()

    def _run_gimbal_gesture(
        self,
        steps: list[tuple[float, float, float]],
        stop_ev: threading.Event,
    ) -> bool:
        dispatched_any = False
        for pan, tilt, dwell_s in steps:
            if stop_ev.is_set():
                return dispatched_any
            with self._lock:
                if self._is_estop_engaged() or self._sleeping or not (self._motion_enabled and self.motion_armed):
                    return dispatched_any
                clamped_pan = max(-45.0, min(45.0, round(float(pan), 1)))
                clamped_tilt = max(-15.0, min(20.0, round(float(tilt), 1)))
                cur_pan = float(self._pose.get("pan_deg", 0.0))
                cur_tilt = float(self._pose.get("tilt_deg", 0.0))
                # 2.0-degree deadband prevents noisy PTZ gear chatter
                if abs(clamped_pan - cur_pan) >= 2.0 or abs(clamped_tilt - cur_tilt) >= 2.0:
                    zoom = float(self._pose.get("zoom", 1.0))
                    self._pose.update({"pan_deg": clamped_pan, "tilt_deg": clamped_tilt})
                    self._requested_pose = {"pan_deg": clamped_pan, "tilt_deg": clamped_tilt, "zoom": zoom}
                    ok = self._dispatch_gimbal_hw(pan=clamped_pan, tilt=clamped_tilt, zoom=zoom)
                    if ok:
                        self._dispatched_pose = dict(self._requested_pose)
                        dispatched_any = True
                    self._last_gesture_hw_at = time.monotonic()
            if dwell_s > 0.0 and stop_ev.wait(dwell_s):
                return dispatched_any
        return dispatched_any

    def play_gesture(
        self,
        name: str,
        *,
        direction: str | None = None,
        reason: str = "gesture",
        sync: bool = False,
        min_interval_s: float = 0.45,
    ) -> dict[str, Any]:
        """Execute a bounded, rate-limited 2-axis gimbal-only expressive gesture.

        Supported v1 gimbal gestures: ``idle``, ``listen``, ``nod``, ``curious_up``,
        ``look_over``, ``center``, ``park``. Strictly blocked under E-Stop or sleep.
        """
        gname = str(name or "").strip().lower()
        if gname == "park":
            return self.sleep(reason=reason)
        with self._lock:
            if self._is_estop_engaged():
                return {"ok": False, "error": f"estop_latched:{self._estop_reason_str()}", "hardware_dispatched": False}
            if self._sleeping:
                return {"ok": False, "error": "droid_sleeping", "hardware_dispatched": False}
            self.reflex.touch(f"gesture:{gname or 'unknown'}")
            now = time.monotonic()
            if gname != "center" and (now - self._last_gesture_hw_at) < max(0.0, float(min_interval_s)):
                return {
                    "ok": True,
                    "action": "gesture",
                    "name": gname,
                    "skipped": "rate_limited",
                    "pose": dict(self._pose),
                    "hardware_dispatched": False,
                }
            cur_pan = float(self._pose.get("pan_deg", 0.0))
            if gname == "idle":
                # Reachy-inspired stillness discipline: stay calm unless off-center
                return {
                    "ok": True,
                    "action": "gesture",
                    "name": "idle",
                    "skipped": "stillness_preferred",
                    "pose": dict(self._pose),
                    "hardware_dispatched": False,
                }
            if gname == "listen":
                steps = [(cur_pan if abs(cur_pan) <= 35.0 else 0.0, 3.0, 0.0)]
            elif gname == "nod":
                steps = [(cur_pan, -6.0, 0.24), (cur_pan, 0.0, 0.0)]
            elif gname == "curious_up":
                target_pan = max(-35.0, min(35.0, cur_pan + (6.0 if cur_pan <= 0 else -6.0)))
                steps = [(target_pan, 7.0, 0.0)]
            elif gname == "look_over":
                side = str(direction or "left").strip().lower()
                target_pan = -28.0 if side == "right" else 28.0
                steps = [(target_pan, 2.0, 0.0)]
            elif gname == "center":
                steps = [(0.0, 0.0, 0.0)]
            else:
                return {"ok": False, "error": f"unsupported_gimbal_gesture:{gname}"}

            self._gesture_stop.set()
            self._scan_stop.set()
            self._scanning = False
            self._paused = False
            self._action_count += 1
            self._last_gesture_name = gname
            stop_ev = threading.Event()
            self._gesture_stop = stop_ev

        if sync or len(steps) == 1:
            hw_dispatched = self._run_gimbal_gesture(steps, stop_ev)
            return {
                "ok": True,
                "action": "gesture",
                "name": gname,
                "pose": dict(self._pose),
                "hardware_dispatched": hw_dispatched,
            }
        t = threading.Thread(
            target=self._run_gimbal_gesture,
            args=(steps, stop_ev),
            name=f"jaeger-gimbal-gesture-{gname}",
            daemon=True,
        )
        self._gesture_thread = t
        t.start()
        return {
            "ok": True,
            "action": "gesture",
            "name": gname,
            "async": True,
            "steps": len(steps),
            "pose": dict(self._pose),
        }

    def act(self, action: str, params: Mapping[str, Any] | None = None) -> Mapping[str, Any]:
        p = dict(params or {})
        if action in ("sleep", "park"):
            return self.sleep(reason=str(p.get("reason") or "operator"))
        if action == "wake":
            return self.wake(reason=str(p.get("reason") or "operator"))
        if action == "cancel_gesture":
            self.cancel_gesture()
            return {"ok": True, "action": "cancel_gesture", "cancelled": True, "pose": dict(self._pose)}
        if action == "gesture":
            return self.play_gesture(
                str(p.get("name") or p.get("gesture") or "listen"),
                direction=p.get("direction"),
                reason=str(p.get("reason") or "gesture"),
                sync=bool(p.get("sync", False)),
            )

        with self._lock:
            if self._is_estop_engaged():
                return {"ok": False, "error": f"estop_latched:{self._estop_reason_str()}"}
            if action in ("look_at", "look_around", "center", "track_person") and self._sleeping:
                return {"ok": False, "error": "droid_sleeping"}

            if action == "look_at":
                self._scan_stop.set()
                self._scanning = False
                self._paused = False
                self._action_count += 1
                self.reflex.touch("look_at")
                base_pan = float(self._pose["pan_deg"])
                base_tilt = float(self._pose["tilt_deg"])
                if "pan_delta" in p:
                    pan = max(-145.0, min(145.0, round(base_pan + float(p["pan_delta"]), 1)))
                else:
                    pan = max(-145.0, min(145.0, float(p.get("pan_deg", base_pan))))
                if "tilt_delta" in p:
                    tilt = max(-60.0, min(60.0, round(base_tilt + float(p["tilt_delta"]), 1)))
                else:
                    tilt = max(-90.0, min(90.0, float(p.get("tilt_deg", base_tilt))))
                zoom = max(1.0, min(4.0, float(p.get("zoom", self._pose["zoom"]))))
                self._pose.update({"pan_deg": pan, "tilt_deg": tilt, "zoom": zoom})
                hw_dispatched = self._dispatch_gimbal_hw(pan=pan, tilt=tilt, zoom=zoom)
                return {
                    "ok": True,
                    "action": action,
                    "pose": dict(self._pose),
                    "hardware_dispatched": hw_dispatched,
                }
            if action == "look_around":
                self._scan_stop.set()
                self._paused = False
                self._action_count += 1
                self.reflex.touch("look_around")
                restore_tracking = bool(self._pose.get("tracking"))
                self._pose["tracking"] = False
                self._scanning = True
                span = max(15.0, min(90.0, float(p.get("span_deg", 45.0))))
                dwell_s = max(0.35, min(3.0, float(p.get("dwell_s", 1.1))))
                waypoints = [
                    (-span, 4.0),
                    (0.0, 6.0),
                    (span, 4.0),
                    (0.0, 14.0),
                    (0.0, 0.0),
                ]
                stop_ev = threading.Event()
                self._scan_stop = stop_ev
                t = threading.Thread(
                    target=self._run_look_around,
                    args=(waypoints, dwell_s, restore_tracking, stop_ev),
                    name="jaeger-droid-look-around",
                    daemon=True,
                )
                self._scan_thread = t
                t.start()
                return {
                    "ok": True,
                    "action": action,
                    "scanning": True,
                    "waypoints": [{"pan_deg": w[0], "tilt_deg": w[1]} for w in waypoints],
                    "pose": dict(self._pose),
                }
            if action == "center":
                self._scan_stop.set()
                self._scanning = False
                self._paused = False
                self._action_count += 1
                self._pose.update({"pan_deg": 0.0, "tilt_deg": 0.0, "zoom": 1.0})
                hw_dispatched = self._dispatch_gimbal_hw(pan=0.0, tilt=0.0, zoom=1.0, reset=True)
                return {"ok": True, "action": action, "pose": dict(self._pose), "hardware_dispatched": hw_dispatched}
            if action == "track_person":
                self._scan_stop.set()
                self._scanning = False
                self._paused = False
                self._action_count += 1
                enabled = bool(p.get("enabled", True))
                self._pose["tracking"] = enabled
                return {"ok": True, "action": action, "pose": dict(self._pose)}
            if action == "refresh_devices":
                self._action_count += 1
                return {"ok": True, "action": action, "devices": self.refresh_devices()}
            return {"ok": False, "error": f"unsupported_host_droid_action:{action}"}

