"""Single-owner headless camera hub with bounded ring buffer and multi-consumer fanout.

Guarantees:
1. Exactly ONE active capture owner per configured ``device_id`` (preview UI, live vision
   reasoning, and face/person overlays subscribe to the same hub rather than opening
   competing OS camera handles).
2. Closing all UI preview subscribers does NOT stop headless perception when policy keeps
   the hub running.
3. Calling ``stop()`` / ``privacy_off()`` closes the capture handle promptly (target <= 2s),
   increments ``stop_epoch``, clears volatile frame buffers, and suppresses any late in-flight
   frames from reaching subscribers.
"""

from __future__ import annotations

import threading
import time
import uuid
from typing import Any, Callable, Mapping

from .camera import CameraFrame, RollingFrameBuffer

import logging
logger = logging.getLogger(__name__)


class SimulatedCameraProducer:
    """Deterministic frame producer for headless CI and staging acceptance tests (A02/A04)."""

    def __init__(
        self,
        *,
        device_id: str = "primary_camera",
        fps: float = 10.0,
        frame_factory: Callable[[int], bytes] | None = None,
    ) -> None:
        self.device_id = device_id
        self._fps = max(1.0, float(fps))
        self._frame_factory = frame_factory
        self._lock = threading.RLock()
        self._running = False
        self._attached = True
        self._handle_open = False
        self._seq = 0
        self._injected_frame: bytes | None = None
        self._open_count = 0
        self._close_count = 0
        self._last_closed_at = 0.0

    @property
    def handle_open(self) -> bool:
        with self._lock:
            return self._handle_open

    @property
    def open_count(self) -> int:
        with self._lock:
            return self._open_count

    @property
    def close_count(self) -> int:
        with self._lock:
            return self._close_count

    def set_attached(self, attached: bool) -> None:
        with self._lock:
            self._attached = bool(attached)
            if not self._attached:
                self._running = False
                self._handle_open = False

    def inject_frame(self, raw_jpeg: bytes) -> None:
        with self._lock:
            self._injected_frame = bytes(raw_jpeg)

    def start(self) -> bool:
        with self._lock:
            if not self._attached:
                return False
            if self._running and self._handle_open:
                return True
            self._running = True
            self._handle_open = True
            self._open_count += 1
            return True

    def stop(self) -> None:
        with self._lock:
            was_open = self._handle_open
            self._running = False
            self._handle_open = False
            if was_open:
                self._close_count += 1
                self._last_closed_at = time.monotonic()

    def read_frame(self) -> bytes | None:
        with self._lock:
            if not self._attached or not self._running or not self._handle_open:
                return None
            self._seq += 1
            if self._injected_frame is not None:
                return self._injected_frame
            if self._frame_factory is not None:
                return self._frame_factory(self._seq)
            # Minimal valid JPEG SOI..EOI with deterministic sequence payload
            return b"\xff\xd8" + f"SIMFRAME:{self.device_id}:{self._seq}".encode("ascii") + b"\xff\xd9"


class SharedCameraHub:
    """Single-owner camera capture coordinator with bounded fanout and epoch-fenced privacy off."""

    def __init__(
        self,
        *,
        device_id: str = "primary_camera",
        buffer: RollingFrameBuffer | None = None,
        producer: Any = None,
        poll_interval_s: float = 0.08,
        auto_tracking_disabled: bool = True,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.device_id = str(device_id or "primary_camera")
        self.buffer = buffer or RollingFrameBuffer(max_frames=6, max_total_mb=24.0)
        self._producer = producer
        self._poll_interval_s = max(0.01, float(poll_interval_s))
        self._auto_tracking_disabled = bool(auto_tracking_disabled)
        self._clock = clock
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._running = False
        self._stop_epoch = 0
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._subscribers: dict[str, dict[str, Any]] = {}
        self._active_owners = 0
        self._frames_captured = 0
        self._frames_dropped_late = 0
        self._last_frame: CameraFrame | None = None
        self._last_error = ""
        self._last_stop_elapsed_ms = 0.0
        self._hub_id = f"camhub_{uuid.uuid4().hex[:8]}"

    @property
    def running(self) -> bool:
        with self._lock:
            return self._running

    @property
    def stop_epoch(self) -> int:
        with self._lock:
            return self._stop_epoch

    @property
    def active_owners(self) -> int:
        with self._lock:
            return self._active_owners

    def set_producer(self, producer: Any) -> None:
        with self._lock:
            if self._running:
                raise RuntimeError("Cannot swap camera producer while hub is running")
            self._producer = producer

    def start(self, *, reason: str = "policy") -> dict[str, Any]:
        with self._lock:
            if self._running:
                return {"ok": True, "already_running": True, "active_owners": self._active_owners, "stop_epoch": self._stop_epoch}
            if self._producer is None:
                return {"ok": False, "error": "no_camera_producer_configured"}
            if hasattr(self._producer, "start") and not self._producer.start():
                self._last_error = "producer_start_failed"
                return {"ok": False, "error": self._last_error}
            self._stop_event.clear()
            self._running = True
            self._active_owners = 1
            self._last_error = ""
            epoch = self._stop_epoch
            self._thread = threading.Thread(
                target=self._capture_loop,
                args=(epoch,),
                name=f"jaeger-camera-hub-{self.device_id}",
                daemon=True,
            )
            self._thread.start()
            return {
                "ok": True,
                "device_id": self.device_id,
                "active_owners": self._active_owners,
                "stop_epoch": epoch,
                "reason": reason,
            }

    def stop(self, *, reason: str = "privacy_off", clear_buffers: bool = True, timeout_s: float = 2.0) -> dict[str, Any]:
        """Stop capture, release OS handle within timeout, bump stop_epoch, and clear volatile buffers."""
        t0 = time.monotonic()
        with self._lock:
            self._stop_epoch += 1
            epoch = self._stop_epoch
            self._stop_event.set()
            self._running = False
            self._active_owners = 0
            thread = self._thread
            self._thread = None
            producer = self._producer
            if clear_buffers:
                self.buffer.clear()
                self._last_frame = None
            self._cond.notify_all()
        if producer is not None and hasattr(producer, "stop"):
            try:
                producer.stop()
            except Exception as exc:  # noqa: BLE001
                logger.debug("stop: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                with self._lock:
                    self._last_error = f"producer_stop_error:{exc}"
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=max(0.1, float(timeout_s)))
        elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
        handle_released = True
        if producer is not None and hasattr(producer, "handle_open"):
            handle_released = not bool(producer.handle_open)
        with self._lock:
            self._last_stop_elapsed_ms = elapsed_ms
            if clear_buffers:
                self.buffer.clear()
                self._last_frame = None
        return {
            "ok": handle_released,
            "device_id": self.device_id,
            "reason": reason,
            "stop_epoch": epoch,
            "handle_released": handle_released,
            "elapsed_ms": elapsed_ms,
            "buffers_cleared": clear_buffers,
        }

    def subscribe(self, subscriber_id: str, *, kind: str = "consumer") -> Callable[[], None]:
        """Register a named consumer (preview / live_vision / overlay) without opening a second handle."""
        with self._lock:
            self._subscribers[subscriber_id] = {"kind": kind, "joined_at": self._clock(), "last_frame_id": 0}

        def _unsubscribe() -> None:
            with self._lock:
                self._subscribers.pop(subscriber_id, None)

        return _unsubscribe

    def push_external_frame(self, raw_bytes: bytes, *, epoch: int | None = None, summary: str = "") -> CameraFrame | None:
        """Accept a frame only if the hub is running and its epoch matches (drops stale late frames)."""
        with self._lock:
            if not self._running:
                self._frames_dropped_late += 1
                return None
            if epoch is not None and epoch != self._stop_epoch:
                self._frames_dropped_late += 1
                return None
            frame = self.buffer.push_frame(
                raw_bytes,
                source=self.device_id,
                summary=summary,
                captured_at=self._clock(),
            )
            self._last_frame = frame
            self._frames_captured += 1
            self._cond.notify_all()
            return frame

    def latest_frame(self, *, max_age_s: float = 2.0) -> CameraFrame | None:
        with self._lock:
            if not self._running or self._last_frame is None:
                return None
            age = self._clock() - self._last_frame.captured_at
            if age > max_age_s:
                return None
            return self._last_frame

    def wait_next_frame(self, *, after_frame_id: int = 0, timeout_s: float = 1.0) -> CameraFrame | None:
        deadline = time.monotonic() + max(0.01, float(timeout_s))
        with self._cond:
            while self._running:
                cur = self._last_frame
                if cur is not None and cur.frame_id > after_frame_id:
                    return cur
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self._cond.wait(timeout=remaining)
            return None

    def _capture_loop(self, epoch: int) -> None:
        while not self._stop_event.is_set():
            with self._lock:
                if not self._running or epoch != self._stop_epoch:
                    break
                producer = self._producer
            raw: bytes | None = None
            try:
                if hasattr(producer, "read_frame"):
                    raw = producer.read_frame()
                elif hasattr(producer, "latest"):
                    raw = producer.latest(wait_s=self._poll_interval_s)
            except Exception as exc:  # noqa: BLE001
                logger.debug("_capture_loop: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                with self._lock:
                    self._last_error = str(exc)[:200]
                raw = None
            if raw:
                self.push_external_frame(raw, epoch=epoch)
            self._stop_event.wait(self._poll_interval_s)

    def status(self) -> dict[str, Any]:
        with self._lock:
            last_age_s = (
                round(max(0.0, self._clock() - self._last_frame.captured_at), 3)
                if self._last_frame is not None
                else None
            )
            handle_open = bool(getattr(self._producer, "handle_open", self._running)) if self._producer is not None else False
            return {
                "hub_id": self._hub_id,
                "device_id": self.device_id,
                "running": self._running,
                "active_owners": self._active_owners,
                "handle_open": handle_open,
                "simulated": isinstance(self._producer, SimulatedCameraProducer),
                "stop_epoch": self._stop_epoch,
                "auto_tracking_disabled": self._auto_tracking_disabled,
                "subscribers": {k: dict(v) for k, v in self._subscribers.items()},
                "subscriber_count": len(self._subscribers),
                "frames_captured": self._frames_captured,
                "frames_dropped_late": self._frames_dropped_late,
                "last_frame_age_s": last_age_s,
                "last_stop_elapsed_ms": self._last_stop_elapsed_ms,
                "last_error": self._last_error,
                "buffer": self.buffer.stats(),
            }


__all__ = ["SharedCameraHub", "SimulatedCameraProducer"]
