"""Unit tests for packages/jaeger-wake (pre-STT wake-word engine & room-standby gate)."""

from __future__ import annotations

from jaeger_wake import CallbackWakeBackend, WakeDetection, WakeWordGate


def test_wake_gate_always_on_and_room_standby_lifecycle() -> None:
    now = {"t": 100.0}
    wakes: list[WakeDetection] = []

    def fake_kws(pcm16: bytes, sr: int):
        if b"WAKE" in pcm16:
            return ("hey jaeger", 0.94)
        return None

    gate = WakeWordGate(
        mode="wake_word",
        backend=CallbackWakeBackend(fake_kws),
        aliases=("jaeger", "droid"),
        active_window_s=20.0,
        cooldown_s=2.0,
        on_wake=wakes.append,
        clock=lambda: now["t"],
    )

    # In standby -> chatter suppressed, STT stays idle
    assert gate.is_awake_for_speech() is False
    assert gate.process_audio_chunk(b"\x00\x00" * 160) is None
    ok_chatter, _ = gate.check_transcript_alias("did you see the game last night?")
    assert ok_chatter is False
    assert gate.standby_drops == 1

    # Pre-STT wake keyword fires -> opens 20s conversation window
    det = gate.process_audio_chunk(b"WAKE" * 40)
    assert det is not None and det.detected is True and det.keyword == "hey jaeger"
    assert gate.is_awake_for_speech() is True
    assert len(wakes) == 1

    # Cooldown prevents duplicate double-trigger within 2s
    now["t"] = 100.8
    assert gate.process_audio_chunk(b"WAKE" * 40) is None

    # Follow-up turns inside active window pass through AND extend the window
    now["t"] = 115.0
    ok_follow, txt = gate.check_transcript_alias("turn on the desk light")
    assert ok_follow is True and txt == "turn on the desk light"

    # Past 20s of silence after last turn -> smoothly returns to standby
    now["t"] = 140.0
    assert gate.is_awake_for_speech() is False

    # Post-STT dynamic alias fallback also wakes and strips prefix cleanly
    ok_alias, rest = gate.check_transcript_alias("Hey Jaeger, what is on my desk?")
    assert ok_alias is True and rest == "what is on my desk?"
    assert gate.is_awake_for_speech() is True

    # Switching to always_on passes everything through
    gate.set_mode("always_on")
    assert gate.is_awake_for_speech() is True
    st = gate.status()
    assert st["mode"] == "always_on" and st["pre_stt_ready"] is True
