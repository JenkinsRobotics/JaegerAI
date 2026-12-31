"""Chunked streaming MLX Whisper STT with LocalAgreement-2 prefix commitment.

Reuses model-resolution conventions from jaeger-module-whisper (models.py),
MLX Whisper transcription flow from jaeger-module-omni (lyra_whisper_mlx.py),
and the LocalAgreement-2 longest-common-word-prefix commitment rule from
jaeger-whisper-stt (local_agreement/pipeline.py).

All components are permissive (OpenAI Whisper MIT, mlx-audio MIT, energy VAD).
Silero VAD MLX is intentionally not used until its MLX conversion license is confirmed.
"""

from __future__ import annotations

import logging
import math
import os
import re
import struct
import tempfile
import threading
import time
import wave
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_STREAMING_STT_MODEL_NAME = "whisper-base.en"
_TOKEN_SPLIT_RE = re.compile(r"\s+")
_PUNCT_STRIP_RE = re.compile(r"^[^\w']+|[^\w']+$")


def resolve_local_mlx_whisper_dir(model_override: str | Path | None = None) -> Path | None:
    """Resolve a locally converted MLX Whisper directory (never mlx-community downloads)."""
    candidates: list[Path] = []
    if model_override:
        candidates.append(Path(model_override).expanduser())
    env_model = (os.environ.get("JAEGER_MLX_STT_MODEL") or "").strip()
    if env_model:
        p = Path(env_model).expanduser()
        candidates.append(p)
        if not p.is_dir():
            candidates.append(Path.home() / ".jaeger" / "models" / "mlx" / env_model.split("/")[-1])
    candidates.append(Path.home() / ".jaeger" / "models" / "mlx" / DEFAULT_STREAMING_STT_MODEL_NAME)
    candidates.append(Path.home() / ".jaeger" / "models" / "mlx" / "whisper-base")
    for cand in candidates:
        if cand.is_dir() and (cand / "config.json").is_file():
            return cand
    return None


def _pcm16_rms(pcm16: bytes) -> float:
    n = len(pcm16) // 2
    if n <= 0:
        return 0.0
    samples = struct.unpack(f"<{n}h", pcm16[: n * 2])
    acc = sum(s * s for s in samples)
    return math.sqrt(acc / n) / 32768.0


def _norm_token(tok: str) -> str:
    return _PUNCT_STRIP_RE.sub("", tok.lower())


def longest_common_word_prefix(prev_text: str, curr_text: str) -> list[str]:
    """Return the longest common leading word sequence between two consecutive hypotheses."""
    prev_words = [w for w in _TOKEN_SPLIT_RE.split(prev_text.strip()) if w]
    curr_words = [w for w in _TOKEN_SPLIT_RE.split(curr_text.strip()) if w]
    agreed: list[str] = []
    for pw, cw in zip(prev_words, curr_words, strict=False):
        if _norm_token(pw) == _norm_token(cw) and _norm_token(cw):
            agreed.append(cw)
        else:
            break
    return agreed


@dataclass(frozen=True, slots=True)
class StreamingPartial:
    """Result emitted by a chunked LocalAgreement-2 transcription step."""

    confirmed_text: str
    unconfirmed_text: str
    full_text: str
    is_final: bool
    latency_ms: float
    audio_seconds: float
    model_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "confirmed_text": self.confirmed_text,
            "unconfirmed_text": self.unconfirmed_text,
            "full_text": self.full_text,
            "is_final": self.is_final,
            "latency_ms": self.latency_ms,
            "audio_seconds": self.audio_seconds,
            "model_id": self.model_id,
        }


class LocalAgreement2Tracker:
    """Commit a word prefix once two consecutive Whisper hypotheses agree on it."""

    def __init__(self) -> None:
        self._prev_hypothesis: str = ""
        self._confirmed_words: list[str] = []

    @property
    def confirmed_text(self) -> str:
        return " ".join(self._confirmed_words)

    def reset(self) -> None:
        self._prev_hypothesis = ""
        self._confirmed_words = []

    def update(self, hypothesis: str) -> tuple[str, str]:
        """Update with a new full-window hypothesis and return (confirmed, unconfirmed)."""
        hyp = hypothesis.strip()
        if not hyp:
            return self.confirmed_text, ""
        curr_words = [w for w in _TOKEN_SPLIT_RE.split(hyp) if w]
        if self._prev_hypothesis:
            agreed = longest_common_word_prefix(self._prev_hypothesis, hyp)
            if len(agreed) > len(self._confirmed_words):
                self._confirmed_words = agreed
        self._prev_hypothesis = hyp
        unconfirmed_words = curr_words[len(self._confirmed_words) :]
        return self.confirmed_text, " ".join(unconfirmed_words)

    def finalize(self, final_hypothesis: str) -> tuple[str, str]:
        """Commit the entire final hypothesis when the turn ends."""
        hyp = final_hypothesis.strip()
        if hyp:
            self._confirmed_words = [w for w in _TOKEN_SPLIT_RE.split(hyp) if w]
        self._prev_hypothesis = hyp
        return self.confirmed_text, ""


class _MlxWhisperRunner:
    """Cached lazy loader for local MLX Whisper via mlx_audio.stt.utils."""

    def __init__(self, model_dir: Path) -> None:
        self.model_dir = model_dir
        self._lock = threading.Lock()
        self._model: Any = None

    def transcribe_pcm16(self, pcm16: bytes, sample_rate: int = 16000) -> str:
        fd, wav_path = tempfile.mkstemp(prefix="jaeger_stream_stt_", suffix=".wav")
        os.close(fd)
        try:
            with wave.open(wav_path, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sample_rate)
                wf.writeframes(pcm16)
            with self._lock:
                if self._model is None:
                    from mlx_audio.stt.utils import load_model

                    self._model = load_model(str(self.model_dir))
                result = self._model.generate(wav_path)
            return str(getattr(result, "text", result) or "").strip()
        finally:
            try:
                os.unlink(wav_path)
            except OSError:
                logger.debug("Failed to unlink temp streaming STT wav %s", wav_path)


class ChunkedMlxWhisperStreamer:
    """Buffered 16 kHz PCM16 streaming STT with energy VAD + LocalAgreement-2 on MLX Whisper."""

    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        chunk_interval_ms: int = 500,
        max_window_s: float = 15.0,
        min_rms: float = 0.008,
        model_dir: str | Path | None = None,
        transcribe_fn: Callable[[bytes, int], str] | None = None,
    ) -> None:
        self.sample_rate = max(8000, int(sample_rate))
        self.chunk_interval_ms = max(100, int(chunk_interval_ms))
        self.max_window_bytes = int(self.sample_rate * max(2.0, float(max_window_s))) * 2
        self.hop_bytes = int(self.sample_rate * (self.chunk_interval_ms / 1000.0)) * 2
        self.min_rms = max(0.0, float(min_rms))
        self._model_dir = resolve_local_mlx_whisper_dir(model_dir)
        self._runner = _MlxWhisperRunner(self._model_dir) if (transcribe_fn is None and self._model_dir is not None) else None
        self._transcribe_fn = transcribe_fn
        self._buffer = bytearray()
        self._bytes_since_eval = 0
        self._tracker = LocalAgreement2Tracker()
        self._speech_started_at: float | None = None
        self.first_partial_ms: float | None = None
        self.last_partial: StreamingPartial | None = None

    @property
    def model_id(self) -> str:
        if self._model_dir is not None:
            return str(self._model_dir)
        return "custom" if self._transcribe_fn is not None else "unavailable"

    @property
    def available(self) -> bool:
        return self._transcribe_fn is not None or self._runner is not None

    def reset(self) -> None:
        self._buffer.clear()
        self._bytes_since_eval = 0
        self._tracker.reset()
        self._speech_started_at = None
        self.first_partial_ms = None
        self.last_partial = None

    def _run_transcribe(self, pcm16: bytes) -> str:
        if self._transcribe_fn is not None:
            return str(self._transcribe_fn(pcm16, self.sample_rate) or "").strip()
        if self._runner is None:
            raise RuntimeError("mlx_whisper_model_not_cached")
        return self._runner.transcribe_pcm16(pcm16, self.sample_rate)

    def feed_pcm16(self, pcm16: bytes) -> StreamingPartial | None:
        """Append 16 kHz PCM16 audio and emit a partial every chunk_interval_ms when speech is present."""
        if not pcm16:
            return None
        if _pcm16_rms(pcm16) >= self.min_rms and self._speech_started_at is None:
            self._speech_started_at = time.monotonic()
        self._buffer.extend(pcm16)
        self._bytes_since_eval += len(pcm16)
        if len(self._buffer) > self.max_window_bytes:
            del self._buffer[: len(self._buffer) - self.max_window_bytes]
        if self._bytes_since_eval < self.hop_bytes:
            return None
        self._bytes_since_eval = 0
        if _pcm16_rms(bytes(self._buffer)) < self.min_rms:
            return None
        t0 = time.monotonic()
        raw_text = self._run_transcribe(bytes(self._buffer))
        elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
        if self.first_partial_ms is None:
            self.first_partial_ms = elapsed_ms
        confirmed, unconfirmed = self._tracker.update(raw_text)
        full = " ".join(p for p in (confirmed, unconfirmed) if p).strip()
        partial = StreamingPartial(
            confirmed_text=confirmed,
            unconfirmed_text=unconfirmed,
            full_text=full,
            is_final=False,
            latency_ms=elapsed_ms,
            audio_seconds=round(len(self._buffer) / (self.sample_rate * 2), 3),
            model_id=self.model_id,
        )
        self.last_partial = partial
        return partial

    def finalize(self) -> StreamingPartial:
        """Run one final transcription pass when the turn ends and commit all text."""
        if not self._buffer or _pcm16_rms(bytes(self._buffer)) < self.min_rms:
            confirmed = self._tracker.confirmed_text
            partial = StreamingPartial(
                confirmed_text=confirmed,
                unconfirmed_text="",
                full_text=confirmed,
                is_final=True,
                latency_ms=0.0,
                audio_seconds=round(len(self._buffer) / (self.sample_rate * 2), 3),
                model_id=self.model_id,
            )
            self.last_partial = partial
            return partial
        t0 = time.monotonic()
        raw_text = self._run_transcribe(bytes(self._buffer))
        elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
        if self.first_partial_ms is None:
            self.first_partial_ms = elapsed_ms
        confirmed, unconfirmed = self._tracker.finalize(raw_text)
        partial = StreamingPartial(
            confirmed_text=confirmed,
            unconfirmed_text=unconfirmed,
            full_text=confirmed,
            is_final=True,
            latency_ms=elapsed_ms,
            audio_seconds=round(len(self._buffer) / (self.sample_rate * 2), 3),
            model_id=self.model_id,
        )
        self.last_partial = partial
        return partial


__all__ = [
    "DEFAULT_STREAMING_STT_MODEL_NAME",
    "ChunkedMlxWhisperStreamer",
    "LocalAgreement2Tracker",
    "StreamingPartial",
    "longest_common_word_prefix",
    "resolve_local_mlx_whisper_dir",
]
