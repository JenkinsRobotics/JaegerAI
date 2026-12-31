"""Acceptance tests for Kokoro pred_dur 40 Hz visemes and wLipSync fallback."""

from __future__ import annotations

import itertools
import math
import struct

import pytest
from jaeger_realtime.avatar_loop.tts_visemes import (
    KOKORO_FRAME_MS,
    AvatarTtsVisemeSynthesizer,
    visemes_from_pcm16_wlipsync,
    visemes_from_pred_dur,
)


def _sine_pcm16(freq_hz: float, duration_s: float = 0.2, sample_rate: int = 24000, amp: int = 12000) -> bytes:
    n = int(duration_s * sample_rate)
    samples = [int(amp * math.sin(2.0 * math.pi * freq_hz * i / sample_rate)) for i in range(n)]
    return struct.pack(f"<{n}h", *samples)


def test_visemes_from_pred_dur_schedules_25ms_40hz_frames() -> None:
    # <bos>=4, 'm'=2, 'a'=3, 'p'=2, <eos>=1
    frames = visemes_from_pred_dur("map", [4, 2, 3, 2, 1])
    assert len(frames) == 7
    assert frames[0].viseme == "pp"
    assert frames[2].viseme == "aa"
    assert frames[5].viseme == "pp"
    # Verify 25 ms (40 Hz) spacing
    deltas = [round(b.t_ms - a.t_ms, 2) for a, b in itertools.pairwise(frames)]
    assert all(d == KOKORO_FRAME_MS for d in deltas)


def test_wlipsync_fallback_produces_vowel_visemes_from_pcm16() -> None:
    pcm = _sine_pcm16(1800.0, duration_s=0.15)
    frames = visemes_from_pcm16_wlipsync(pcm, sample_rate=24000)
    assert len(frames) == 6
    assert any(f.viseme in ("aa", "ih", "ou", "ee", "oh") and f.weight > 0.0 for f in frames)


def test_synthesizer_emits_pred_dur_and_wlipsync_chunks_and_enforces_license_gate() -> None:
    pcm = _sine_pcm16(1200.0, duration_s=0.1)

    def fake_synth(_text: str, _voice: str):
        yield {"pcm16": pcm, "sample_rate": 24000, "phonemes": "ba", "pred_dur": [3, 2, 2, 1]}
        yield {"pcm16": pcm, "sample_rate": 24000}

    synth = AvatarTtsVisemeSynthesizer(synthesize_fn=fake_synth)
    chunks = list(synth.synthesize_chunks("hello world"))
    assert len(chunks) == 2
    assert chunks[0].source == "pred_dur"
    assert chunks[1].source == "wlipsync"
    assert chunks[1].visemes[0].t_ms >= 99.0

    blocked = AvatarTtsVisemeSynthesizer(
        synthesize_fn=fake_synth,
        weight_license_checker=lambda _m, _r, _l: False,
    )
    with pytest.raises(RuntimeError, match="weight_license_blocked"):
        list(blocked.synthesize_chunks("blocked"))
