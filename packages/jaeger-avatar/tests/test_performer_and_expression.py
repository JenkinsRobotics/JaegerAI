"""Tests for jaeger_avatar VirtualPerformer, SafeAvatarGate, and expression tracks."""

from __future__ import annotations

import io
import math
import struct
import wave

import pytest
from jaeger_avatar import (
    SafeAvatarGate,
    StaleGenerationError,
    VirtualPerformer,
    build_audio_envelope_track,
    build_coarticulated_rhubarb_track,
)


class _FakeAvatarLink:
    def __init__(self) -> None:
        self.calls: list[tuple[str, object]] = []

    def stop(self) -> dict[str, bool]:
        self.calls.append(("stop", None))
        return {"ok": True}

    def command(self, op: str, value: object = None, ttl_ms: int = 5000) -> dict[str, object]:
        self.calls.append((op, value))
        return {"ok": True, "op": op}


def _make_wav(duration_s: float = 0.4, freq: float = 440.0, amp: float = 0.5, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    n_frames = int(duration_s * rate)
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        samples = [
            int(max(-32767, min(32767, amp * 32767 * math.sin(2.0 * math.pi * freq * i / rate))))
            for i in range(n_frames)
        ]
        w.writeframes(struct.pack("<" + "h" * len(samples), *samples))
    return buf.getvalue()


def test_override_latch_generation_fence_and_explicit_resume() -> None:
    perf = VirtualPerformer(mode="co_pilot")
    gen0 = perf.generation

    prop = perf.propose_speech("Welcome back to the studio!", started_generation=gen0)
    assert prop["requires_approval"] is True
    assert prop["generation"] == gen0

    # Human hits override while proposal is pending -> generation advances, mute latches, proposals cleared
    stop = perf.override(reason="escape_key")
    assert stop["type"] == "stop"
    assert stop["generation"] == gen0 + 1
    assert stop["human_control"] is True
    assert perf.state()["pending_proposals"] == 0

    # Stale in-flight model proposal is rejected with StaleGenerationError
    with pytest.raises(StaleGenerationError):
        perf.propose_speech("Late LLM reply", started_generation=gen0)

    # Unconfirmed resume fails closed
    with pytest.raises(PermissionError):
        perf.resume(human_confirmed=False)
    assert perf.muted is True

    # Explicit human resume re-arms performer
    ready = perf.resume(human_confirmed=True)
    assert ready["type"] == "ready"
    assert ready["generation"] == gen0 + 1

    # Fresh proposal + approval succeeds
    prop2 = perf.propose_speech("Ready for take two.", started_generation=perf.generation)
    queued = perf.approve_proposal(prop2["proposal_id"], expected_generation=perf.generation)
    assert queued["type"] == "queued"
    cue = perf.next_cue()
    assert cue["type"] == "speak"
    assert cue["text"] == "Ready for take two."


def test_safe_avatar_gate_stop_always_wins_over_coarriving_speak_and_session_change() -> None:
    link = _FakeAvatarLink()
    perf = VirtualPerformer(mode="co_pilot", session_id="sess-1")
    gate = SafeAvatarGate(link, perf)

    # Stop + speak arriving together: stop MUST win (JaegerAvatar control-link race fix)
    batch = gate.apply_state_update(
        [
            {"op": "speak", "text": "Should be dropped"},
            {"op": "stop"},
            {"op": "speak", "text": "Also dropped"},
        ]
    )
    assert batch["stop_won"] is True
    assert perf.muted is True
    assert perf.state()["queued_count"] == 0
    assert ("stop", None) in link.calls

    # Commands blocked while muted
    blocked = gate.send_command("emotion", "joy")
    assert blocked["accepted"] is False
    assert blocked["reason"] == "human_override_muted"

    # Re-arm, then stale generation rejected
    gate.resume(human_confirmed=True)
    with pytest.raises(StaleGenerationError):
        gate.send_command("emotion", "joy", expected_generation=0)

    # Fresh generation accepted
    ok = gate.send_command("emotion", "joy", expected_generation=perf.generation, session_id="sess-1")
    assert ok["accepted"] is True

    # Unexpected session change fails closed and latches mute
    changed = gate.send_command("emotion", "happy", session_id="sess-other")
    assert changed["accepted"] is False
    assert changed["reason"] == "session_changed_muted"
    assert perf.muted is True


def test_signal_provenance_distinguishes_measured_inferred_and_animated() -> None:
    perf = VirtualPerformer(mode="human_pilot")
    sig = perf.update_tracking_signal("face", source="inferred", confidence=0.87, device="webcam_mediapipe")
    assert sig["source"] == "inferred"
    assert sig["confidence"] == 0.87
    assert perf.state()["human_control"] is True
    with pytest.raises(ValueError):
        perf.update_tracking_signal("face", source="magic", confidence=1.0)


def test_audio_envelope_track_preserves_silence_and_ends_at_rest() -> None:
    silent_wav = _make_wav(duration_s=0.3, amp=0.0)
    silent_track = build_audio_envelope_track(silent_wav, "quiet test", generation=2, cue_id=7)
    assert silent_track["kind"] == "audio-envelope-not-phonemes"
    assert silent_track["generation"] == 2
    assert all(f["mouth"] == 0.0 for f in silent_track["frames"])

    loud_wav = _make_wav(duration_s=0.4, amp=0.6)
    loud_track = build_audio_envelope_track(loud_wav, "Hello world!", generation=2, cue_id=8)
    assert max(f["mouth"] for f in loud_track["frames"]) > 0.5
    assert loud_track["frames"][-1]["mouth"] == 0.0
    assert loud_track["frames"][-1]["brow"] == 0.0


def test_rhubarb_coarticulation_blends_vowels_and_preserves_A_closures_distinct_from_B_and_C() -> None:
    cues = [
        {"start": 0.00, "end": 0.12, "value": "A"},  # closed lips
        {"start": 0.12, "end": 0.28, "value": "B"},  # clenched teeth (NOT full closure)
        {"start": 0.28, "end": 0.48, "value": "C"},  # open vowel
        {"start": 0.48, "end": 0.68, "value": "G"},  # rounded vowel (vowel-to-vowel blend with C)
        {"start": 0.68, "end": 0.80, "value": "A"},  # hard closure again
    ]
    track = build_coarticulated_rhubarb_track(cues, generation=3, cue_id=12, fps=30, max_blend_ms=80)
    assert track["generation"] == 3
    assert track["metrics"]["vowel_transitions_blended"] == 1
    assert track["metrics"]["interpolated_frames"] >= 1

    # Every A frame must preserve hard lip closure (closed == 1.0, jaw_open == 0.0)
    a_frames = [f for f in track["frames"] if f["shape"] == "A"]
    assert len(a_frames) >= 2
    assert all(f["closed"] == 1.0 and f["jaw_open"] == 0.0 for f in a_frames)

    # B (clenched teeth) and C (open vowel) must NOT be collapsed into full closures
    b_frames = [f for f in track["frames"] if f["shape"] == "B"]
    c_frames = [f for f in track["frames"] if f["shape"] == "C"]
    assert all(f["closed"] < 0.5 and f["jaw_open"] > 0.0 for f in b_frames)
    assert all(f["closed"] == 0.0 and f["jaw_open"] > 0.3 for f in c_frames)

    # Blended frames exist at the C -> G vowel boundary with intermediate values
    blended_frames = [f for f in track["frames"] if f["blended"]]
    assert len(blended_frames) >= 1
    assert any(0.0 < f["vrm5"]["ou"] < 0.9 for f in blended_frames)
