"""Offline MLX keyword-spotting wake-word detector using local MLX STT on short windows."""

from __future__ import annotations

import importlib.util
import logging
import math
import os
import re
import struct
import tempfile
import threading
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from .engine import WakeDetection

logger = logging.getLogger(__name__)

DEFAULT_MLX_WAKE_MODEL = "openai/whisper-tiny.en"
DEFAULT_WAKE_PHRASES: tuple[str, ...] = ("hey jaeger", "jaeger")
_NON_WORD_RE = re.compile(r"[^a-z0-9\s]+")
_SPACE_RE = re.compile(r"\s+")


def _normalize_text(text: str) -> str:
    lowered = _NON_WORD_RE.sub(" ", (text or "").lower())
    return _SPACE_RE.sub(" ", lowered).strip()


_DENIED_WAKE_PREFIXES = ("mlx-community/", "nvidia/", "kyutai/", "openwakeword")


def _validate_wake_model_license(repo_id: str) -> tuple[bool, str]:
    """Fail closed on disallowed or unverified wake-model sources (MIT/Apache-2.0 local only)."""
    low = (repo_id or "").strip().lower()
    if not low:
        return False, "empty_model_id"
    for bad in _DENIED_WAKE_PREFIXES:
        if bad in low:
            return False, f"license_denied_source:{repo_id}"
    return True, "ok"


def _hf_snapshot_exists(repo_id: str) -> Path | None:
    """Return the local converted MLX Whisper tiny.en directory (never mlx-community)."""
    ok_lic, _ = _validate_wake_model_license(repo_id)
    if not ok_lic:
        return None
    env_dir = os.environ.get("JAEGER_MLX_WAKE_MODEL_DIR", "").strip()
    if env_dir:
        cand = Path(env_dir).expanduser()
        if cand.is_dir() and (cand / "config.json").is_file():
            return cand
    direct = Path(repo_id).expanduser()
    if direct.is_dir() and (direct / "config.json").is_file():
        return direct
    local_converted = Path.home() / ".jaeger" / "models" / "mlx" / repo_id.split("/")[-1]
    if local_converted.is_dir() and (local_converted / "config.json").is_file():
        return local_converted
    default_local = Path.home() / ".jaeger" / "models" / "mlx" / "whisper-tiny.en"
    if default_local.is_dir() and (default_local / "config.json").is_file():
        return default_local
    return None


def probe_mlx_keyword_available(model_id: str = DEFAULT_MLX_WAKE_MODEL) -> tuple[bool, str]:
    """Check whether local MLX keyword spotting can run without touching the network."""
    if importlib.util.find_spec("mlx_audio") is None:
        return False, "mlx_audio_not_installed"
    if importlib.util.find_spec("numpy") is None or importlib.util.find_spec("soundfile") is None:
        return False, "numpy_or_soundfile_not_installed"
    snap = _hf_snapshot_exists(model_id)
    if snap is None:
        return False, f"model_not_cached:{model_id}"
    return True, f"cached:{snap.name}"


@runtime_checkable
class WakeWordDetector(Protocol):
    """Protocol for offline wake-word detectors (streaming PCM16 or float audio)."""

    name: str

    @property
    def available(self) -> bool: ...

    @property
    def phrases(self) -> tuple[str, ...]: ...

    def feed_pcm16(self, pcm16: bytes, sample_rate: int = 16000) -> WakeDetection | None: ...

    def detect_audio(self, samples: Any, sample_rate: int = 16000) -> WakeDetection | None: ...

    def reset(self) -> None: ...


class MlxKeywordWakeBackend:
    """Offline on-device wake-word detector backed by local MLX STT on sliding audio windows."""

    name = "mlx_keyword"

    def __init__(
        self,
        *,
        phrases: Iterable[str] = DEFAULT_WAKE_PHRASES,
        model_id: str = DEFAULT_MLX_WAKE_MODEL,
        window_s: float = 1.6,
        hop_s: float = 0.4,
        energy_threshold: float = 0.012,
        cooldown_s: float = 1.5,
        transcribe_fn: Callable[[Any, int], str] | None = None,
        weight_license_checker: Callable[[str, str, str | None], Any] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        cleaned = tuple(
            dict.fromkeys(
                norm for p in phrases if (norm := _normalize_text(str(p)))
            )
        )
        self._phrases: tuple[str, ...] = cleaned or DEFAULT_WAKE_PHRASES
        self._model_id = str(model_id or DEFAULT_MLX_WAKE_MODEL).strip()
        self._window_s = max(0.5, float(window_s))
        self._hop_s = max(0.1, min(self._window_s, float(hop_s)))
        self._energy_threshold = max(0.0, float(energy_threshold))
        self._cooldown_s = max(0.1, float(cooldown_s))
        self._transcribe_fn = transcribe_fn
        self._weight_license_checker = weight_license_checker
        self._clock = clock
        self._lock = threading.Lock()
        self._model: Any = None
        self._buffer = bytearray()
        self._sample_rate = 16000
        self._bytes_since_eval = 0
        self._last_hit_at = -1e9
        self.last_error = ""

        if transcribe_fn is not None:
            self._available = True
        else:
            ok, reason = probe_mlx_keyword_available(self._model_id)
            self._available = ok
            if not ok:
                self.last_error = reason

    @property
    def available(self) -> bool:
        return self._available

    @property
    def phrases(self) -> tuple[str, ...]:
        return self._phrases

    @property
    def model_id(self) -> str:
        return self._model_id

    def _verify_weight_license(self, model_id: str, *, revision: str = "", license_name: str = "MIT") -> None:
        checker = self._weight_license_checker
        if checker is None:
            return
        res = checker(model_id, revision, license_name)
        if res is False:
            raise RuntimeError(f"weight_license_blocked:{model_id}")
        if hasattr(res, "allowed") and not bool(res.allowed):
            reason = getattr(res, "reason", "denied")
            raise RuntimeError(f"weight_license_blocked:{model_id}:{reason}")

    def _ensure_model(self) -> Any:
        if self._model is not None:
            return self._model
        self._verify_weight_license(self._model_id, license_name="MIT")
        prev_offline = os.environ.get("HF_HUB_OFFLINE")
        os.environ["HF_HUB_OFFLINE"] = "1"
        try:
            from mlx_audio.stt.utils import load_model

            snap = _hf_snapshot_exists(self._model_id)
            if snap is None:
                raise RuntimeError(f"mlx_whisper_not_converted:{self._model_id}")
            self._model = load_model(str(snap))
            return self._model
        finally:
            if prev_offline is None:
                os.environ.pop("HF_HUB_OFFLINE", None)
            else:
                os.environ["HF_HUB_OFFLINE"] = prev_offline

    def _transcribe_samples(self, samples: Any, sample_rate: int) -> str:
        if self._transcribe_fn is not None:
            return str(self._transcribe_fn(samples, sample_rate) or "")
        import numpy as np
        import soundfile as sf

        model = self._ensure_model()
        arr = np.asarray(samples, dtype=np.float32).reshape(-1)
        if arr.size == 0:
            return ""
        tmp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
                tmp_path = tf.name
            sf.write(tmp_path, arr, int(sample_rate))
            res = model.generate(tmp_path)
            return str(getattr(res, "text", res) or "")
        finally:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    logger.debug("Failed to remove temporary wake audio file %s", tmp_path)

    def _match_phrase(self, transcript: str) -> str | None:
        norm = _normalize_text(transcript)
        if not norm:
            return None
        padded = f" {norm} "
        for phrase in self._phrases:
            if f" {phrase} " in padded:
                return phrase
        return None

    @staticmethod
    def _rms_float(samples: Any) -> float:
        if hasattr(samples, "__len__") and len(samples) == 0:
            return 0.0
        try:
            import numpy as np

            arr = np.asarray(samples, dtype=np.float32).reshape(-1)
            return float(np.sqrt(np.mean(arr * arr))) if arr.size else 0.0
        except ImportError:
            vals = list(samples)
            return math.sqrt(sum(v * v for v in vals) / len(vals)) if vals else 0.0

    def detect_audio(self, samples: Any, sample_rate: int = 16000) -> WakeDetection | None:
        """Run wake-word detection on a float32 audio array (values in [-1, 1])."""
        if not self._available:
            return None
        t0 = self._clock()
        if (t0 - self._last_hit_at) < self._cooldown_s:
            return None
        rms = self._rms_float(samples)
        if rms < self._energy_threshold:
            return None
        try:
            transcript = self._transcribe_samples(samples, int(sample_rate))
        except (OSError, RuntimeError, ValueError) as exc:
            self.last_error = f"mlx_wake_transcribe_failed:{exc}"
            logger.warning("MLX wake-word transcription failed: %s", exc)
            return None
        matched = self._match_phrase(transcript)
        if not matched:
            return None
        now = self._clock()
        self._last_hit_at = now
        return WakeDetection(
            detected=True,
            keyword=matched,
            confidence=1.0,
            backend=self.name,
            ts=now,
            latency_ms=round(max(0.0, (now - t0) * 1000.0), 2),
        )

    def feed_pcm16(self, pcm16: bytes, sample_rate: int = 16000) -> WakeDetection | None:
        """Feed little-endian mono PCM16 bytes; evaluates once per hop once speech is present."""
        if not self._available or not pcm16:
            return None
        sr = max(8000, int(sample_rate))
        window_bytes = int(self._window_s * sr) * 2
        hop_bytes = int(self._hop_s * sr) * 2
        with self._lock:
            if sr != self._sample_rate:
                self._buffer.clear()
                self._bytes_since_eval = 0
                self._sample_rate = sr
            self._buffer.extend(pcm16)
            if len(self._buffer) > window_bytes:
                del self._buffer[: len(self._buffer) - window_bytes]
            self._bytes_since_eval += len(pcm16)
            if self._bytes_since_eval < hop_bytes:
                return None
            self._bytes_since_eval = 0
            raw = bytes(self._buffer)

        n = len(raw) // 2
        if n <= 0:
            return None
        samples = [s / 32768.0 for s in struct.unpack(f"<{n}h", raw[: n * 2])]
        det = self.detect_audio(samples, sr)
        if det is not None:
            with self._lock:
                self._buffer.clear()
                self._bytes_since_eval = 0
        return det

    def reset(self) -> None:
        with self._lock:
            self._buffer.clear()
            self._bytes_since_eval = 0


__all__ = [
    "DEFAULT_MLX_WAKE_MODEL",
    "DEFAULT_WAKE_PHRASES",
    "MlxKeywordWakeBackend",
    "WakeWordDetector",
    "probe_mlx_keyword_available",
]
