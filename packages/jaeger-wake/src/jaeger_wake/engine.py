"""Pre-STT offline wake-word engine and room-standby gate for JaegerAI.

Inspired by py-xiaozhi's Sherpa-ONNX keyword spotter and reachy-companion's wake-word
room-standby mode (clean-room standalone implementation with zero mandatory native deps).

Key behavior:
- ``mode="always_on"``: passes all audio straight to full-duplex STT (hands-free desk mode).
- ``mode="wake_word"``: keeps STT/LLM completely idle in noisy rooms until a pre-STT keyword
  fires, then opens a rolling ``active_window_s`` conversation window (refreshed on each turn)
  before smoothly returning to silent room standby.
"""

from __future__ import annotations

import logging
import os
import re
import struct
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class WakeDetection:
    detected: bool
    keyword: str = ""
    confidence: float = 0.0
    backend: str = "none"
    ts: float = 0.0
    latency_ms: float = 0.0


class WakeWordBackend(Protocol):
    name: str

    def feed_pcm16(self, pcm16: bytes, sample_rate: int = 16000) -> WakeDetection | None: ...

    def reset(self) -> None: ...


class SherpaOnnxWakeBackend:
    """Optional CPU-only Sherpa-ONNX streaming keyword spotter (~15 MB RAM, <10 ms)."""

    name = "sherpa_onnx"

    def __init__(
        self,
        *,
        model_dir: str | Path | None = None,
        keywords_file: str | Path | None = None,
        num_threads: int = 1,
        keywords_score: float = 1.5,
        keywords_threshold: float = 0.25,
    ) -> None:
        self._model_dir = Path(model_dir).expanduser() if model_dir else None
        self._keywords_file = Path(keywords_file).expanduser() if keywords_file else None
        self._spotter: Any = None
        self._stream: Any = None
        self._available = False
        self.last_error = ""
        self._load(num_threads=num_threads, keywords_score=keywords_score, keywords_threshold=keywords_threshold)

    @property
    def available(self) -> bool:
        return self._available

    def _load(self, *, num_threads: int, keywords_score: float, keywords_threshold: float) -> None:
        if self._model_dir is None or not self._model_dir.is_dir():
            self.last_error = "model_dir_missing"
            return
        try:
            import sherpa_onnx  # type: ignore[import-not-found]
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"sherpa_onnx_unavailable:{exc}"
            return
        encoder = next(self._model_dir.glob("*encoder*.onnx"), None)
        decoder = next(self._model_dir.glob("*decoder*.onnx"), None)
        joiner = next(self._model_dir.glob("*joiner*.onnx"), None)
        tokens = self._model_dir / "tokens.txt"
        kw_file = self._keywords_file or (self._model_dir / "keywords.txt")
        if not (encoder and decoder and joiner and tokens.is_file() and kw_file.is_file()):
            self.last_error = "sherpa_model_files_incomplete"
            return
        try:
            self._spotter = sherpa_onnx.KeywordSpotter(
                tokens=str(tokens),
                encoder=str(encoder),
                decoder=str(decoder),
                joiner=str(joiner),
                num_threads=max(1, int(num_threads)),
                keywords_file=str(kw_file),
                keywords_score=float(keywords_score),
                keywords_threshold=float(keywords_threshold),
                provider="cpu",
            )
            self._stream = self._spotter.create_stream()
            self._available = True
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"sherpa_init_failed:{exc}"

    def feed_pcm16(self, pcm16: bytes, sample_rate: int = 16000) -> WakeDetection | None:
        if not self._available or self._spotter is None or self._stream is None or not pcm16:
            return None
        t0 = time.monotonic()
        n = len(pcm16) // 2
        if n <= 0:
            return None
        samples = [s / 32768.0 for s in struct.unpack(f"<{n}h", pcm16[: n * 2])]
        self._stream.accept_waveform(int(sample_rate), samples)
        while self._spotter.is_ready(self._stream):
            self._spotter.decode_stream(self._stream)
        kw = str(self._spotter.get_result(self._stream) or "").strip()
        if kw:
            self._spotter.reset_stream(self._stream)
            return WakeDetection(
                detected=True,
                keyword=kw,
                confidence=1.0,
                backend=self.name,
                ts=time.monotonic(),
                latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
            )
        return None

    def reset(self) -> None:
        if self._available and self._spotter is not None and self._stream is not None:
            self._spotter.reset_stream(self._stream)


class OpenWakeWordBackend:
    """Optional OpenWakeWord ONNX backend for custom wake phrases."""

    name = "openwakeword"

    def __init__(
        self,
        *,
        model_paths: Iterable[str | Path] = (),
        threshold: float = 0.55,
    ) -> None:
        self._threshold = max(0.1, min(0.99, float(threshold)))
        self._model: Any = None
        self._available = False
        self.last_error = ""
        paths = [str(Path(p).expanduser()) for p in model_paths if Path(p).expanduser().is_file()]
        try:
            from openwakeword.model import Model  # type: ignore[import-not-found]

            self._model = Model(wakeword_models=paths) if paths else Model()
            self._available = True
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"openwakeword_unavailable:{exc}"

    @property
    def available(self) -> bool:
        return self._available

    def feed_pcm16(self, pcm16: bytes, sample_rate: int = 16000) -> WakeDetection | None:
        if not self._available or self._model is None or not pcm16 or sample_rate != 16000:
            return None
        t0 = time.monotonic()
        try:
            import numpy as np  # type: ignore[import-not-found]

            arr = np.frombuffer(pcm16, dtype="<i2")
            scores = self._model.predict(arr)
            if isinstance(scores, dict):
                for name, score in scores.items():
                    val = float(score)
                    if val >= self._threshold:
                        self._model.reset()
                        return WakeDetection(
                            detected=True,
                            keyword=str(name),
                            confidence=round(val, 3),
                            backend=self.name,
                            ts=time.monotonic(),
                            latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
                        )
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)
        return None

    def reset(self) -> None:
        if self._model is not None and hasattr(self._model, "reset"):
            self._model.reset()


class CallbackWakeBackend:
    """Pluggable/deterministic wake-word detector backend (great for tests and custom models)."""

    name = "callback"

    def __init__(self, detector: Callable[[bytes, int], tuple[str, float] | None]) -> None:
        self._detector = detector

    def feed_pcm16(self, pcm16: bytes, sample_rate: int = 16000) -> WakeDetection | None:
        t0 = time.monotonic()
        hit = self._detector(pcm16, sample_rate)
        if not hit:
            return None
        kw, conf = hit
        return WakeDetection(
            detected=True,
            keyword=str(kw),
            confidence=float(conf),
            backend=self.name,
            ts=time.monotonic(),
            latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
        )

    def reset(self) -> None:
        return None


def build_default_backend(
    *,
    model_dir: str | Path | None = None,
    phrases: Iterable[str] | None = None,
    include_mlx: bool = True,
) -> WakeWordBackend | None:
    """Auto-discover the best available local pre-STT wake backend without failing if uninstalled."""
    env_dir = (os.environ.get("JAEGER_WAKE_MODEL_DIR") or "").strip()
    cand_dir = Path(model_dir or env_dir or Path.home() / ".jaeger/models/wake").expanduser()
    sherpa = SherpaOnnxWakeBackend(model_dir=cand_dir)
    if sherpa.available:
        return sherpa
    oww = OpenWakeWordBackend()
    if oww.available:
        return oww
    if include_mlx:
        from .mlx_keyword import DEFAULT_WAKE_PHRASES, MlxKeywordWakeBackend

        mlx_wake = MlxKeywordWakeBackend(phrases=phrases or DEFAULT_WAKE_PHRASES)
        if mlx_wake.available:
            return mlx_wake
    return None


class WakeWordGate:
    """Thread-safe room-standby vs active-conversation gate backed by pre-STT wake detection.

    Modes:
    - ``"always_on"``: every utterance passes straight through (no wake word required).
    - ``"wake_word"``: suppresses room chatter in ``standby`` until either a pre-STT keyword
      fires or ``check_transcript_alias`` matches a configured alias; opens a rolling
      ``active_window_s`` conversation window so follow-up replies stay natural.
    """

    def __init__(
        self,
        *,
        mode: str = "always_on",
        backend: WakeWordBackend | None = None,
        aliases: Iterable[str] = ("jaeger", "droid", "assistant"),
        active_window_s: float = 30.0,
        cooldown_s: float = 1.5,
        on_wake: Callable[[WakeDetection], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if mode not in ("always_on", "wake_word"):
            raise ValueError(f"mode must be 'always_on' or 'wake_word', got {mode!r}")
        self._lock = threading.Lock()
        self._backend_lock = threading.Lock()
        self._mode = mode
        self._backend = backend
        self._aliases = tuple(sorted({a.strip().lower() for a in aliases if a and a.strip()}))
        self._active_window_s = max(5.0, float(active_window_s))
        self._cooldown_s = max(0.2, float(cooldown_s))
        self._on_wake = on_wake
        self._clock = clock
        self._active_until = -1e9
        self._last_wake_at = -1e9
        self._last_detection: WakeDetection | None = None
        self.wake_hits = 0
        self.standby_drops = 0

    @property
    def mode(self) -> str:
        with self._lock:
            return self._mode

    def set_mode(self, mode: str) -> str:
        if mode not in ("always_on", "wake_word"):
            raise ValueError(f"mode must be 'always_on' or 'wake_word', got {mode!r}")
        backend = None
        with self._lock:
            self._mode = mode
            if mode == "wake_word":
                self._active_until = -1e9
                backend = self._backend
        if backend is not None:
            with self._backend_lock:
                backend.reset()
        return mode

    def set_aliases(self, aliases: Iterable[str]) -> tuple[str, ...]:
        cleaned = tuple(sorted({a.strip().lower() for a in aliases if a and a.strip()}))
        with self._lock:
            self._aliases = cleaned or ("jaeger", "droid", "assistant")
            return self._aliases

    def is_awake_for_speech(self, *, now: float | None = None) -> bool:
        ts = self._clock() if now is None else float(now)
        with self._lock:
            if self._mode == "always_on":
                return True
            return ts <= self._active_until

    def touch_activity(self, *, now: float | None = None, extend_s: float | None = None) -> float:
        """Keep an open wake conversation alive across multi-turn back-and-forth."""
        ts = self._clock() if now is None else float(now)
        win = self._active_window_s if extend_s is None else max(2.0, float(extend_s))
        with self._lock:
            self._active_until = max(self._active_until, ts + win)
            return self._active_until

    def force_standby(self) -> None:
        with self._lock:
            self._active_until = -1e9
            backend = self._backend
        if backend is not None:
            with self._backend_lock:
                backend.reset()

    def process_audio_chunk(
        self,
        pcm16: bytes,
        *,
        sample_rate: int = 16000,
        now: float | None = None,
    ) -> WakeDetection | None:
        """Feed streaming 16 kHz PCM16 audio into the pre-STT wake backend when in room standby."""
        ts = self._clock() if now is None else float(now)
        with self._lock:
            if self._mode == "always_on" or self._backend is None:
                return None
            if (ts - self._last_wake_at) < self._cooldown_s:
                return None
            backend = self._backend
        with self._backend_lock:
            det = backend.feed_pcm16(pcm16, sample_rate=sample_rate)
        if det is None or not det.detected:
            return None
        with self._lock:
            self._last_wake_at = ts
            self._active_until = ts + self._active_window_s
            self._last_detection = det
            self.wake_hits += 1
            cb = self._on_wake
        if cb is not None:
            try:
                cb(det)
            except Exception:
                logger.debug("Suppressed exception", exc_info=True)
        return det

    def check_transcript_alias(self, text: str, *, now: float | None = None) -> tuple[bool, str]:
        """Post-STT alias fallback when no native pre-STT ONNX model is loaded.

        Returns ``(accepted, stripped_text)``. In ``always_on`` mode or an active conversation
        window, returns ``(True, text)`` unchanged.
        """
        cleaned = (text or "").strip()
        if not cleaned:
            return False, ""
        ts = self._clock() if now is None else float(now)
        with self._lock:
            if self._mode == "always_on":
                return True, cleaned
            if ts <= self._active_until:
                self._active_until = ts + self._active_window_s
                return True, cleaned
            aliases = self._aliases

        lower = cleaned.lower()
        for alias in aliases:
            pattern = rf"^(?:(?:hey|ok|okay|hi|yo)[,\s]+)?{re.escape(alias)}(?:[\s,!?:.\-]+|$)"
            m = re.match(pattern, lower)
            if m:
                rest = cleaned[m.end() :].strip()
                det = WakeDetection(
                    detected=True,
                    keyword=alias,
                    confidence=1.0,
                    backend="transcript_alias",
                    ts=ts,
                )
                with self._lock:
                    self._last_wake_at = ts
                    self._active_until = ts + self._active_window_s
                    self._last_detection = det
                    self.wake_hits += 1
                    cb = self._on_wake
                if cb is not None:
                    try:
                        cb(det)
                    except Exception:
                        logger.debug("Suppressed exception", exc_info=True)
                return True, rest or cleaned
        with self._lock:
            self.standby_drops += 1
        return False, ""

    def status(self, *, now: float | None = None) -> dict[str, Any]:
        ts = self._clock() if now is None else float(now)
        with self._lock:
            active_rem = max(0.0, round(self._active_until - ts, 2)) if self._active_until > ts else 0.0
            return {
                "mode": self._mode,
                "backend": self._backend.name if self._backend is not None else "transcript_alias",
                "pre_stt_ready": self._backend is not None,
                "awake_for_speech": self._mode == "always_on" or active_rem > 0.0,
                "active_remaining_s": active_rem,
                "active_window_s": self._active_window_s,
                "aliases": list(self._aliases),
                "wake_hits": self.wake_hits,
                "standby_drops": self.standby_drops,
                "last_keyword": self._last_detection.keyword if self._last_detection else "",
            }


__all__ = [
    "CallbackWakeBackend",
    "OpenWakeWordBackend",
    "SherpaOnnxWakeBackend",
    "WakeDetection",
    "WakeWordBackend",
    "WakeWordGate",
    "build_default_backend",
]
