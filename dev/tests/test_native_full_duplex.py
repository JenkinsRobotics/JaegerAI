"""Unit tests for native Apple AEC full-duplex audio, 3-way own-voice rejection, and sensory gates."""

from __future__ import annotations


def test_interrupt_does_not_call_av_audio_graph_from_capture_callback():
    import threading
    from jaeger_droid import NativeFullDuplexAudio

    calls = []

    class Player:
        def stop(self):
            calls.append(("stop", threading.get_ident()))

        def play(self):
            calls.append(("play", threading.get_ident()))

    audio = NativeFullDuplexAudio()
    audio._player = Player()
    audio._running = True
    callback = threading.get_ident()
    audio.interrupt_playback()
    assert calls == []
    worker = threading.Thread(target=audio._apply_player_stop)
    worker.start()
    worker.join(timeout=2)
    assert [name for name, _ in calls] == ["stop", "play"]
    assert all(thread_id != callback for _, thread_id in calls)
    assert audio.last_interrupt_ms is not None

import time
import pytest

np = pytest.importorskip("numpy")

from jaeger_droid.avaudio_duplex import DuplexModeGate, NativeFullDuplexAudio, OwnVoiceGuard
from jaeger_droid.sensory_gate import (
    ACT_LOCAL,
    VETO,
    CrossSensorSurpriseGate,
    ElapsedTimePresenceTracker,
    EpistemicTurnRouter,
    WakeOnChangeGate,
)


def test_sensory_gates_veto_broken_mic_and_sleep_static_camera() -> None:
    gate = CrossSensorSurpriseGate()
    # Clipped mic -> VETO
    clipped = np.ones(320, dtype=np.float32) * 0.995
    assert gate.inspect_audio(clipped).state == VETO

    # Clean speech-like sine wave -> ACT_LOCAL
    t = np.linspace(0, 0.02, 320, dtype=np.float32)
    clean_speech = 0.15 * np.sin(2 * np.pi * 220 * t)
    assert gate.inspect_audio(clean_speech).state == ACT_LOCAL

    # Camera WakeOnChangeGate: occluded black frame vetoed; static scene sleeps; changed scene wakes
    wake = WakeOnChangeGate(surprise_gate=gate, min_wake_interval_s=0.1, heartbeat_s=60.0)
    black = np.zeros((120, 160, 3), dtype=np.uint8)
    d0 = wake.evaluate(black, now=1.0)
    assert d0.wake is False and d0.reason.startswith("veto:")

    # Structured healthy scene (smooth gradient so spatial_corr is high)
    ys = np.linspace(40, 200, 120, dtype=np.float32)[:, None]
    xs = np.linspace(20, 180, 160, dtype=np.float32)[None, :]
    r_ch, g_ch, b_ch = np.broadcast_arrays(ys + xs * 0.2, ys * 0.8 + 10, xs)
    scene_a = np.stack([r_ch, g_ch, b_ch], axis=-1).clip(0, 255).astype(np.uint8)
    assert wake.evaluate(scene_a, now=2.0).wake is True  # first_frame
    for k in range(5):
        assert wake.evaluate(scene_a, now=2.5 + k * 0.5).wake is False  # sleep_static
    assert wake.sleep_ratio > 0.7

    # Distinct new object/scene -> scene_change wakes
    scene_b = (255 - scene_a).astype(np.uint8)
    d_change = wake.evaluate(scene_b, now=6.0)
    assert d_change.wake is True and d_change.reason == "scene_change"

    # Presence tracker & EpistemicTurnRouter
    tracker = ElapsedTimePresenceTracker(tau_s=4.0)
    lvl = tracker.observe("Owner", confidence=1.0, now=10.0)
    assert lvl >= 0.7
    assert tracker.active_people(now=11.0)[0]["name"] == "Owner"

    router = EpistemicTurnRouter()
    assert router.route(text="hello", is_own_voice=True).decision == VETO
    assert router.route(text="what am I holding?").decision == ACT_LOCAL


def test_own_voice_guard_rejects_echo_and_accepts_interruption() -> None:
    guard = OwnVoiceGuard()
    guard.record_assistant_speech("The brass key is hidden inside the red thermos on the top shelf.", now=100.0)

    # Leaked substring from speakers -> rejected
    sub = guard.check_candidate("hidden inside the red thermos on the top shelf", now=102.0)
    assert sub.is_own_voice is True

    # Genuine human interruption -> accepted
    human = guard.check_candidate("Wait stop, what am I holding right now?", now=102.5)
    assert human.is_own_voice is False
    assert guard.snapshot()["own_voice_rejected"] == 1


def test_native_duplex_grace_window_and_sustained_barge_in() -> None:
    barges: list[float] = []
    utterances: list[bytes] = []
    duplex = NativeFullDuplexAudio(
        sample_rate=16000,
        block_ms=20,
        barge_in_ms=200,
        tts_start_grace_ms=250,
        silence_hangover_ms=120,
        min_speech_ms=160,
        on_barge_in=lambda: barges.append(time.monotonic()),
        on_utterance=utterances.append,
    )
    t_axis = np.linspace(0, 0.02, 320, dtype=np.float32)
    voice_block = (0.18 * np.sin(2 * np.pi * 240 * t_axis)).astype(np.float32)
    quiet_block = (0.002 * np.sin(2 * np.pi * 120 * t_axis)).astype(np.float32)

    # Simulate active TTS playback starting at t=10.0
    duplex._playing = True
    duplex._tts_started_at = 10.0

    # Loud blocks INSIDE 250 ms start-grace MUST NOT false-trigger barge-in
    for i in range(10):
        duplex.process_mic_block(voice_block, now=10.0 + i * 0.02)
    assert len(barges) == 0

    # Sustained 200 ms voice AFTER start-grace MUST fire barge-in and clear playback
    for i in range(12):
        duplex.process_mic_block(voice_block, now=10.30 + i * 0.02)
    assert len(barges) == 1
    assert duplex.is_playing is False

    # Trailing silence closes utterance and emits PCM16
    for i in range(8):
        duplex.process_mic_block(quiet_block, now=10.60 + i * 0.02)
    assert len(utterances) == 1
    assert len(utterances[0]) > 0

    gate = DuplexModeGate("full")
    rid = gate.begin_response()
    assert gate.accepts_capture() is True
    gate.set_mode("half")
    assert gate.accepts_capture() is False
    gate.finish_response(rid)
    assert gate.accepts_capture() is True


def test_native_duplex_detects_soft_desk_webcam_aec_speech() -> None:
    """Soft desk speech (~0.008 RMS after Apple Voice Processing AEC) must still emit an utterance."""
    utterances: list[bytes] = []
    duplex = NativeFullDuplexAudio(
        sample_rate=16000,
        block_ms=20,
        silence_hangover_ms=120,
        min_speech_ms=160,
        on_utterance=utterances.append,
    )
    t_axis = np.linspace(0, 0.02, 320, dtype=np.float32)
    ambient = (0.002 * np.sin(2 * np.pi * 100 * t_axis)).astype(np.float32)
    soft_desk_speech = (0.016 * np.sin(2 * np.pi * 240 * t_axis)).astype(np.float32)  # ~0.0113 RMS

    for i in range(15):
        duplex.process_mic_block(ambient, now=1.0 + i * 0.02)
    for i in range(12):
        duplex.process_mic_block(soft_desk_speech, now=2.0 + i * 0.02)
    for i in range(8):
        duplex.process_mic_block(ambient, now=2.3 + i * 0.02)

    assert len(utterances) == 1
    assert duplex.utterances_emitted == 1


def test_host_duplex_filters_whisper_non_speech_hallucinations() -> None:
    from jaeger_ai.interfaces.nexus.host_duplex import _clean_transcript_for_chat, _is_incomplete_trailing_clause

    assert _clean_transcript_for_chat("[BLANK_AUDIO]") == ""
    assert _clean_transcript_for_chat("[INAUDIBLE] [chuckles]") == ""
    assert _clean_transcript_for_chat("  (music) ... ") == ""
    assert _clean_transcript_for_chat("Um...") == ""
    assert _clean_transcript_for_chat("Uh.") == ""
    assert _clean_transcript_for_chat("[chuckles] Hey Jaeger, turn the desk light on.") == "Hey Jaeger, turn the desk light on."
    assert _is_incomplete_trailing_clause("That's one bug. Let's see if we can turn your") is True
    assert _is_incomplete_trailing_clause("Um...") is True
    assert _is_incomplete_trailing_clause("Turn the desk light on.") is False


def test_fast_first_clause_extraction_and_thinking_earcon() -> None:
    from jaeger_ai.interfaces.nexus.host_duplex import _extract_clauses

    # Clause 0 splits eagerly on short punctuation or comma after >= 20 chars for low TTFB
    c0, rest0 = _extract_clauses("Sure thing — I'm checking your desk light right now.", first_clause=True)
    assert c0[0].startswith("Sure thing")
    assert "checking" in (c0[1] if len(c0) > 1 else rest0)

    c1, rest1 = _extract_clauses("On it, let me pull up your calendar and check.", first_clause=True)
    assert c1 == ["On it, let me pull up your calendar and check."] or len(c1) >= 1

    # Subsequent clauses wait for full sentence boundaries >= 24 chars
    c2, rest2 = _extract_clauses("Short bit, still going", first_clause=False)
    assert c2 == []
    assert rest2 == "Short bit, still going"

    # Thinking earcon generates valid PCM16 safely when running
    pcm_played: list[bytes] = []
    duplex = NativeFullDuplexAudio()
    duplex._running = True
    duplex.play_pcm16 = lambda pcm, sample_rate=24000: pcm_played.append(pcm)  # type: ignore[method-assign]
    duplex.play_thinking_earcon()
    assert len(pcm_played) == 1
    assert len(pcm_played[0]) > 1000


def test_speech_classifier_rejects_adapted_stationary_noise() -> None:
    rng = np.random.default_rng(7)
    utterances: list[bytes] = []
    duplex = NativeFullDuplexAudio(
        sample_rate=16000,
        block_ms=20,
        vad_threshold=0.006,
        silence_hangover_ms=100,
        min_speech_ms=120,
        on_utterance=utterances.append,
    )
    assert duplex.status()["vad_backend"] in ("webrtcvad", "silero_onnx", "rms")
    # Let the local speech classifier adapt to quiet ambient room noise first (~0.5 s)
    for i in range(25):
        quiet = rng.normal(0.0, 0.003, 320).astype(np.float32)
        duplex.process_mic_block(quiet, now=0.5 + i * 0.02)
    # Then feed stationary broadband fan/room noise above the raw RMS threshold (~0.009 RMS)
    for i in range(30):
        noise = rng.normal(0.0, 0.009, 320).astype(np.float32)
        duplex.process_mic_block(noise, now=1.2 + i * 0.02)
    # If webrtcvad/silero is active, adapted stationary noise should be dropped rather than emitted
    if duplex.status()["vad_backend"] != "rms":
        assert duplex.vad_non_speech_drops > 0
        assert len(utterances) == 0


def test_gateway_coordinator_voice_mode_and_interrupt_abort(tmp_path) -> None:
    import threading
    from jaeger_gateway.coordinator import ACTIVE_RUN_CONTEXT, RunCoordinator
    from jaeger_gateway.store import GatewayStore
    from jaeger_gateway.stream import SessionEventHub

    store = GatewayStore(tmp_path / "gw.sqlite3")
    hub = SessionEventHub()
    seen_contexts: list[dict] = []
    first_started = threading.Event()
    release_first = threading.Event()
    aborted_flag = threading.Event()

    def executor(sid, prompt, gen, ev_hub, images=None):
        ctx = dict(ACTIVE_RUN_CONTEXT.get() or {})
        seen_contexts.append({"prompt": prompt, "voice_mode": ctx.get("voice_mode")})
        if prompt == "first":
            first_started.set()
            # Wait briefly so interrupt can abort the mailbox
            for _ in range(40):
                mb = coord.get_active_mailbox(sid)
                if mb is not None and mb.abort_event.is_set():
                    aborted_flag.set()
                    return {"ok": False, "verdict": "cancelled", "content": ""}
                time.sleep(0.02)
            release_first.wait(timeout=1.0)
        return {"ok": True, "verdict": "complete", "content": f"reply:{prompt}"}

    coord = RunCoordinator(store=store, hub=hub, executor=executor)
    try:
        sid = "sess_voice_test"
        store.create_session(session_id=sid, title="Voice Test")
        _, f1 = coord.submit(sid, "first", voice_mode=True, multitask_strategy="interrupt")
        assert first_started.wait(timeout=2.0)
        _, f2 = coord.submit(sid, "second", voice_mode=True, multitask_strategy="interrupt")
        r2 = f2.result(timeout=5.0)
        assert aborted_flag.is_set()
        assert r2["content"] == "reply:second"
        assert all(c["voice_mode"] is True for c in seen_contexts)
    finally:
        coord.close()


def test_internal_speaker_selection_and_interference_only_ducking() -> None:
    from jaeger_droid.avaudio_duplex import find_internal_speaker_device
    from jaeger_ai.interfaces.nexus.host_duplex import InterferenceDuckingGuard

    fake_devices = {
        "ok": True,
        "default_input": 98,
        "default_output": 92,
        "devices": [
            {"id": 92, "name": "LG UltraFine Display Audio", "transport": "usb", "is_virtual": False, "has_output": True},
            {"id": 86, "name": "Mac Studio Speakers", "transport": "bltn", "is_virtual": False, "has_output": True},
            {"id": 64, "name": "Jump Desktop Audio", "transport": "virt", "is_virtual": True, "has_output": True},
        ],
    }
    picked = find_internal_speaker_device(fake_devices)
    assert picked is not None
    assert picked["id"] == 86
    assert picked["name"] == "Mac Studio Speakers"

    vol_state = {"vol": 60}
    guard = InterferenceDuckingGuard(
        trigger_hits=2,
        window_s=15.0,
        duck_factor=0.7,
        restore_after_s=10.0,
        get_volume=lambda: vol_state["vol"],
        set_volume=lambda v: vol_state.__setitem__("vol", v),
    )
    # Single stray hit must NOT lower external volume
    assert guard.record_interference(now=100.0) is False
    assert vol_state["vol"] == 60
    # Repeated interference ducks moderately and remembers exact prior volume
    assert guard.record_interference(now=104.0) is True
    assert vol_state["vol"] == 42
    assert guard.snapshot()["ducked"] is True
    # Restores exact original volume once interference clears
    assert guard.maybe_restore(now=110.0) is False
    assert guard.maybe_restore(now=115.0) is True
    assert vol_state["vol"] == 60
    assert guard.snapshot()["ducked"] is False


def test_awareness_brief_distinguishes_standby_from_global_estop_and_voice_barge_in_silent(tmp_path) -> None:
    import threading
    from jaeger_cognition.world_model import WorldModelStore
    from jaeger_gateway.coordinator import RunCoordinator
    from jaeger_gateway.store import GatewayStore
    from jaeger_gateway.stream import SessionEventHub

    wm = WorldModelStore(tmp_path / "wm")
    brief = wm.build_awareness_brief(
        governor={"host_available_gb": 12.0, "estop_active": False, "idle_life_enabled": True},
        droid={"awake": False, "sleeping": True, "estop_latched": False, "pose": {"tracking": False}},
    )
    assert "Global E-Stop=clear" in brief
    assert "NOT an E-Stop" in brief

    # Voice barge-in cancellation must settle cleanly without polluting chat history with Aborted bubbles
    store = GatewayStore(tmp_path / "gw_barge.sqlite3")
    hub = SessionEventHub()
    started = threading.Event()

    def executor(sid, prompt, gen, ev_hub, images=None):
        started.set()
        for _ in range(40):
            mb = coord.get_active_mailbox(sid)
            if mb is not None and mb.abort_event.is_set():
                return {"ok": False, "verdict": "loop_halted", "content": "Aborted: Voice barge-in"}
            time.sleep(0.02)
        return {"ok": True, "verdict": "complete", "content": "finished"}

    coord = RunCoordinator(store=store, hub=hub, executor=executor)
    try:
        sid = "sess_barge_clean"
        store.create_session(session_id=sid, title="Barge Test")
        _, f1 = coord.submit(sid, "hello", voice_mode=True)
        assert started.wait(timeout=2.0)
        coord.cancel_active(sid, reason="Voice barge-in")
        r1 = f1.result(timeout=5.0)
        assert r1["verdict"] == "interrupted"
        msgs = store.list_messages(sid)
        assert [m for m in msgs if m["role"] == "assistant"] == []
    finally:
        coord.close()


def test_audio_output_tool_lists_and_matches_devices_without_hardware_mutation(monkeypatch) -> None:
    import jaeger_droid
    from jaeger_gateway.runtime import ModularGatewayRuntime
    from jaeger_loop.loop import _CORE_DIRECT_TOOLS

    assert "audio_output" in _CORE_DIRECT_TOOLS
    assert "desk_light" in _CORE_DIRECT_TOOLS

    fake_devices = {
        "ok": True,
        "default_output": {"id": 92, "name": "LG UltraFine Display Audio"},
        "devices": [
            {"id": 86, "name": "Mac Studio Speakers", "transport": "bltn", "has_output": True, "is_virtual": False},
            {"id": 92, "name": "LG UltraFine Display Audio", "transport": "usb ", "has_output": True, "is_virtual": False},
            {"id": 98, "name": "Insta360 Link 2", "transport": "usb ", "has_output": False, "is_virtual": False},
            {"id": 105, "name": "BlackHole 2ch", "transport": "virt", "has_output": True, "is_virtual": True},
        ],
    }
    switched: list[int] = []

    monkeypatch.setattr(jaeger_droid, "list_coreaudio_devices", lambda: fake_devices)
    monkeypatch.setattr(
        jaeger_droid,
        "set_default_coreaudio_output",
        lambda device_id: (switched.append(int(device_id)) or {"ok": True, "device_id": int(device_id)}),
    )

    rt = ModularGatewayRuntime.__new__(ModularGatewayRuntime)
    listed = rt._audio_output_tool({"action": "list"})
    assert listed["ok"] is True
    assert [d["id"] for d in listed["outputs"]] == [86, 92, 105]

    assert rt._audio_output_tool({"action": "set_output", "device": "LG monitor"})["device_id"] == 92
    assert rt._audio_output_tool({"action": "set_output", "device": "internal speakers"})["device_id"] == 86
    assert rt._audio_output_tool({"action": "set_output", "device": "BlackHole"})["device_id"] == 105
    assert rt._audio_output_tool({"action": "set_output", "device": "86"})["device_id"] == 86
    assert switched == [92, 86, 105, 86]

    missing = rt._audio_output_tool({"action": "set_output", "device": "nonexistent bluetooth speaker"})
    assert missing["ok"] is False
    assert "No matching output device" in missing["error"]
