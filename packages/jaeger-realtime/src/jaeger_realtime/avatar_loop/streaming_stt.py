"""Avatar Home streaming STT wrapper: local MLX Whisper base.en primary, optional English MLX Moonshine.

Reuses jaeger_realtime.streaming_stt.ChunkedMlxWhisperStreamer.
Enforces zero mlx-community Whisper downloads and zero ONNX / Ollama usage.
"""

from __future__ import annotations

import logging
import os
import tempfile
import time
import wave
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from ..streaming_stt import (
    DEFAULT_STREAMING_STT_MODEL_NAME,
    ChunkedMlxWhisperStreamer,
    StreamingPartial,
    resolve_local_mlx_whisper_dir,
)

logger = logging.getLogger(__name__)

SttBackendKind = Literal["whisper", "moonshine"]
WeightLicenseChecker = Callable[[str, str, str | None], Any]


def _reject_disallowed_whisper_source(model_override: str | Path | None) -> None:
    raw = str(model_override or os.environ.get("JAEGER_MLX_STT_MODEL") or "").strip().lower()
    if "mlx-community" in raw:
        raise ValueError(f"Disallowed Whisper source (must use local converted OpenAI MIT weights): {raw}")


def _check_license(
    checker: WeightLicenseChecker | None,
    model_id: str,
    license_name: str,
) -> None:
    if checker is None:
        return
    res = checker(model_id, "", license_name)
    if res is False:
        raise RuntimeError(f"weight_license_blocked:{model_id}")
    if hasattr(res, "allowed") and not bool(res.allowed):
        reason = getattr(res, "reason", "denied")
        raise RuntimeError(f"weight_license_blocked:{model_id}:{reason}")


@dataclass(frozen=True, slots=True)
class AvatarSttPartial:
    """Streaming STT partial or final result with measured latency."""

    confirmed_text: str
    unconfirmed_text: str
    full_text: str
    is_final: bool
    latency_ms: float
    audio_seconds: float
    backend: SttBackendKind
    model_id: str

    def to_transcript_event(self) -> dict[str, Any]:
        return {
            "event_type": "avatar.transcript",
            "role": "user",
            "text": self.full_text,
            "final": self.is_final,
            "confirmed_text": self.confirmed_text,
            "unconfirmed_text": self.unconfirmed_text,
            "latency_ms": self.latency_ms,
        }


class AvatarStreamingStt:
    """Chunked streaming STT for Avatar Home (local MLX Whisper base.en or English MLX Moonshine)."""

    def __init__(
        self,
        *,
        backend: SttBackendKind = "whisper",
        sample_rate: int = 16000,
        chunk_interval_ms: int = 500,
        model_dir: str | Path | None = None,
        transcribe_fn: Callable[[bytes, int], str] | None = None,
        weight_license_checker: WeightLicenseChecker | None = None,
    ) -> None:
        self.backend: SttBackendKind = backend
        self.sample_rate = max(8000, int(sample_rate))
        self.chunk_interval_ms = max(100, int(chunk_interval_ms))
        self._weight_license_checker = weight_license_checker
        self._license_checked = False

        if backend == "whisper":
            _reject_disallowed_whisper_source(model_dir)
            resolved = resolve_local_mlx_whisper_dir(model_dir)
            self._model_id = str(resolved) if resolved is not None else f"openai/{DEFAULT_STREAMING_STT_MODEL_NAME}"
            self._streamer = ChunkedMlxWhisperStreamer(
                sample_rate=self.sample_rate,
                chunk_interval_ms=self.chunk_interval_ms,
                model_dir=model_dir,
                transcribe_fn=transcribe_fn,
            )
        elif backend == "moonshine":
            self._model_id = str(model_dir or "UsefulSensors/moonshine")
            if "mlx-community" in self._model_id.lower():
                raise ValueError(f"Disallowed Moonshine source: {self._model_id}")
            moonshine_fn = transcribe_fn or self._build_moonshine_mlx_fn(self._model_id)
            self._streamer = ChunkedMlxWhisperStreamer(
                sample_rate=self.sample_rate,
                chunk_interval_ms=self.chunk_interval_ms,
                transcribe_fn=moonshine_fn,
            )
        else:
            raise ValueError(f"Unsupported AvatarStreamingStt backend: {backend}")

    def _build_moonshine_mlx_fn(self, model_id: str) -> Callable[[bytes, int], str]:
        model_holder: dict[str, Any] = {"model": None}

        def _transcribe(pcm16: bytes, sr: int) -> str:
            fd, wav_path = tempfile.mkstemp(prefix="jaeger_moonshine_mlx_", suffix=".wav")
            os.close(fd)
            try:
                with wave.open(wav_path, "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(sr)
                    wf.writeframes(pcm16)
                if model_holder["model"] is None:
                    from mlx_audio.stt.utils import load_model

                    model_holder["model"] = load_model(model_id)
                res = model_holder["model"].generate(wav_path)
                return str(getattr(res, "text", res) or "").strip()
            finally:
                try:
                    os.unlink(wav_path)
                except OSError:
                    logger.debug("Failed to unlink temp Moonshine wav %s", wav_path)

        return _transcribe

    def _ensure_license(self) -> None:
        if self._license_checked:
            return
        lic = "MIT"
        _check_license(self._weight_license_checker, self._model_id, lic)
        self._license_checked = True

    @property
    def first_partial_ms(self) -> float | None:
        return self._streamer.first_partial_ms

    @property
    def available(self) -> bool:
        return self._streamer.available

    @property
    def model_id(self) -> str:
        return self._model_id

    def reset(self) -> None:
        self._streamer.reset()

    def _wrap(self, partial: StreamingPartial) -> AvatarSttPartial:
        return AvatarSttPartial(
            confirmed_text=partial.confirmed_text,
            unconfirmed_text=partial.unconfirmed_text,
            full_text=partial.full_text,
            is_final=partial.is_final,
            latency_ms=partial.latency_ms,
            audio_seconds=partial.audio_seconds,
            backend=self.backend,
            model_id=self._model_id,
        )

    def feed_pcm16(self, pcm16: bytes) -> AvatarSttPartial | None:
        """Feed 16 kHz mono PCM16 bytes and return a LocalAgreement-2 partial when ready."""
        self._ensure_license()
        t0 = time.monotonic()
        res = self._streamer.feed_pcm16(pcm16)
        if res is None:
            return None
        _ = t0
        return self._wrap(res)

    def finalize(self) -> AvatarSttPartial:
        """Finalize the current utterance and commit the complete transcript."""
        self._ensure_license()
        return self._wrap(self._streamer.finalize())


__all__ = [
    "AvatarStreamingStt",
    "AvatarSttPartial",
    "SttBackendKind",
]
