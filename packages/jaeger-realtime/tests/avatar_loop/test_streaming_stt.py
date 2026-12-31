"""Acceptance tests for Avatar Home chunked MLX Whisper streaming STT."""

from __future__ import annotations

import struct

import pytest
from jaeger_realtime.avatar_loop.streaming_stt import AvatarStreamingStt
from jaeger_realtime.avatar_loop.vad import AvatarVadSegmenter


def _tone_pcm16(seconds: float = 0.3, sample_rate: int = 16000, amp: int = 9000) -> bytes:
    n = int(seconds * sample_rate)
    samples = [amp if (i % 16) < 8 else -amp for i in range(n)]
    return struct.pack(f"<{n}h", *samples)


def _silence_pcm16(seconds: float = 0.3, sample_rate: int = 16000) -> bytes:
    return b"\x00\x00" * int(seconds * sample_rate)


def test_avatar_streaming_stt_emits_partials_and_final_with_measured_latency() -> None:
    hyps = [
        "Open the repo",
        "Open the repo and run",
        "Open the repo and run tests",
    ]
    step = [0]

    def fake_whisper(_pcm: bytes, _sr: int) -> str:
        text = hyps[min(step[0], len(hyps) - 1)]
        step[0] += 1
        return text

    stt = AvatarStreamingStt(backend="whisper", chunk_interval_ms=250, transcribe_fn=fake_whisper)
    p1 = stt.feed_pcm16(_tone_pcm16(0.3))
    assert p1 is not None
    assert p1.is_final is False
    assert p1.unconfirmed_text == "Open the repo"
    assert stt.first_partial_ms is not None and stt.first_partial_ms >= 0.0

    p2 = stt.feed_pcm16(_tone_pcm16(0.3))
    assert p2 is not None
    assert p2.confirmed_text == "Open the repo"
    assert p2.unconfirmed_text == "and run"

    final = stt.finalize()
    assert final.is_final is True
    assert final.confirmed_text == "Open the repo and run tests"
    assert final.to_transcript_event()["event_type"] == "avatar.transcript"
    assert final.to_transcript_event()["final"] is True


def test_avatar_streaming_stt_rejects_mlx_community_whisper() -> None:
    with pytest.raises(ValueError, match="Disallowed Whisper source"):
        AvatarStreamingStt(backend="whisper", model_dir="mlx-community/whisper-base.en")


def test_avatar_vad_detects_barge_in_and_smart_turn_boundary() -> None:
    vad = AvatarVadSegmenter(energy_threshold=0.01, min_speech_ms=100.0, end_silence_ms=300.0, barge_in_ms=50.0)
    r_barge = vad.process_pcm16(_tone_pcm16(0.1), avatar_speaking=True)
    assert r_barge.is_speech is True
    assert r_barge.barge_in is True

    r_speech = vad.process_pcm16(_tone_pcm16(0.15), avatar_speaking=False)
    assert r_speech.is_speech is True
    assert vad.in_speech is True

    r_sil = vad.process_pcm16(_silence_pcm16(0.35), avatar_speaking=False)
    assert r_sil.turn_complete is True
    assert vad.in_speech is False
