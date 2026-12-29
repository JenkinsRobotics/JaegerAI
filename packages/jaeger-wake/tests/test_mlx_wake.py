"""Tests for the offline MLX keyword-spotting wake-word backend."""

from __future__ import annotations

import struct

from jaeger_wake import (
    MlxKeywordWakeBackend,
    WakeWordDetector,
    WakeWordGate,
    build_default_backend,
    probe_mlx_keyword_available,
)


def _tone_pcm16(seconds: float = 0.5, sample_rate: int = 16000, amplitude: int = 8000) -> bytes:
    n = int(seconds * sample_rate)
    samples = [amplitude if (i % 16) < 8 else -amplitude for i in range(n)]
    return struct.pack(f"<{n}h", *samples)


def test_mlx_wake_protocol_and_silence_gating() -> None:
    calls = 0

    def fake_transcribe(_samples: object, _sr: int) -> str:
        nonlocal calls
        calls += 1
        return "hey jaeger"

    det = MlxKeywordWakeBackend(transcribe_fn=fake_transcribe, hop_s=0.2, window_s=0.8)
    assert isinstance(det, WakeWordDetector)
    assert det.available is True

    # Pure silence must NOT invoke the MLX transcriber
    silence = bytes(int(0.4 * 16000) * 2)
    assert det.feed_pcm16(silence, 16000) is None
    assert calls == 0


def test_mlx_wake_positive_negative_and_cooldown() -> None:
    now = [100.0]
    transcripts = ["good morning check the weather", "Hey, Jaeger! Check status.", "hey jaeger again"]
    idx = [0]

    def fake_transcribe(_samples: object, _sr: int) -> str:
        i = min(idx[0], len(transcripts) - 1)
        idx[0] += 1
        return transcripts[i]

    det = MlxKeywordWakeBackend(
        phrases=("hey jaeger", "jaeger"),
        transcribe_fn=fake_transcribe,
        hop_s=0.2,
        window_s=0.8,
        cooldown_s=2.0,
        clock=lambda: now[0],
    )
    chunk = _tone_pcm16(0.25)

    # Negative speech -> no detection
    assert det.feed_pcm16(chunk, 16000) is None

    # Positive phrase -> triggers with matched keyword
    hit = det.feed_pcm16(chunk, 16000)
    assert hit is not None
    assert hit.detected is True
    assert hit.keyword == "hey jaeger"
    assert hit.backend == "mlx_keyword"

    # Inside cooldown -> suppressed
    now[0] += 0.5
    assert det.feed_pcm16(chunk, 16000) is None

    # Past cooldown -> triggers again
    now[0] += 2.1
    hit2 = det.feed_pcm16(chunk, 16000)
    assert hit2 is not None
    assert hit2.keyword == "hey jaeger"


def test_mlx_wake_custom_phrase_and_gate_integration() -> None:
    det = MlxKeywordWakeBackend(
        phrases=("computer",),
        transcribe_fn=lambda _s, _sr: "Computer, run diagnostics.",
        hop_s=0.2,
        window_s=0.8,
    )
    gate = WakeWordGate(mode="wake_word", backend=det, active_window_s=20.0)
    assert gate.is_awake_for_speech() is False
    hit = gate.process_audio_chunk(_tone_pcm16(0.25), sample_rate=16000)
    assert hit is not None
    assert hit.keyword == "computer"
    assert gate.is_awake_for_speech() is True


def test_probe_and_default_backend_discovery() -> None:
    ok, reason = probe_mlx_keyword_available()
    assert isinstance(ok, bool)
    assert isinstance(reason, str) and len(reason) > 0
    if ok:
        backend = build_default_backend()
        assert backend is not None
        assert backend.available is True
