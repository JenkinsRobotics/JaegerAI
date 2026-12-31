"""Kokoro MLX TTS + 40 Hz (25 ms) viseme scheduler with wLipSync amplitude-vowel fallback.

Kokoro's pred_dur phoneme durations produce viseme frames every 25 ms (40 Hz) ahead of audio.
When pred_dur is unavailable, falls back to a permissive MIT-method wLipSync-style
amplitude + zero-crossing 5-vowel viseme mapper over mono PCM16 audio.
"""

from __future__ import annotations

import itertools
import math
import struct
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any

KOKORO_FRAME_MS = 25.0  # 40 Hz viseme cadence
KOKORO_SAMPLE_RATE = 24000
KOKORO_MLX_MODEL_ID = "mlx-community/Kokoro-82M-bf16"

WeightLicenseChecker = Callable[[str, str, str | None], Any]

# Map IPA / Kokoro phonemes to 5-vowel + bilabial/labiodental VRM visemes.
_PHONEME_TO_VISEME: dict[str, str] = {
    "a": "aa", "ɑ": "aa", "æ": "aa", "ʌ": "aa", "ɐ": "aa",
    "i": "ih", "ɪ": "ih", "j": "ih", "y": "ih",
    "u": "ou", "ʊ": "ou", "w": "ou",
    "e": "ee", "ɛ": "ee", "ɜ": "ee", "ə": "ee",
    "o": "oh", "ɔ": "oh", "ɒ": "oh",
    "p": "pp", "b": "pp", "m": "pp",
    "f": "ff", "v": "ff",
}


@dataclass(frozen=True, slots=True)
class VisemeFrame:
    """Single 25 ms / 40 Hz viseme frame scheduled ahead of audio playback."""

    t_ms: float
    viseme: str
    weight: float = 1.0

    def to_event(self) -> dict[str, Any]:
        return {
            "event_type": "avatar.viseme",
            "t_ms": round(self.t_ms, 2),
            "viseme": self.viseme,
            "weight": round(max(0.0, min(1.0, self.weight)), 3),
        }


def visemes_from_pred_dur(
    phonemes: str,
    pred_dur: Sequence[float | int],
    *,
    frame_ms: float = KOKORO_FRAME_MS,
    start_offset_ms: float = 0.0,
) -> list[VisemeFrame]:
    """Convert Kokoro phonemes + pred_dur frame counts into 25 ms (40 Hz) viseme frames."""
    if not phonemes or not pred_dur:
        return []
    durations = [max(0.0, float(d)) for d in pred_dur]
    # Kokoro pred_dur typically includes <bos> at index 0 and <eos> at -1.
    if len(durations) == len(phonemes) + 2:
        bos_frames = max(0.0, durations[0] - 3.0)
        t_ms = start_offset_ms + bos_frames * frame_ms
        body_durs = durations[1:-1]
    else:
        t_ms = start_offset_ms
        body_durs = durations[: len(phonemes)]

    frames: list[VisemeFrame] = []
    for ph, count in zip(phonemes, body_durs, strict=False):
        n_steps = max(1, round(count))
        viseme = _PHONEME_TO_VISEME.get(ph.lower(), "sil")
        weight = 0.0 if viseme == "sil" else (0.95 if viseme in ("pp", "ff") else 0.85)
        for _ in range(n_steps):
            frames.append(VisemeFrame(t_ms=round(t_ms, 2), viseme=viseme, weight=weight))
            t_ms += frame_ms
    return frames


def visemes_from_pcm16_wlipsync(
    pcm16: bytes,
    sample_rate: int = KOKORO_SAMPLE_RATE,
    *,
    frame_ms: float = KOKORO_FRAME_MS,
    start_offset_ms: float = 0.0,
) -> list[VisemeFrame]:
    """Fallback MIT-method wLipSync amplitude + zero-crossing 5-vowel viseme mapper."""
    total_samples = len(pcm16) // 2
    if total_samples <= 0 or sample_rate <= 0:
        return []
    samples = struct.unpack(f"<{total_samples}h", pcm16[: total_samples * 2])
    hop = max(1, round(sample_rate * (frame_ms / 1000.0)))
    frames: list[VisemeFrame] = []
    idx = 0
    step = 0
    while idx < total_samples:
        window = samples[idx : idx + hop]
        n = len(window)
        rms = math.sqrt(sum(s * s for s in window) / n) / 32768.0
        zc = sum(
            1 for a, b in itertools.pairwise(window) if (a >= 0) != (b >= 0)
        )
        zcr = zc / max(1, n - 1)
        t_ms = start_offset_ms + step * frame_ms
        if rms < 0.01:
            frames.append(VisemeFrame(t_ms=round(t_ms, 2), viseme="sil", weight=0.0))
        else:
            weight = min(1.0, round(rms * 4.5, 3))
            if zcr < 0.05:
                viseme = "ou"
            elif zcr < 0.10:
                viseme = "oh"
            elif zcr < 0.17:
                viseme = "aa"
            elif zcr < 0.25:
                viseme = "ee"
            else:
                viseme = "ih"
            frames.append(VisemeFrame(t_ms=round(t_ms, 2), viseme=viseme, weight=weight))
        idx += hop
        step += 1
    return frames


@dataclass(frozen=True, slots=True)
class SynthesizedVisemeChunk:
    """Viseme frames scheduled ahead of their corresponding PCM16 audio bytes."""

    visemes: tuple[VisemeFrame, ...]
    pcm16: bytes
    sample_rate: int
    source: str  # "pred_dur" or "wlipsync"


def _check_license(checker: WeightLicenseChecker | None, model_id: str) -> None:
    if checker is None:
        return
    res = checker(model_id, "", "Apache-2.0")
    if res is False:
        raise RuntimeError(f"weight_license_blocked:{model_id}")
    if hasattr(res, "allowed") and not bool(res.allowed):
        reason = getattr(res, "reason", "denied")
        raise RuntimeError(f"weight_license_blocked:{model_id}:{reason}")


class AvatarTtsVisemeSynthesizer:
    """Synthesizes speech via Kokoro MLX and emits 40 Hz visemes ahead of audio."""

    def __init__(
        self,
        *,
        model_id: str = KOKORO_MLX_MODEL_ID,
        default_voice: str = "af_heart",
        sample_rate: int = KOKORO_SAMPLE_RATE,
        synthesize_fn: Callable[[str, str], Iterator[dict[str, Any]]] | None = None,
        weight_license_checker: WeightLicenseChecker | None = None,
    ) -> None:
        self.model_id = model_id
        self.default_voice = default_voice
        self.sample_rate = int(sample_rate)
        self._synthesize_fn = synthesize_fn
        self._weight_license_checker = weight_license_checker

    def synthesize_chunks(
        self,
        text: str,
        *,
        voice: str | None = None,
    ) -> Iterator[SynthesizedVisemeChunk]:
        """Yield SynthesizedVisemeChunk items with visemes computed before audio emission."""
        clean = (text or "").strip()
        if not clean:
            return
        _check_license(self._weight_license_checker, self.model_id)
        chosen_voice = (voice or self.default_voice).strip() or self.default_voice
        offset_ms = 0.0

        raw_iter = (
            self._synthesize_fn(clean, chosen_voice)
            if self._synthesize_fn is not None
            else self._mlx_kokoro_stream(clean, chosen_voice)
        )
        for item in raw_iter:
            pcm16 = bytes(item.get("pcm16") or b"")
            sr = int(item.get("sample_rate") or self.sample_rate)
            phonemes = str(item.get("phonemes") or "")
            pred_dur = item.get("pred_dur")
            if phonemes and pred_dur is not None:
                visemes = visemes_from_pred_dur(phonemes, pred_dur, start_offset_ms=offset_ms)
                source = "pred_dur"
            else:
                visemes = visemes_from_pcm16_wlipsync(pcm16, sr, start_offset_ms=offset_ms)
                source = "wlipsync"
            yield SynthesizedVisemeChunk(
                visemes=tuple(visemes),
                pcm16=pcm16,
                sample_rate=sr,
                source=source,
            )
            if sr > 0 and pcm16:
                offset_ms += (len(pcm16) / 2.0) / sr * 1000.0

    def _mlx_kokoro_stream(self, text: str, voice: str) -> Iterator[dict[str, Any]]:
        import numpy as np
        from misaki import en
        from mlx_audio.tts.models.kokoro.voice import load_voice_tensor
        from mlx_audio.tts.utils import load_model

        def _skip(_token: Any = None) -> tuple[None, None]:
            return None, None

        model = load_model(self.model_id)
        g2p = en.G2P(trf=False, british=voice.startswith("b"), fallback=_skip, unk="")
        phonemes, _tokens = g2p(text)
        if not phonemes:
            return
        ps = phonemes[:510]
        from ..engine_adapters import _mlx_voice_file

        pack = load_voice_tensor(_mlx_voice_file(model, voice))
        output = model(ps, pack[len(ps) - 1], 1.0, return_output=True)
        arr = np.asarray(output.audio, dtype=np.float32).reshape(-1)
        pcm16 = (np.clip(arr, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
        pred_dur = getattr(output, "pred_dur", None)
        yield {
            "pcm16": pcm16,
            "sample_rate": int(getattr(model, "sample_rate", self.sample_rate)),
            "phonemes": ps,
            "pred_dur": pred_dur.tolist() if hasattr(pred_dur, "tolist") else pred_dur,
        }


__all__ = [
    "KOKORO_FRAME_MS",
    "KOKORO_MLX_MODEL_ID",
    "KOKORO_SAMPLE_RATE",
    "AvatarTtsVisemeSynthesizer",
    "SynthesizedVisemeChunk",
    "VisemeFrame",
    "visemes_from_pcm16_wlipsync",
    "visemes_from_pred_dur",
]
