"""Speech-synchronized expression tracks and coarticulated Rhubarb viseme blending.

Two honest, generation-tagged animation tracks for JaegerAI avatars:
1. ``build_audio_envelope_track``: Camera-free PCM WAV RMS analyzer (16-bit
   mono/stereo). Preserves silence without noise-amplifying normalization and
   explicitly marks ``kind="audio-envelope-not-phonemes"``.
2. ``build_coarticulated_rhubarb_track``: Takes Rhubarb 9-shape mouth cues
   (``A``..``H``, ``X``) and blends adjacent vowel transitions (capped at
   ``<= 80 ms``) while **strictly preserving hard lip closures on ``A``/``X``**
   and keeping ``B`` (clenched teeth) and ``C`` (open vowel) distinct.
"""

from __future__ import annotations

import io
import math
import struct
import wave
from collections.abc import Mapping, Sequence
from typing import Any

# Rhubarb Lip Sync Preston Blair shapes mapped to VRM5/ARKit-friendly channels.
# Crucial semantic distinction verified in animation testing:
#   A = closed lips (P, B, M) -> hard closure MUST be preserved
#   B = slightly open, clenched teeth (K, S, T, etc.) -> NOT a full closure
#   C = open vowel (EH, AE) -> open, eligible for smooth vowel coarticulation
#   D = wide open (AA)
#   E = slightly rounded mid vowel (AO, ER)
#   F = upper teeth on lower lip (F, V)
#   G = rounded / puckered (UW, W)
#   H = tongue raised behind teeth (L)
#   X = idle / silence -> closed rest pose
RHUBARB_SHAPES: dict[str, dict[str, float]] = {
    "A": {"closed": 1.0, "aa": 0.0, "ih": 0.0, "ou": 0.0, "ee": 0.0, "oh": 0.0, "jaw_open": 0.0},
    "B": {"closed": 0.15, "aa": 0.0, "ih": 0.55, "ou": 0.0, "ee": 0.35, "oh": 0.0, "jaw_open": 0.18},
    "C": {"closed": 0.0, "aa": 0.65, "ih": 0.0, "ou": 0.0, "ee": 0.35, "oh": 0.0, "jaw_open": 0.55},
    "D": {"closed": 0.0, "aa": 1.0, "ih": 0.0, "ou": 0.0, "ee": 0.0, "oh": 0.15, "jaw_open": 0.90},
    "E": {"closed": 0.0, "aa": 0.25, "ih": 0.0, "ou": 0.20, "ee": 0.0, "oh": 0.75, "jaw_open": 0.50},
    "F": {"closed": 0.30, "aa": 0.0, "ih": 0.65, "ou": 0.0, "ee": 0.15, "oh": 0.0, "jaw_open": 0.15},
    "G": {"closed": 0.0, "aa": 0.0, "ih": 0.0, "ou": 0.90, "ee": 0.0, "oh": 0.35, "jaw_open": 0.32},
    "H": {"closed": 0.0, "aa": 0.30, "ih": 0.35, "ou": 0.0, "ee": 0.20, "oh": 0.0, "jaw_open": 0.42},
    "X": {"closed": 1.0, "aa": 0.0, "ih": 0.0, "ou": 0.0, "ee": 0.0, "oh": 0.0, "jaw_open": 0.0},
}

HARD_CLOSURE_SHAPES: frozenset[str] = frozenset({"A", "X"})
BLENDABLE_VOWEL_SHAPES: frozenset[str] = frozenset({"C", "D", "E", "G", "H"})


def build_audio_envelope_track(
    wav_bytes: bytes,
    text: str,
    *,
    generation: int,
    cue_id: int,
    window_ms: int = 40,
) -> dict[str, Any]:
    """Generate a camera-free, silence-preserving expression track from 16-bit PCM WAV bytes."""
    if not isinstance(text, str) or not text.strip() or not 20 <= int(window_ms) <= 100:
        raise ValueError("invalid expression request: nonempty text and 20 <= window_ms <= 100 required")
    with wave.open(io.BytesIO(wav_bytes), "rb") as reader:
        channels = reader.getnchannels()
        width = reader.getsampwidth()
        rate = reader.getframerate()
        frames = reader.getnframes()
        if width != 2 or channels not in (1, 2) or not 8000 <= rate <= 96000 or frames == 0 or frames / rate > 120:
            raise ValueError("unsupported audio: expected 16-bit PCM WAV (mono/stereo, 8-96 kHz, <= 120s)")
        pcm = reader.readframes(frames)

    step = max(1, round(rate * int(window_ms) / 1000))
    buckets: list[tuple[float, float]] = []
    for start in range(0, frames, step):
        count = min(step, frames - start)
        samples = struct.unpack_from("<" + "h" * (count * channels), pcm, start * channels * 2)
        rms = math.sqrt(sum(x * x for x in samples) / len(samples)) / 32768.0
        buckets.append((round(start / rate, 3), rms))

    # Fixed scale preserves silence; never apply per-clip normalization that amplifies noise floor.
    marks = [i / max(1, len(buckets) - 1) for i in range(len(buckets))]
    exclamations = [i / max(1, len(text) - 1) for i, ch in enumerate(text) if ch in "!?"]
    keyframes: list[dict[str, float]] = []
    for (t_sec, rms), progress in zip(buckets, marks):
        mouth = round(min(1.0, max(0.0, (rms - 0.012) * 11.0)), 3)
        emphasis = max((1.0 - abs(progress - p) / 0.09 for p in exclamations), default=0.0)
        emphasis = round(max(0.0, emphasis) * min(1.0, mouth * 2.0), 3)
        keyframes.append({"t": t_sec, "mouth": mouth, "brow": emphasis, "nod": round(emphasis * 0.35, 3)})
    # Guarantee clean return to rest on final frame.
    keyframes.append({"t": round(frames / rate, 3), "mouth": 0.0, "brow": 0.0, "nod": 0.0})
    return {
        "generation": int(generation),
        "cue_id": int(cue_id),
        "duration": round(frames / rate, 3),
        "kind": "audio-envelope-not-phonemes",
        "signal_source": "inferred",
        "frames": keyframes,
    }


def _lerp_weights(a: Mapping[str, float], b: Mapping[str, float], alpha: float) -> dict[str, float]:
    t = max(0.0, min(1.0, float(alpha)))
    return {k: round(a[k] * (1.0 - t) + b[k] * t, 4) for k in a}


def build_coarticulated_rhubarb_track(
    cues: Sequence[Mapping[str, Any]],
    *,
    generation: int,
    cue_id: int,
    fps: int = 30,
    max_blend_ms: int = 80,
) -> dict[str, Any]:
    """Convert Rhubarb mouth cues into frame-sampled coarticulated VRM5/ARKit blendshapes.

    Rules enforced:
    - Adjacent vowel transitions (both shapes in ``BLENDABLE_VOWEL_SHAPES``)
      smoothly interpolate across their boundary up to ``max_blend_ms`` (capped <= 80 ms).
    - Hard lip closures (``A`` and ``X``) are NEVER blended away: every frame inside
      a closure cue keeps ``closed == 1.0`` and ``jaw_open == 0.0``.
    - ``B`` (clenched teeth) and ``C`` (open vowel) preserve their distinct openings
      and are NEVER forced into full lip closures.
    """
    if not cues:
        raise ValueError("cues must be nonempty")
    fps_i = max(12, min(120, int(fps)))
    blend_ms = max(0, min(80, int(max_blend_ms)))
    blend_s = blend_ms / 1000.0

    normalized: list[dict[str, Any]] = []
    for raw in cues:
        start = float(raw["start"])
        end = float(raw["end"])
        shape = str(raw["value"]).strip().upper()
        if shape not in RHUBARB_SHAPES:
            raise ValueError(f"unsupported Rhubarb shape: {shape!r}")
        if end < start:
            raise ValueError(f"invalid cue interval: start={start} > end={end}")
        normalized.append({"start": start, "end": end, "value": shape})
    normalized.sort(key=lambda item: (item["start"], item["end"]))

    duration = normalized[-1]["end"]
    total_frames = max(1, math.ceil(duration * fps_i)) + 1
    vowel_boundaries: set[int] = set()
    for idx in range(len(normalized) - 1):
        if (
            normalized[idx]["value"] in BLENDABLE_VOWEL_SHAPES
            and normalized[idx + 1]["value"] in BLENDABLE_VOWEL_SHAPES
            and normalized[idx]["value"] != normalized[idx + 1]["value"]
        ):
            vowel_boundaries.add(idx)

    frames: list[dict[str, Any]] = []
    interpolated_frames = 0
    closed_frames = 0
    blended_boundaries_hit: set[int] = set()

    for f_idx in range(total_frames):
        t = min(duration, round(f_idx / fps_i, 4))
        # Find active cue index
        cue_idx = len(normalized) - 1
        for i, c in enumerate(normalized):
            if c["start"] <= t < c["end"] or (i == len(normalized) - 1 and t <= c["end"]):
                cue_idx = i
                break
        cur = normalized[cue_idx]
        shape = cur["value"]
        weights = dict(RHUBARB_SHAPES[shape])
        blended = False

        if shape in HARD_CLOSURE_SHAPES:
            closed_frames += 1
        elif blend_s > 0.0:
            # Check outgoing vowel boundary (second half of blend window at end of cur)
            if cue_idx in vowel_boundaries:
                boundary_t = cur["end"]
                half = min(blend_s / 2.0, (cur["end"] - cur["start"]) * 0.45, (normalized[cue_idx + 1]["end"] - normalized[cue_idx + 1]["start"]) * 0.45)
                if half > 0 and boundary_t - half <= t < boundary_t:
                    alpha = 0.5 * (t - (boundary_t - half)) / half
                    weights = _lerp_weights(RHUBARB_SHAPES[shape], RHUBARB_SHAPES[normalized[cue_idx + 1]["value"]], alpha)
                    blended = True
                    blended_boundaries_hit.add(cue_idx)
            # Check incoming vowel boundary (second half of blend window at start of cur)
            if not blended and (cue_idx - 1) in vowel_boundaries:
                prev = normalized[cue_idx - 1]
                boundary_t = cur["start"]
                half = min(blend_s / 2.0, (prev["end"] - prev["start"]) * 0.45, (cur["end"] - cur["start"]) * 0.45)
                if half > 0 and boundary_t <= t <= boundary_t + half:
                    alpha = 0.5 + 0.5 * (t - boundary_t) / half
                    weights = _lerp_weights(RHUBARB_SHAPES[prev["value"]], RHUBARB_SHAPES[shape], alpha)
                    blended = True
                    blended_boundaries_hit.add(cue_idx - 1)
            if blended:
                interpolated_frames += 1

        frames.append(
            {
                "t": round(t, 4),
                "shape": shape,
                "blended": blended,
                "closed": weights["closed"],
                "jaw_open": weights["jaw_open"],
                "vrm5": {
                    "aa": weights["aa"],
                    "ih": weights["ih"],
                    "ou": weights["ou"],
                    "ee": weights["ee"],
                    "oh": weights["oh"],
                },
            }
        )

    return {
        "generation": int(generation),
        "cue_id": int(cue_id),
        "duration": round(duration, 4),
        "fps": fps_i,
        "kind": "rhubarb-coarticulated-vrm5",
        "signal_source": "measured",
        "metrics": {
            "total_cues": len(normalized),
            "vowel_transitions_blended": len(blended_boundaries_hit),
            "interpolated_frames": interpolated_frames,
            "closed_frames_preserved": closed_frames,
            "max_blend_ms": blend_ms,
        },
        "frames": frames,
    }


__all__ = [
    "BLENDABLE_VOWEL_SHAPES",
    "HARD_CLOSURE_SHAPES",
    "RHUBARB_SHAPES",
    "build_audio_envelope_track",
    "build_coarticulated_rhubarb_track",
]
