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
from typing import Any
from urllib.request import Request, urlopen

from .camera import CameraFrame, RollingFrameBuffer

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
    ) -> None:
        self._device_index = str(device_index or "0")
        self._fps = max(2, min(int(fps), 30))
        self._width = max(320, min(int(width), 1280))
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._latest_frame: bytes | None = None
        self._latest_at: float = 0.0

    def start(self) -> bool:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            return False
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return True
            self._stop.clear()
            self._latest_frame, self._latest_at = None, 0.0
            cmd = [
                ffmpeg, "-hide_banner", "-loglevel", "error",
                "-f", "avfoundation", "-framerate", "30", "-video_size", "1280x720",
                "-i", f"{self._device_index}:none",
                "-vf", f"fps={self._fps},scale={self._width}:-2",
                "-q:v", "6",
                "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1",
            ]
            try:
                self._proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                )
            except OSError:
                self._proc = None
                return False
            self._thread = threading.Thread(
                target=self._reader_loop, name=f"jaeger-cam-stream-{self._device_index}", daemon=True
            )
            self._thread.start()
            return True

    def _reader_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        buf = bytearray()
        max_buf = 2 * 1024 * 1024
        while not self._stop.is_set():
            chunk = proc.stdout.read1(16_384)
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
                        return
                    self._latest_frame = frame
                    self._latest_at = time.time()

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
            proc = self._proc
            self._proc = None
            self._latest_frame, self._latest_at = None, 0.0
            thread = self._thread
            self._thread = None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass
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
    except Exception:  # noqa: BLE001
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
        pass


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
    ) -> None:
        self._buffer = buffer
        self._publish = publish
        self._capture_fn = capture_fn
        self._frame_fn = frame_fn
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
        self._running = False
        self._last_label_at = 0.0
        self._frames_seen = 0
        self._labels_emitted = 0
        self._errors = 0
        self._last_error = ""
        self._last_label = ""
        self._last_frame_id = 0
        self._started_at = 0.0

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
            if self._capture_fn is None and self._frame_fn is None:
                # Only open a dedicated CameraStream when another live consumer (e.g. Droid MJPEG preview)
                # is not already feeding fresh frames into the shared RollingFrameBuffer.
                latest = self._buffer.latest_frame()
                buffer_hot = latest is not None and (self._clock() - latest.captured_at) < 1.5
                if not buffer_hot:
                    stream = CameraStream(device_index=device_index)
                    if stream.start():
                        self._stream = stream
            self._thread = threading.Thread(
                target=self._loop, name="live-vision-reasoner", args=(device_index,), daemon=True
            )
            self._thread.start()
        self._publish("vision.started", {"device_index": device_index, "streaming": self._stream is not None, "ts": self._clock()})
        return self.status()

    def stop(self, *, reason: str = "owner_request") -> dict[str, Any]:
        """Stop the streaming loop, close camera stream, and release VRAM."""
        with self._lock:
            self._stop.set()
            thread = self._thread
            stream = self._stream
            self._stream = None
            was_running = self._running
            self._running = False
        if stream is not None:
            stream.stop()
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=5.0)
        if was_running:
            if not self._custom_describe:
                _unload_ollama_model(self._model)
            self._publish("vision.stopped", {"reason": reason, "ts": self._clock()})
        return self.status()

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "running": self._running,
                "streaming": self._stream is not None,
                "frames_seen": self._frames_seen,
                "labels_emitted": self._labels_emitted,
                "errors": self._errors,
                "last_error": self._last_error,
                "last_label": self._last_label,
                "last_frame_id": self._last_frame_id,
                "uptime_s": round(self._clock() - self._started_at, 1) if self._started_at else 0.0,
                "buffer": self._buffer.stats(),
            }

    # ------------------------------------------------------------------ loop
    def _grab_frame(self, device_index: str) -> bytes | None:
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

    def _loop(self, device_index: str) -> None:
        while not self._stop.is_set():
            if self._estop_check is not None and self._estop_check():
                self._publish("vision.paused", {"reason": "estop_active", "ts": self._clock()})
                self._stop.wait(self._poll_interval_s)
                continue
            try:
                frame = self._frame_fn() if self._frame_fn is not None else None
                raw = frame.raw_bytes if frame is not None else (
                    self._grab_frame(device_index) if self._frame_fn is None else None)
            except Exception as exc:  # noqa: BLE001
                raw = None
                frame = None
                self._note_error(f"capture: {exc}")
            if raw is None:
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
                    self._note_error(f"scene gate: {exc}")
                    scene_gate = False
            if not scene_gate:
                self._stop.wait(self._poll_interval_s)
                continue
            try:
                label = self._describe_fn(raw)
            except Exception as exc:  # noqa: BLE001
                self._note_error(f"describe: {exc}")
                self._stop.wait(self._poll_interval_s)
                continue
            if self._stop.is_set():
                break
            if not label or (self._estop_check is not None and self._estop_check()):
                self._stop.wait(self._poll_interval_s)
                continue
            label = label[: self._max_label_len]
            with self._lock:
                self._last_label_at = now
                self._labels_emitted += 1
                self._last_label = label
            self._publish(
                "vision.observation",
                {
                    "frame_id": frame.frame_id,
                    "captured_at": frame.captured_at,
                    "scene_changed": frame.scene_changed,
                    "label": label,
                    "ts": now,
                },
            )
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
