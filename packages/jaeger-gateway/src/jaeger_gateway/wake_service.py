"""Gateway WakeWordService wiring rt.wake_backend (MLX Whisper tiny.en) to the shared VoiceSessionHub."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from aiohttp import web

from .voice_session_hub import VoiceSessionHub

logger = logging.getLogger(__name__)

WAKE_SERVICE_KEY: web.AppKey[WakeWordService] = web.AppKey("wake_word_service", object)  # type: ignore[arg-type]


def _load_default_wake_backend() -> Any | None:
    try:
        from jaeger_wake import build_default_backend

        return build_default_backend()
    except ImportError:
        logger.debug("jaeger_wake optional package not installed", exc_info=True)
        return None


class WakeWordService:
    """Streams 16 kHz PCM16 audio into the local MLX wake backend and emits voice.wake_detected."""

    def __init__(
        self,
        *,
        backend: Any | None = None,
        hub: VoiceSessionHub | None = None,
        on_wake: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._backend = backend if backend is not None else _load_default_wake_backend()
        self._hub = hub
        self._on_wake = on_wake
        self._lock = threading.RLock()
        self._detections: int = 0
        self._last_detection: dict[str, Any] | None = None

    @property
    def available(self) -> bool:
        return self._backend is not None and bool(getattr(self._backend, "available", True))

    def process_pcm16(self, pcm16: bytes, *, sample_rate: int = 16000) -> dict[str, Any] | None:
        if not pcm16 or self._backend is None:
            return None
        with self._lock:
            det = self._backend.feed_pcm16(pcm16, sample_rate=sample_rate)
        if det is None or not det.detected:
            return None
        event_payload: dict[str, Any] = {
            "event": "voice.wake_detected",
            "keyword": det.keyword,
            "confidence": det.confidence,
            "backend": det.backend,
            "latency_ms": det.latency_ms,
            "ts": det.ts or time.time(),
        }
        if self._hub is not None:
            session, joined = self._hub.open_session(door="wake")
            event_payload["voice_session_id"] = session.voice_session_id
            event_payload["session_id"] = session.session_id
            event_payload["generation"] = session.generation
            event_payload["joined"] = joined
        with self._lock:
            self._detections += 1
            self._last_detection = dict(event_payload)
        if self._on_wake is not None:
            self._on_wake(event_payload)
        return event_payload

    def reset(self) -> None:
        if self._backend is not None:
            with self._lock:
                self._backend.reset()

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "ok": True,
                "available": self.available,
                "backend": getattr(self._backend, "name", "none") if self._backend is not None else "none",
                "phrases": list(getattr(self._backend, "phrases", ())) if self._backend is not None else [],
                "detections": self._detections,
                "last_detection": dict(self._last_detection) if self._last_detection else None,
            }


def ensure_wake_service(
    app: web.Application,
    *,
    backend: Any | None = None,
    hub: VoiceSessionHub | None = None,
    on_wake: Callable[[dict[str, Any]], None] | None = None,
) -> WakeWordService:
    existing = app.get(WAKE_SERVICE_KEY)
    if existing is not None:
        return existing
    svc = WakeWordService(backend=backend, hub=hub, on_wake=on_wake)
    app[WAKE_SERVICE_KEY] = svc
    return svc


__all__ = [
    "WAKE_SERVICE_KEY",
    "WakeWordService",
    "ensure_wake_service",
]
