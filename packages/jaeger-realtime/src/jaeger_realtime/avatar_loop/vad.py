"""Energy/permissive VAD and Smart Turn boundary hook for the Avatar Home fast loop.

Pure Python + MLX-compatible hook (zero ONNX, zero Ollama).
Silero MLX weights remain blocked until an explicit permissive license is confirmed,
so the default detector uses a deterministic energy/envelope VAD paired with a
pluggable BSD-2-Clause Smart Turn boundary classifier hook.
"""

from __future__ import annotations

import math
import struct
from collections.abc import Callable
from dataclasses import dataclass

SmartTurnHook = Callable[[bytes, int, float], tuple[bool, float]]


@dataclass(frozen=True, slots=True)
class VadFrameResult:
    """Per-frame speech activity and turn-boundary decision."""

    is_speech: bool
    rms: float
    speech_ms: float
    silence_ms: float
    turn_complete: bool
    barge_in: bool
    confidence: float
    reason: str


def pcm16_rms(pcm16: bytes) -> float:
    """Compute normalized RMS amplitude in [0.0, 1.0] for mono 16-bit PCM."""
    n = len(pcm16) // 2
    if n <= 0:
        return 0.0
    samples = struct.unpack(f"<{n}h", pcm16[: n * 2])
    acc = sum(s * s for s in samples)
    return math.sqrt(acc / n) / 32768.0


def default_smart_turn_hook(
    audio_pcm16: bytes,
    sample_rate: int,
    silence_ms: float,
    *,
    end_silence_ms: float = 480.0,
) -> tuple[bool, float]:
    """Default permissive Smart Turn boundary heuristic (replaceable with MLX Smart Turn)."""
    if not audio_pcm16 or sample_rate <= 0:
        return False, 0.0
    if silence_ms >= end_silence_ms:
        conf = min(1.0, 0.65 + (silence_ms - end_silence_ms) / max(end_silence_ms, 1.0) * 0.35)
        return True, round(conf, 3)
    return False, round(min(0.6, silence_ms / max(end_silence_ms, 1.0) * 0.6), 3)


class AvatarVadSegmenter:
    """Streaming 16 kHz PCM16 VAD + Smart Turn boundary segmenter."""

    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        energy_threshold: float = 0.012,
        min_speech_ms: float = 120.0,
        end_silence_ms: float = 480.0,
        barge_in_ms: float = 60.0,
        smart_turn_hook: SmartTurnHook | None = None,
    ) -> None:
        self.sample_rate = max(8000, int(sample_rate))
        self.energy_threshold = max(0.0, float(energy_threshold))
        self.min_speech_ms = max(20.0, float(min_speech_ms))
        self.end_silence_ms = max(100.0, float(end_silence_ms))
        self.barge_in_ms = max(20.0, float(barge_in_ms))
        self._smart_turn_hook = smart_turn_hook
        self._in_speech = False
        self._speech_ms = 0.0
        self._silence_ms = 0.0
        self._barge_speech_ms = 0.0
        self._utterance_buf = bytearray()

    @property
    def in_speech(self) -> bool:
        return self._in_speech

    def reset(self) -> None:
        self._in_speech = False
        self._speech_ms = 0.0
        self._silence_ms = 0.0
        self._barge_speech_ms = 0.0
        self._utterance_buf.clear()

    def process_pcm16(self, pcm16: bytes, *, avatar_speaking: bool = False) -> VadFrameResult:
        """Process a 16 kHz mono PCM16 chunk and return VAD + Smart Turn state."""
        if not pcm16:
            return VadFrameResult(
                is_speech=False,
                rms=0.0,
                speech_ms=self._speech_ms,
                silence_ms=self._silence_ms,
                turn_complete=False,
                barge_in=False,
                confidence=0.0,
                reason="empty_frame",
            )
        frame_ms = (len(pcm16) / 2.0) / self.sample_rate * 1000.0
        rms = pcm16_rms(pcm16)
        active = rms >= self.energy_threshold

        barge_in = False
        if active:
            self._speech_ms += frame_ms
            self._silence_ms = 0.0
            self._utterance_buf.extend(pcm16)
            if self._speech_ms >= self.min_speech_ms:
                self._in_speech = True
            if avatar_speaking:
                self._barge_speech_ms += frame_ms
                if self._barge_speech_ms >= self.barge_in_ms:
                    barge_in = True
            else:
                self._barge_speech_ms = 0.0
            return VadFrameResult(
                is_speech=True,
                rms=round(rms, 5),
                speech_ms=round(self._speech_ms, 2),
                silence_ms=0.0,
                turn_complete=False,
                barge_in=barge_in,
                confidence=min(1.0, round(rms / max(self.energy_threshold, 1e-6), 3)),
                reason="barge_in" if barge_in else "speech",
            )

        self._barge_speech_ms = 0.0
        if not self._in_speech:
            self._silence_ms += frame_ms
            return VadFrameResult(
                is_speech=False,
                rms=round(rms, 5),
                speech_ms=round(self._speech_ms, 2),
                silence_ms=round(self._silence_ms, 2),
                turn_complete=False,
                barge_in=False,
                confidence=0.0,
                reason="silence",
            )

        self._silence_ms += frame_ms
        self._utterance_buf.extend(pcm16)
        if self._smart_turn_hook is not None:
            complete, conf = self._smart_turn_hook(
                bytes(self._utterance_buf), self.sample_rate, self._silence_ms,
            )
        else:
            complete, conf = default_smart_turn_hook(
                bytes(self._utterance_buf),
                self.sample_rate,
                self._silence_ms,
                end_silence_ms=self.end_silence_ms,
            )
        res = VadFrameResult(
            is_speech=False,
            rms=round(rms, 5),
            speech_ms=round(self._speech_ms, 2),
            silence_ms=round(self._silence_ms, 2),
            turn_complete=bool(complete),
            barge_in=False,
            confidence=float(conf),
            reason="turn_complete" if complete else "trailing_silence",
        )
        if complete:
            self.reset()
        return res


__all__ = [
    "AvatarVadSegmenter",
    "SmartTurnHook",
    "VadFrameResult",
    "default_smart_turn_hook",
    "pcm16_rms",
]
