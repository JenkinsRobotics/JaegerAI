"""Sleep-aware host service supervisor and atomic BargeInFrame interruption coordinator.

Clean-room synthesis of:
- reachy-companion (supervisor.sh / install-autostart.sh): auto-revives crashed voice/camera
  services on macOS while strictly respecting the operator's Sleep/Park latch and E-Stop.
- pipecat (StartInterruptionFrame, BSD): atomic single-frame barge-in propagation across
  audio playback, TTS worker, LLM stream, and physical gimbal gestures.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
import json
from pathlib import Path
import threading
import time
from typing import Any
from xml.sax.saxutils import escape as _xml_escape
import logging

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BargeInFrame:
    generation: int
    reason: str = "voice_barge_in"
    source: str = "audio_vad"
    ts: float = 0.0


class InterruptionCoordinator:
    """Broadcasts an atomic BargeInFrame to all registered audio/LLM/gimbal handlers."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._lock = threading.Lock()
        self._clock = clock
        self._generation = 0
        self._handlers: list[tuple[str, Callable[[BargeInFrame], Any]]] = []
        self.interruptions_fired = 0
        self.handler_errors: dict[str, str] = {}

    @property
    def generation(self) -> int:
        with self._lock:
            return self._generation

    def register(self, name: str, handler: Callable[[BargeInFrame], Any]) -> None:
        with self._lock:
            self._handlers = [(n, h) for n, h in self._handlers if n != name]
            self._handlers.append((name, handler))

    def unregister(self, name: str) -> None:
        with self._lock:
            self._handlers = [(n, h) for n, h in self._handlers if n != name]

    def trigger(self, *, reason: str = "voice_barge_in", source: str = "audio_vad") -> BargeInFrame:
        with self._lock:
            self._generation += 1
            self.interruptions_fired += 1
            frame = BargeInFrame(
                generation=self._generation,
                reason=reason,
                source=source,
                ts=self._clock(),
            )
            handlers = list(self._handlers)
        for name, fn in handlers:
            try:
                fn(frame)
            except Exception as exc:  # noqa: BLE001
                logger.debug("trigger: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                with self._lock:
                    self.handler_errors[name] = f"{type(exc).__name__}: {exc}"
        return frame

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "generation": self._generation,
                "interruptions_fired": self.interruptions_fired,
                "handlers": [n for n, _ in self._handlers],
                "handler_errors": dict(self.handler_errors),
            }


@dataclass
class SupervisedService:
    name: str
    is_healthy: Callable[[], bool]
    restart: Callable[[], bool]
    max_consecutive_restarts: int = 8
    base_backoff_s: float = 1.0
    max_backoff_s: float = 30.0
    consecutive_restarts: int = 0
    total_restarts: int = 0
    last_healthy_at: float = 0.0
    next_retry_at: float = 0.0
    last_error: str = ""
    paused: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


class SleepAwareSupervisor:
    """Supervises local Droid voice/camera workers while strictly honoring Sleep & E-Stop latches."""

    def __init__(
        self,
        *,
        sleep_latch_path: Path | None = None,
        is_sleeping: Callable[[], bool] | None = None,
        is_estop: Callable[[], bool] | None = None,
        on_event: Callable[[str, Mapping[str, Any]], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._lock = threading.Lock()
        self._sleep_latch_path = Path(sleep_latch_path) if sleep_latch_path is not None else None
        self._is_sleeping_fn = is_sleeping
        self._is_estop_fn = is_estop
        self._on_event = on_event
        self._clock = clock
        self._services: dict[str, SupervisedService] = {}
        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None

    def set_sleep_latch(self, sleeping: bool, *, reason: str = "operator") -> None:
        if self._sleep_latch_path is None:
            return
        if sleeping:
            self._sleep_latch_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._sleep_latch_path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps({"sleeping": True, "reason": reason, "ts": round(time.time(), 3)}) + "\n",
                encoding="utf-8",
            )
            tmp.replace(self._sleep_latch_path)
        else:
            try:
                self._sleep_latch_path.unlink(missing_ok=True)
            except OSError as exc:
                logger.debug("set_sleep_latch: suppressed %s: %s", type(exc).__name__, exc)

    def is_sleep_latched(self) -> bool:
        if self._is_sleeping_fn is not None and self._is_sleeping_fn():
            return True
        if self._sleep_latch_path is not None and self._sleep_latch_path.is_file():
            try:
                data = json.loads(self._sleep_latch_path.read_text(encoding="utf-8"))
                return bool(data.get("sleeping", True))
            except Exception as exc:  # noqa: BLE001
                logger.debug("is_sleep_latched: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                return True
        return False

    def is_estop_latched(self) -> bool:
        return bool(self._is_estop_fn is not None and self._is_estop_fn())

    def register_service(
        self,
        name: str,
        *,
        is_healthy: Callable[[], bool],
        restart: Callable[[], bool],
        max_consecutive_restarts: int = 8,
        base_backoff_s: float = 1.0,
        max_backoff_s: float = 30.0,
    ) -> None:
        with self._lock:
            self._services[name] = SupervisedService(
                name=name,
                is_healthy=is_healthy,
                restart=restart,
                max_consecutive_restarts=max(1, int(max_consecutive_restarts)),
                base_backoff_s=max(0.1, float(base_backoff_s)),
                max_backoff_s=max(1.0, float(max_backoff_s)),
                last_healthy_at=self._clock(),
            )

    def tick_once(self, *, now: float | None = None) -> dict[str, Any]:
        ts = self._clock() if now is None else float(now)
        if self.is_estop_latched():
            return {"ok": True, "suppressed": "estop_latched", "restarted": []}
        if self.is_sleep_latched():
            return {"ok": True, "suppressed": "sleep_latched", "restarted": []}

        with self._lock:
            services = list(self._services.values())

        restarted: list[str] = []
        for svc in services:
            try:
                healthy = bool(svc.is_healthy())
            except Exception as exc:  # noqa: BLE001
                logger.debug("tick_once: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                healthy = False
                svc.last_error = f"health_check_error:{exc}"
            if healthy:
                svc.last_healthy_at = ts
                svc.consecutive_restarts = 0
                svc.paused = False
                svc.last_error = ""
                continue
            if svc.paused or ts < svc.next_retry_at:
                continue
            if svc.consecutive_restarts >= svc.max_consecutive_restarts:
                svc.paused = True
                svc.last_error = "max_consecutive_restarts_exceeded"
                continue
            try:
                ok = bool(svc.restart())
            except Exception as exc:  # noqa: BLE001
                logger.debug("tick_once: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                ok = False
                svc.last_error = f"restart_error:{exc}"
            svc.consecutive_restarts += 1
            svc.total_restarts += 1
            backoff = min(svc.max_backoff_s, svc.base_backoff_s * (2 ** min(svc.consecutive_restarts - 1, 5)))
            svc.next_retry_at = ts + backoff
            if ok:
                restarted.append(svc.name)
                if self._on_event is not None:
                    try:
                        self._on_event(
                            "droid.service_restarted",
                            {"service": svc.name, "total_restarts": svc.total_restarts, "ts": ts},
                        )
                    except Exception:  # noqa: BLE001
                        logger.debug("Suppressed exception", exc_info=True)
        return {"ok": True, "suppressed": None, "restarted": restarted}

    def start(self, *, interval_s: float = 3.0) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_ev.clear()

        def _loop() -> None:
            while not self._stop_ev.wait(max(0.25, float(interval_s))):
                self.tick_once()

        self._thread = threading.Thread(target=_loop, name="jaeger-sleep-aware-supervisor", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_ev.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def status(self) -> dict[str, Any]:
        with self._lock:
            svcs = {
                name: {
                    "total_restarts": s.total_restarts,
                    "consecutive_restarts": s.consecutive_restarts,
                    "paused": s.paused,
                    "last_error": s.last_error,
                }
                for name, s in self._services.items()
            }
        return {
            "sleep_latched": self.is_sleep_latched(),
            "estop_latched": self.is_estop_latched(),
            "services": svcs,
        }


def render_launchd_plist(
    *,
    label: str,
    program_arguments: list[str],
    working_directory: str | Path,
    log_dir: str | Path,
    env: Mapping[str, str] | None = None,
    throttle_interval_s: int = 5,
) -> str:
    """Render a clean macOS launchd user-agent plist for optional owner installation."""
    args_xml = "\n".join(f"        <string>{_xml_escape(str(a))}</string>" for a in program_arguments)
    env_items = {"PYTHONDONTWRITEBYTECODE": "1", **{str(k): str(v) for k, v in (env or {}).items()}}
    env_xml = "\n".join(
        f"        <key>{_xml_escape(k)}</key>\n        <string>{_xml_escape(v)}</string>"
        for k, v in sorted(env_items.items())
    )
    log_base = Path(log_dir)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0">\n'
        "<dict>\n"
        f"    <key>Label</key>\n    <string>{_xml_escape(label)}</string>\n"
        "    <key>ProgramArguments</key>\n    <array>\n"
        f"{args_xml}\n"
        "    </array>\n"
        f"    <key>WorkingDirectory</key>\n    <string>{_xml_escape(str(working_directory))}</string>\n"
        "    <key>EnvironmentVariables</key>\n    <dict>\n"
        f"{env_xml}\n"
        "    </dict>\n"
        "    <key>RunAtLoad</key>\n    <true/>\n"
        "    <key>KeepAlive</key>\n    <dict><key>SuccessfulExit</key><false/></dict>\n"
        f"    <key>ThrottleInterval</key>\n    <integer>{max(1, int(throttle_interval_s))}</integer>\n"
        f"    <key>StandardOutPath</key>\n    <string>{_xml_escape(str(log_base / f'{label}.out.log'))}</string>\n"
        f"    <key>StandardErrorPath</key>\n    <string>{_xml_escape(str(log_base / f'{label}.err.log'))}</string>\n"
        "</dict>\n"
        "</plist>\n"
    )


__all__ = [
    "BargeInFrame",
    "InterruptionCoordinator",
    "SleepAwareSupervisor",
    "SupervisedService",
    "render_launchd_plist",
]
