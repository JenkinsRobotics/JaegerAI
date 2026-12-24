"""Tests for optional jaeger-kokoro-tts & jaeger-wake wiring in RealDuplexAdapter."""

from __future__ import annotations

import struct
import threading
from typing import Any

from jaeger_droid.real_duplex_adapter import (
    KokoroTTSAdapter,
    RealDuplexAdapter,
    WakeTriggerAdapter,
    float32_samples_to_pcm16,
    room_service,
)
from jaeger_wake import CallbackWakeBackend


class _FakeNativeDevice:
    def __init__(self) -> None:
        self.running = False
        self.is_playing = False
        self.playback_rate = 24000
        self.played: list[tuple[bytes, int]] = []

    def start(self) -> dict[str, Any]:
        self.running = True
        return {"ok": True}

    def stop(self) -> dict[str, Any]:
        self.running = False
        return {"ok": True}

    def play_pcm16(self, data: bytes, *, sample_rate: int) -> None:
        self.played.append((bytes(data), int(sample_rate)))

    def interrupt_playback(self) -> None:
        self.is_playing = False

    def status(self) -> dict[str, Any]:
        return {"input_callbacks": 7}


def test_kokoro_tts_adapter_wired_and_graceful_say_fallback() -> None:
    # 1. Wired Kokoro engine converts float32 chunks into valid s16le PCM16 bytes
    fallback_calls: list[str] = []

    def fake_say(text: str, *, voice: str, rate: int) -> bytes:
        fallback_calls.append(f"{voice}:{rate}:{text}")
        return b"SAY_FALLBACK_PCM"

    class _FakeKokoroEngine:
        sample_rate = 24000

        def __init__(self) -> None:
            self.requests: list[tuple[str, str | None, float]] = []

        def synth(self, text: str, *, voice: str | None = None, rate: float = 1.0):
            self.requests.append((text, voice, rate))
            yield [0.0, 0.5, -0.5, 1.0]

    eng = _FakeKokoroEngine()
    kokoro = KokoroTTSAdapter(enabled=True, voice="af_heart", engine=eng, fallback_fn=fake_say)
    pcm = kokoro.synthesize("Hello Jaeger", voice="Tom", rate=24000)
    assert len(pcm) == 8  # 4 int16 samples
    samples = struct.unpack("<4h", pcm)
    assert samples[0] == 0 and samples[1] > 16000 and samples[2] < -16000 and samples[3] == 32767
    assert kokoro.active_backend == "kokoro"
    assert kokoro.status()["kokoro_calls"] == 1
    assert fallback_calls == []

    # 2. Graceful fallback when Kokoro engine is unavailable (missing package / weights)
    def missing_factory() -> Any:
        raise ImportError("kokoro weights not installed")

    kokoro_missing = KokoroTTSAdapter(enabled=True, engine_factory=missing_factory, fallback_fn=fake_say)
    fb_pcm = kokoro_missing.synthesize("Fallback line", voice="Tom", rate=24000)
    assert fb_pcm == b"SAY_FALLBACK_PCM"
    assert kokoro_missing.active_backend == "say_fallback"
    assert kokoro_missing.status()["fallback_calls"] == 1
    assert "kokoro_unavailable" in kokoro_missing.last_error

    # 3. Graceful fallback when Kokoro synth raises at runtime
    class _BrokenKokoroEngine:
        def synth(self, _text: str, **_kw: Any):
            raise RuntimeError("mlx_oom")

    kokoro_broken = KokoroTTSAdapter(enabled=True, engine=_BrokenKokoroEngine(), fallback_fn=fake_say)
    fb_pcm2 = kokoro_broken.synthesize("Recover cleanly", voice="Tom", rate=24000)
    assert fb_pcm2 == b"SAY_FALLBACK_PCM"
    assert kokoro_broken.active_backend == "say_fallback"
    assert "kokoro_synth_failed" in kokoro_broken.last_error


def test_real_duplex_adapter_wired_with_kokoro_and_wake_default_off() -> None:
    device = _FakeNativeDevice()

    class _FakeKokoroEngine:
        def synth(self, _text: str, **_kw: Any):
            yield [0.25, -0.25]

    # Default wake is OFF; Kokoro explicitly wired
    adapter = RealDuplexAdapter(native=device, kokoro_engine=_FakeKokoroEngine())
    assert adapter.wake_adapter.enabled is False
    assert adapter.status()["tts_backend"] == "kokoro"
    assert adapter.status()["wake"]["enabled"] is False

    assert adapter.start()["ok"] is True
    gen = adapter.begin_playback_generation()
    assert adapter.enqueue_playback("Systems nominal.", generation=gen) is True
    assert len(device.played) == 1
    assert device.played[0][0] == float32_samples_to_pcm16([[0.25, -0.25]])
    assert device.played[0][1] == 24000


def test_real_duplex_adapter_wake_trigger_pre_stt_gating_and_no_onnx_fallback(monkeypatch: Any) -> None:
    monkeypatch.setenv("JAEGER_VOICE_ALWAYS_ON", "1")
    device = _FakeNativeDevice()
    wake_events: list[str] = []
    forwarded_done = threading.Event()
    forwarded_payloads: list[bytes] = []

    # 1. Pre-STT keyword backend suppresses background chatter and fires callback on keyword!
    backend = CallbackWakeBackend(
        lambda pcm, _sr: ("jaeger", 0.97) if b"WAKE_SIG" in pcm else None
    )
    adapter = RealDuplexAdapter(
        native=device,
        tts_fn=lambda text, **_kw: text.encode("utf-8"),
        enable_wake=True,
        wake_backend=backend,
        on_wake_trigger=lambda det: wake_events.append(det.keyword),
    )
    assert adapter.wake_adapter.enabled is True
    assert adapter.wake_adapter.pre_stt_ready is True
    assert adapter.start()["ok"] is True

    def _on_forwarded(pcm: bytes) -> None:
        forwarded_payloads.append(pcm)
        forwarded_done.set()

    adapter.attach_utterance_handler(_on_forwarded)

    # Background noise suppressed before STT
    adapter._on_utterance(b"\x00\x01" * 160)
    assert forwarded_payloads == []
    assert adapter.status()["wake"]["suppressed"] == 1
    assert wake_events == []

    # Wake signature fires callback AND forwards utterance
    adapter._on_utterance(b"WAKE_SIG" + b"\x00\x00" * 80)
    assert forwarded_done.wait(timeout=2.0) is True
    assert wake_events == ["jaeger"]
    assert len(forwarded_payloads) == 1

    # 2. Missing ONNX models: zero crashes, degrades cleanly to post-STT transcript alias gate!
    wake_no_onnx = WakeTriggerAdapter(
        enabled=True,
        backend=None,
        aliases=("jaeger",),
        on_wake=lambda det: wake_events.append(f"alias:{det.keyword}"),
        auto_discover_backend=False,
    )
    assert wake_no_onnx.available is True
    assert wake_no_onnx.pre_stt_ready is False

    device2 = _FakeNativeDevice()
    adapter2 = RealDuplexAdapter(
        native=device2,
        tts_fn=lambda text, **_kw: text.encode("utf-8"),
        wake_adapter=wake_no_onnx,
    )
    replies_seen: list[str] = []
    transcripts = iter(["just background chatter", "Hey Jaeger, check battery"])
    svc = room_service(
        adapter2,
        transcribe=lambda _wav, **_kw: {"transcript": next(transcripts)},
        runner=lambda _sid, text: (replies_seen.append(text) or "Battery at 94 percent."),
        estop=lambda: False,
    )
    assert svc.start()["ok"] is True

    # Unaddressed chatter dropped by post-STT alias filter
    adapter2.utterance_handler(b"\x01\x02" * 160)
    assert replies_seen == []
    assert device2.played == []

    # Addressed wake phrase accepted and spoken
    adapter2.utterance_handler(b"\x01\x02" * 160)
    assert replies_seen == ["check battery"]
    assert device2.played == [(b"Battery at 94 percent.", 24000)]
    assert "alias:jaeger" in wake_events
