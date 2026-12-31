"""Acceptance tests for STT/wake license migration and LocalAgreement-2 chunked MLX Whisper."""

from __future__ import annotations

import struct

from jaeger_realtime import build_default_voice_registry
from jaeger_realtime.streaming_stt import (
    ChunkedMlxWhisperStreamer,
    LocalAgreement2Tracker,
    longest_common_word_prefix,
)
from jaeger_wake import MlxKeywordWakeBackend, build_default_backend


def _tone_pcm16(seconds: float = 0.55, sample_rate: int = 16000, amp: int = 8000) -> bytes:
    n = int(seconds * sample_rate)
    samples = [amp if (i % 16) < 8 else -amp for i in range(n)]
    return struct.pack(f"<{n}h", *samples)


def test_registry_has_no_restricted_speech_adapters() -> None:
    reg = build_default_voice_registry()
    st = reg.status()
    all_names: set[str] = set()
    for group in ("stt", "tts", "s2s"):
        for item in st.get(group, []):
            all_names.add(str(item.get("name", "")).lower())
            all_names.add(str(item.get("model_id", "")).lower())
    joined = " ".join(all_names)
    for forbidden in ("parakeet", "kyutai", "moshiko", "lfm"):
        assert forbidden not in joined, f"Forbidden adapter {forbidden} still present in registry"


def test_local_agreement_2_commits_prefix_only_after_two_agreeing_hypotheses() -> None:
    assert longest_common_word_prefix("Hey Jaeger check", "Hey Jaeger check the build") == ["Hey", "Jaeger", "check"]
    tracker = LocalAgreement2Tracker()
    c1, u1 = tracker.update("Hey Jaeger check")
    assert c1 == "" and u1 == "Hey Jaeger check"
    c2, u2 = tracker.update("Hey Jaeger check the build")
    assert c2 == "Hey Jaeger check"
    assert u2 == "the build"
    c3, u3 = tracker.finalize("Hey Jaeger check the build status")
    assert c3 == "Hey Jaeger check the build status"
    assert u3 == ""


def test_chunked_mlx_whisper_streams_partials_and_records_first_partial_latency() -> None:
    hyps = ["Hey Jaeger", "Hey Jaeger check status", "Hey Jaeger check status now"]
    idx = [0]

    def fake_stt(_pcm: bytes, _sr: int) -> str:
        out = hyps[min(idx[0], len(hyps) - 1)]
        idx[0] += 1
        return out

    streamer = ChunkedMlxWhisperStreamer(chunk_interval_ms=250, transcribe_fn=fake_stt)
    p1 = streamer.feed_pcm16(_tone_pcm16(0.3))
    assert p1 is not None and p1.confirmed_text == "" and p1.unconfirmed_text == "Hey Jaeger"
    assert streamer.first_partial_ms is not None and streamer.first_partial_ms >= 0.0

    p2 = streamer.feed_pcm16(_tone_pcm16(0.3))
    assert p2 is not None and p2.confirmed_text == "Hey Jaeger" and p2.unconfirmed_text == "check status"

    final = streamer.finalize()
    assert final.is_final is True
    assert final.confirmed_text == "Hey Jaeger check status now"


def test_default_wake_backend_uses_only_mlx_whisper_tiny() -> None:
    backend = build_default_backend()
    if backend is not None:
        assert isinstance(backend, MlxKeywordWakeBackend)
        assert backend.name == "mlx_keyword"
