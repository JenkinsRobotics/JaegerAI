"""Continuous live-camera reasoning: stream frames, detect scene changes, label with a local
vision model, and publish ``vision.*`` events in real time.

This is the real implementation behind the ``live_vision_start`` / ``live_vision_stop`` /
``live_vision_status`` tools:
- Opens one persistent ``ffmpeg`` AVFoundation MJPEG video stream (``CameraStream``) instead of
  re-initializing the camera per frame, keeping the latest JPEG frame hot in memory at low latency.
- Keeps the local Ollama vision model warm in VRAM (``keep_alive="3m"``) while active so object
  identification runs in ~1s instead of cold-loading 8 GB on every frame, and unloads cleanly on stop.
- Pushes frames into the bounded :class:`RollingFrameBuffer`, gates on scene changes + min-gap timer,
  and publishes ``vision.started`` / ``vision.observation`` / ``vision.paused`` / ``vision.stopped``
  events over the Gateway's GlobalEventBus.

Everything is injectable (``capture_fn``, ``describe_fn``, ``publisher``, ``clock``) so the loop is
100% testable without a camera or model.
"""

from __future__ import annotations

import base64
from collections.abc import Callable, Mapping
import json
import shutil
import subprocess
import threading
import time
import uuid
from typing import Any
from urllib.request import Request, urlopen

from .camera import CameraFrame, RollingFrameBuffer
import logging

logger = logging.getLogger(__name__)

DEFAULT_VISION_MODEL = "qwen3-vl:8b-instruct"
DEFAULT_PROMPT = (
    "Identify objects, people count (never names), text on screen, actions, and any scene changes "
    "clearly and concisely in one or two short sentences. State uncertainty if blurry."
)

Publisher = Callable[[str, Mapping[str, Any]], Any]


class CameraStream:
    """Persistent ffmpeg/AVFoundation MJPEG stream keeping the latest JPEG frame ready in memory."""

    def __init__(
        self,
        device_index: str = "0",
        *,
        fps: int = 10,
        width: int = 640,
        auto_reconnect: bool = True,
        max_consecutive_restarts: int = 10,
    ) -> None:
        self._device_index = str(device_index or "0")
        self._fps = max(2, min(int(fps), 30))
        self._width = max(320, min(int(width), 1280))
        self._auto_reconnect = bool(auto_reconnect)
        self._max_consecutive_restarts = max(1, int(max_consecutive_restarts))
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._latest_frame: bytes | None = None
        self._latest_at: float = 0.0
        self.restart_count = 0
        self.last_error = ""

    def _spawn_ffmpeg(self, ffmpeg: str) -> subprocess.Popen[bytes] | None:
        cmd = [
            ffmpeg, "-hide_banner", "-loglevel", "error",
            "-f", "avfoundation", "-framerate", "30", "-video_size", "1280x720",
            "-i", f"{self._device_index}:none",
            "-vf", f"fps={self._fps},scale={self._width}:-2",
            "-q:v", "6",
            "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1",
        ]
        try:
            return subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
            )
        except OSError as exc:
            self.last_error = f"ffmpeg_spawn_failed:{exc}"
            return None

    @staticmethod
    def _reap_proc(proc: subprocess.Popen[bytes]) -> None:
        if proc.stdout is not None:
            try:
                proc.stdout.close()
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)
        try:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=1.5)
            else:
                proc.wait(timeout=0.5)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
                proc.wait(timeout=1.0)
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)

    def start(self) -> bool:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            return False
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return True
            self._gen = getattr(self, "_gen", 0) + 1
            gen = self._gen
            self._stop.clear()
            self._latest_frame, self._latest_at = None, 0.0
            proc = self._spawn_ffmpeg(ffmpeg)
            if proc is None:
                self._proc = None
                return False
            self._proc = proc
            self._thread = threading.Thread(
                target=self._reader_loop,
                args=(ffmpeg, gen),
                name=f"jaeger-cam-stream-{self._device_index}",
                daemon=True,
            )
            self._thread.start()
            return True

    def _reader_loop(self, ffmpeg: str = "", gen: int | None = None) -> None:
        consecutive_failures = 0
        max_buf = 2 * 1024 * 1024
        while not self._stop.is_set():
            with self._lock:
                if gen is not None and getattr(self, "_gen", 0) != gen:
                    return
                proc = self._proc
            if proc is None or proc.stdout is None:
                return
            stream_started = time.monotonic()
            buf = bytearray()
            while not self._stop.is_set():
                try:
                    chunk = proc.stdout.read1(16_384)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("_reader_loop: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                    self.last_error = f"read_error:{exc}"
                    chunk = b""
                if not chunk:
                    break
                buf.extend(chunk)
                # Extract complete JPEG frames bounded by SOI (FFD8) .. EOI (FFD9)
                while True:
                    soi = buf.find(b"\xff\xd8")
                    if soi < 0:
                        if len(buf) > max_buf:
                            buf.clear()
                        break
                    if soi > 0:
                        del buf[:soi]
                    eoi = buf.find(b"\xff\xd9", 2)
                    if eoi < 0:
                        if len(buf) > max_buf:
                            buf.clear()
                        break
                    frame = bytes(buf[: eoi + 2])
                    del buf[: eoi + 2]
                    with self._lock:
                        if self._proc is not proc or self._stop.is_set():
                            self._reap_proc(proc)
                            return
                        self._latest_frame = frame
                        self._latest_at = time.time()

            self._reap_proc(proc)

            with self._lock:
                if gen is not None and getattr(self, "_gen", 0) != gen:
                    return
            if self._stop.is_set() or not self._auto_reconnect or not ffmpeg:
                return
            if (time.monotonic() - stream_started) >= 15.0:
                consecutive_failures = 1
            else:
                consecutive_failures += 1
            if consecutive_failures > self._max_consecutive_restarts:
                self.last_error = f"camera_stream_exceeded_{self._max_consecutive_restarts}_restarts"
                return
            backoff = min(5.0, 0.5 * (2 ** min(consecutive_failures - 1, 3)))
            if self._stop.wait(backoff):
                return
            with self._lock:
                if gen is not None and getattr(self, "_gen", 0) != gen:
                    return
            new_proc = self._spawn_ffmpeg(ffmpeg)
            if new_proc is None:
                continue
            with self._lock:
                if self._stop.is_set() or (gen is not None and getattr(self, "_gen", 0) != gen):
                    self._reap_proc(new_proc)
                    return
                self._proc = new_proc
                self.restart_count += 1

    def latest(self, *, wait_s: float = 2.0) -> bytes | None:
        result = self.latest_sample(wait_s=wait_s)
        return result[0] if result else None

    def latest_sample(self, *, wait_s: float = 2.0, after: float = 0,
                      max_age_s: float = float("inf")) -> tuple[bytes, float] | None:
        deadline = time.monotonic() + max(0.0, wait_s)
        while True:
            with self._lock:
                frame, captured_at = self._latest_frame, self._latest_at
            if not self._stop.is_set() and frame is not None and captured_at > after and time.time() - captured_at <= max_age_s:
                return frame, captured_at
            if time.monotonic() >= deadline or self._stop.is_set():
                return None
            time.sleep(0.05)

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            self._gen = getattr(self, "_gen", 0) + 1
            proc = self._proc
            self._proc = None
            self._latest_frame, self._latest_at = None, 0.0
            thread = self._thread
            self._thread = None
        if proc is not None:
            self._reap_proc(proc)
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.5)


def default_capture_frame(device_index: str = "0", timeout_s: float = 6.0) -> bytes | None:
    """Grab one 640px-wide JPEG from the host camera via ffmpeg/AVFoundation. None on failure."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    try:
        proc = subprocess.run(
            [
                ffmpeg, "-hide_banner", "-loglevel", "error",
                "-f", "avfoundation", "-framerate", "30", "-video_size", "1280x720",
                "-i", f"{device_index}:none",
                "-vf", "scale=640:-2", "-frames:v", "1",
                "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1",
            ],
            capture_output=True,
            timeout=timeout_s,
            check=False,
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("default_capture_frame: suppressed %s: %s", type(exc).__name__, exc, exc_info=True)
        return None
    raw = proc.stdout or b""
    if proc.returncode != 0 or not raw.startswith(b"\xff\xd8"):
        return None
    return raw


def ollama_describe_frame(
    raw_bytes: bytes,
    *,
    model: str = DEFAULT_VISION_MODEL,
    prompt: str = DEFAULT_PROMPT,
    base_url: str = "http://127.0.0.1:11434",
    timeout_s: float = 45.0,
    max_tokens: int = 120,
    keep_alive: str | int = "3m",
) -> str:
    """Ask the local Ollama vision model what is in one frame. Keeps model warm during streaming."""
    payload = {
        "model": model,
        "stream": False,
        "keep_alive": keep_alive,
        "think": False,
        "options": {"temperature": 0, "num_ctx": 2048, "num_predict": max_tokens},
        "prompt": prompt,
        "images": [base64.b64encode(raw_bytes).decode("ascii")],
    }
    req = Request(
        f"{base_url.rstrip('/')}/api/generate",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urlopen(req, timeout=timeout_s) as response:
        answer = str(json.load(response).get("response") or "").strip()
    if not answer:
        raise RuntimeError("vision model returned an empty description")
    return answer


def _unload_ollama_model(model: str, base_url: str = "http://127.0.0.1:11434") -> None:
    """Best-effort VRAM release when live vision stops."""
    try:
        req = Request(
            f"{base_url.rstrip('/')}/api/generate",
            data=json.dumps({"model": model, "keep_alive": 0}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urlopen(req, timeout=3.0):
            pass
    except Exception:  # noqa: BLE001
        logger.debug("Suppressed exception", exc_info=True)


class LiveVisionReasoner:
    """Background loop: real-time camera stream -> scene-change gate -> warm vision model -> SSE events."""

    def __init__(
        self,
        *,
        buffer: RollingFrameBuffer,
        publish: Publisher,
        capture_fn: Callable[[], bytes | None] | None = None,
        describe_fn: Callable[[bytes], str | None] | None = None,
        frame_fn: Callable[[], CameraFrame | None] | None = None,
        scene_gate: Callable[[bytes], bool] | None = None,
        model: str = DEFAULT_VISION_MODEL,
        prompt: str = DEFAULT_PROMPT,
        poll_interval_s: float = 0.5,
        min_scene_gap_s: float = 2.0,
        max_label_len: int = 400,
        estop_check: Callable[[], bool] | None = None,
        clock: Callable[[], float] = time.time,
        camera_hub: Any = None,
        governor: Any = None,
        unload_fn: Callable[[], None] | None = None,
        on_observation: Callable[[Mapping[str, Any]], None] | None = None,
        node_id: str = "local",
        boot_id: str = "",
        observation_ttl_s: float = 15.0,
    ) -> None:
        self._buffer = buffer
        self._publish = publish
        self._capture_fn = capture_fn
        self._frame_fn = frame_fn
        self._camera_hub = camera_hub
        self._governor = governor
        self._unload_fn = unload_fn
        self._on_observation = on_observation
        self._node_id = str(node_id or "local")
        self._boot_id = str(boot_id or "")
        self._observation_ttl_s = max(1.0, float(observation_ttl_s))
        self._scene_gate = scene_gate
        self._model = model
        self._custom_describe = describe_fn is not None
        self._describe_fn = describe_fn or (
            lambda raw: ollama_describe_frame(raw, model=model, prompt=prompt)
        )
        self._poll_interval_s = max(0.2, float(poll_interval_s))
        self._min_scene_gap_s = max(0.0, float(min_scene_gap_s))
        self._max_label_len = max(40, int(max_label_len))
        self._estop_check = estop_check
        self._clock = clock
        self._lock = threading.RLock()
        self._stream: CameraStream | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._stop_epoch = 0
        self._running = False
        self._last_label_at = 0.0
        self._frames_seen = 0
        self._labels_emitted = 0
        self._late_results_dropped = 0
        self._governor_throttled = 0
        self._errors = 0
        self._last_error = ""
        self._last_label = ""
        self._last_observation: dict[str, Any] | None = None
        self._last_frame_id = 0
        self._started_at = 0.0
        self._hub_unsub: Callable[[], None] | None = None

    # ------------------------------------------------------------------ control
    @property
    def running(self) -> bool:
        with self._lock:
            return self._running

    def start(self, *, device_index: str = "0") -> dict[str, Any]:
        """Start the background streaming loop (idempotent). Returns status."""
        with self._lock:
            if self._running:
                return self.status()
            if self._thread is not None and self._thread.is_alive():
                raise RuntimeError("Previous live vision inference is still stopping")
            self._stop.clear()
            self._running = True
            self._started_at = self._clock()
            run_epoch = self._stop_epoch
            if self._camera_hub is not None:
                self._hub_unsub = self._camera_hub.subscribe("live_vision", kind="reasoner")
                if not self._camera_hub.running:
                    self._camera_hub.start(reason="live_vision_start")
            elif self._capture_fn is None and self._frame_fn is None:
                # Only open a dedicated CameraStream when another live consumer (e.g. Droid MJPEG preview)
                # is not already feeding fresh frames into the shared RollingFrameBuffer.
                latest = self._buffer.latest_frame()
                buffer_hot = latest is not None and (self._clock() - latest.captured_at) < 1.5
                if not buffer_hot:
                    stream = CameraStream(device_index=device_index)
                    if stream.start():
                        self._stream = stream
            self._thread = threading.Thread(
                target=self._loop, name="live-vision-reasoner", args=(device_index, run_epoch), daemon=True
            )
            self._thread.start()
        self._publish("vision.started", {"device_index": device_index, "streaming": self._stream is not None or self._camera_hub is not None, "ts": self._clock()})
        return self.status()

    def stop(self, *, reason: str = "owner_request") -> dict[str, Any]:
        """Stop the streaming loop, close camera stream, suppress late results, and release VRAM."""
        with self._lock:
            self._stop_epoch += 1
            self._stop.set()
            thread = self._thread
            stream = self._stream
            self._stream = None
            unsub = self._hub_unsub
            self._hub_unsub = None
            was_running = self._running
            self._running = False
        if unsub is not None:
            try:
                unsub()
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)
        if stream is not None:
            stream.stop()
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=5.0)
        if was_running:
            if self._unload_fn is not None:
                try:
                    self._unload_fn()
                except Exception:  # noqa: BLE001
                    logger.debug("Suppressed exception", exc_info=True)
            elif not self._custom_describe:
                _unload_ollama_model(self._model)
            if self._governor is not None and hasattr(self._governor, "release_heavy_model"):
                try:
                    self._governor.release_heavy_model(self._model)
                except Exception:  # noqa: BLE001
                    logger.debug("Suppressed exception", exc_info=True)
            self._publish("vision.stopped", {"reason": reason, "ts": self._clock()})
        return self.status()

    def latest_observation(self, *, now: float | None = None) -> dict[str, Any]:
        """Return latest observation with explicit freshness/staleness metadata."""
        ts = self._clock() if now is None else now
        with self._lock:
            obs = dict(self._last_observation) if self._last_observation is not None else None
        if obs is None:
            return {"available": False, "stale": True, "label": "", "age_s": None}
        age_s = round(max(0.0, ts - float(obs.get("ts") or 0.0)), 3)
        ttl_s = float(obs.get("ttl_s") or self._observation_ttl_s)
        obs["available"] = True
        obs["age_s"] = age_s
        obs["stale"] = age_s > ttl_s
        return obs

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "running": self._running,
                "streaming": self._stream is not None or (self._camera_hub is not None and bool(self._camera_hub.running)),
                "single_camera_owner": self._camera_hub is not None,
                "frames_seen": self._frames_seen,
                "labels_emitted": self._labels_emitted,
                "late_results_dropped": self._late_results_dropped,
                "governor_throttled": self._governor_throttled,
                "errors": self._errors,
                "last_error": self._last_error,
                "last_label": self._last_label,
                "last_frame_id": self._last_frame_id,
                "camera_restarts": int(getattr(self._stream, "restart_count", 0)) if self._stream is not None else 0,
                "uptime_s": round(self._clock() - self._started_at, 1) if self._started_at else 0.0,
                "buffer": self._buffer.stats(),
            }

    # ------------------------------------------------------------------ loop
    def _grab_frame(self, device_index: str) -> bytes | None:
        if self._camera_hub is not None:
            hub_frame = self._camera_hub.latest_frame(max_age_s=2.0)
            return hub_frame.raw_bytes if hub_frame is not None else None
        if self._capture_fn is not None:
            return self._capture_fn()
        latest = self._buffer.latest_frame()
        if latest is not None and latest.raw_bytes and (self._clock() - latest.captured_at) < 1.5 and latest.frame_id != self._last_frame_id:
            return latest.raw_bytes
        stream = self._stream
        if stream is not None:
            frame = stream.latest(wait_s=1.5)
            if frame is not None:
                return frame
        return default_capture_frame(device_index=device_index)

    def _describe_governed(self, raw: bytes) -> tuple[str | None, bool]:
        """Run VLM description under ResourceGovernor when attached (OWNER_WORK preempts cleanly)."""
        gov = self._governor
        lease_acquired = False
        if gov is not None and hasattr(gov, "acquire_heavy_model"):
            try:
                tier = getattr(gov, "AWARENESS_TIER", None)
                if tier is None:
                    # Resolve IntEnum tier cleanly without cross-package import
                    snap = gov.snapshot()
                    if int(snap.get("active_owner_runs") or 0) > 0:
                        with self._lock:
                            self._governor_throttled += 1
                        return None, True
                else:
                    ok, _why = gov.acquire_heavy_model(
                        self._model,
                        tier=tier,
                        owner_tag="live_vision",
                        estimated_gb=8.0,
                    )
                    if not ok:
                        with self._lock:
                            self._governor_throttled += 1
                        return None, True
                    lease_acquired = True
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)
        try:
            return self._describe_fn(raw), False
        finally:
            if lease_acquired and gov is not None and hasattr(gov, "release_heavy_model"):
                try:
                    gov.release_heavy_model(self._model)
                except Exception:  # noqa: BLE001
                    logger.debug("Suppressed exception", exc_info=True)

    def step_once(self, device_index: str = "0", *, run_epoch: int | None = None) -> dict[str, Any] | None:
        """Process a single frame synchronously through scene gate, governor, and provenance publishing."""
        epoch = self._stop_epoch if run_epoch is None else run_epoch
        if self._estop_check is not None and self._estop_check():
            self._publish("vision.paused", {"reason": "estop_active", "ts": self._clock()})
            return None
        try:
            if self._camera_hub is not None:
                frame = self._camera_hub.latest_frame(max_age_s=2.0)
                raw = frame.raw_bytes if frame is not None else None
            else:
                frame = self._frame_fn() if self._frame_fn is not None else None
                raw = frame.raw_bytes if frame is not None else (
                    self._grab_frame(device_index) if self._frame_fn is None else None
                )
        except Exception as exc:  # noqa: BLE001
            logger.debug("step_once: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
            self._note_error(f"capture: {exc}")
            return None
        if raw is None:
            if self._camera_hub is None:
                self._note_error("capture returned no frame")
            return None
        if frame is None:
            frame = self._buffer.push_frame(raw, source=f"host_cam:{device_index}")
        with self._lock:
            if frame.frame_id == self._last_frame_id:
                return None
            self._frames_seen += 1
            self._last_frame_id = frame.frame_id
        now = self._clock()
        scene_gate = (
            self._labels_emitted == 0
            or frame.scene_changed
            or (now - self._last_label_at) >= self._min_scene_gap_s
        )
        if self._scene_gate is not None:
            try:
                scene_gate = self._scene_gate(raw)
            except Exception as exc:  # noqa: BLE001
                logger.debug("step_once: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                self._note_error(f"scene gate: {exc}")
                scene_gate = False
        if not scene_gate:
            return None
        try:
            label, throttled = self._describe_governed(raw)
        except Exception as exc:  # noqa: BLE001
            logger.debug("step_once: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
            self._note_error(f"describe: {exc}")
            return None
        if throttled:
            self._publish("vision.paused", {"reason": "governor_owner_preempted", "ts": self._clock()})
            return None
        with self._lock:
            stale_epoch = self._stop.is_set() or (epoch != self._stop_epoch)
            if stale_epoch:
                self._late_results_dropped += 1
        if stale_epoch:
            return None
        if not label or (self._estop_check is not None and self._estop_check()):
            with self._lock:
                if label:
                    self._late_results_dropped += 1
            return None
        label = label[: self._max_label_len]
        obs_payload = {
            "event_id": uuid.uuid4().hex,
            "node_id": self._node_id,
            "boot_id": self._boot_id,
            "frame_id": frame.frame_id,
            "captured_at": frame.captured_at,
            "scene_changed": frame.scene_changed,
            "label": label,
            "confidence": 0.85,
            "ttl_s": self._observation_ttl_s,
            "privacy_class": "derived",
            "ts": self._clock(),
        }
        with self._lock:
            self._labels_emitted += 1
            self._last_label = label
            self._last_label_at = obs_payload["ts"]
            self._last_observation = dict(obs_payload)
        self._publish("vision.observation", obs_payload)
        if self._on_observation is not None:
            try:
                self._on_observation(obs_payload)
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)
        return obs_payload

    def _loop(self, device_index: str, run_epoch: int = 0) -> None:
        while not self._stop.is_set():
            if self._estop_check is not None and self._estop_check():
                self._publish("vision.paused", {"reason": "estop_active", "ts": self._clock()})
                self._stop.wait(self._poll_interval_s)
                continue
            try:
                if self._camera_hub is not None:
                    frame = self._camera_hub.latest_frame(max_age_s=2.0)
                    raw = frame.raw_bytes if frame is not None else None
                else:
                    frame = self._frame_fn() if self._frame_fn is not None else None
                    raw = frame.raw_bytes if frame is not None else (
                        self._grab_frame(device_index) if self._frame_fn is None else None
                    )
            except Exception as exc:  # noqa: BLE001
                logger.debug("_loop: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                raw = None
                frame = None
                self._note_error(f"capture: {exc}")
            if raw is None:
                if self._camera_hub is None:
                    self._note_error("capture returned no frame")
                self._stop.wait(self._poll_interval_s)
                continue
            if frame is None:
                frame = self._buffer.push_frame(raw, source=f"host_cam:{device_index}")
            with self._lock:
                if frame.frame_id == self._last_frame_id:
                    duplicate = True
                else:
                    duplicate = False
                    self._frames_seen += 1
                    self._last_frame_id = frame.frame_id
            if duplicate:
                self._stop.wait(self._poll_interval_s)
                continue
            now = self._clock()
            scene_gate = (
                self._labels_emitted == 0
                or frame.scene_changed
                or (now - self._last_label_at) >= self._min_scene_gap_s
            )
            if self._scene_gate is not None:
                try:
                    scene_gate = self._scene_gate(raw)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("_loop: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                    self._note_error(f"scene gate: {exc}")
                    scene_gate = False
            if not scene_gate:
                self._stop.wait(self._poll_interval_s)
                continue
            try:
                label, throttled = self._describe_governed(raw)
            except Exception as exc:  # noqa: BLE001
                logger.debug("_loop: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                self._note_error(f"describe: {exc}")
                self._stop.wait(self._poll_interval_s)
                continue
            if throttled:
                self._publish("vision.paused", {"reason": "governor_owner_preempted", "ts": self._clock()})
                self._stop.wait(self._poll_interval_s)
                continue
            # Suppress late in-flight results if stopped/privacy-off/E-Stop occurred mid-inference!
            with self._lock:
                stale_epoch = self._stop.is_set() or (run_epoch != self._stop_epoch)
                if stale_epoch:
                    self._late_results_dropped += 1
            if stale_epoch:
                break
            if not label or (self._estop_check is not None and self._estop_check()):
                with self._lock:
                    if label:
                        self._late_results_dropped += 1
                self._stop.wait(self._poll_interval_s)
                continue
            label = label[: self._max_label_len]
            emitted_at = self._clock()
            obs_payload = {
                "event_id": uuid.uuid4().hex,
                "node_id": self._node_id,
                "boot_id": self._boot_id,
                "frame_id": frame.frame_id,
                "captured_at": frame.captured_at,
                "scene_changed": frame.scene_changed,
                "label": label,
                "confidence": 0.85,
                "ttl_s": self._observation_ttl_s,
                "privacy_class": "derived",
                "ts": emitted_at,
            }
            with self._lock:
                self._last_label_at = emitted_at
                self._labels_emitted += 1
                self._last_label = label
                self._last_observation = dict(obs_payload)
            if self._on_observation is not None:
                try:
                    self._on_observation(obs_payload)
                except Exception:  # noqa: BLE001
                    logger.debug("Suppressed exception", exc_info=True)
            self._publish("vision.observation", obs_payload)
            self._stop.wait(self._poll_interval_s)

    def _note_error(self, message: str) -> None:
        with self._lock:
            self._errors += 1
            self._last_error = message[:200]


__all__ = [
    "DEFAULT_PROMPT",
    "DEFAULT_VISION_MODEL",
    "CameraStream",
    "LiveVisionReasoner",
    "default_capture_frame",
    "ollama_describe_frame",
]
