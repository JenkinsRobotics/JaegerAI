"""Unit tests for native Apple AEC full-duplex audio, 3-way own-voice rejection, and sensory gates."""

from __future__ import annotations

import pytest


def test_nexus_pages_can_start_when_native_audio_initialization_fails(monkeypatch, tmp_path):
    import json
    from types import SimpleNamespace
    from unittest.mock import Mock
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen

    from jaeger_ai.interfaces.nexus import host_duplex, serve

    native = Mock(side_effect=TypeError("Fixture audio constructor is incompatible"))
    monkeypatch.setattr(host_duplex, "NativeFullDuplexAudio", native)
    monkeypatch.setenv("JAEGER_DISABLE_NATIVE_DECK", "1")
    monkeypatch.setattr(serve, "_issue_native_token", lambda: "fixture")
    monkeypatch.setattr(serve.shell, "load", lambda: {})
    monkeypatch.setattr(serve, "SCREEN", tmp_path)
    (tmp_path / "index.html").write_text("Embedded Studio fixture", encoding="utf-8")

    screen = serve.Screen(SimpleNamespace(), SimpleNamespace(), {}).start()
    try:
        with urlopen(screen.url + "?view=assignments", timeout=2) as response:
            assert response.read() == b"Embedded Studio fixture"
        with urlopen(screen.url + "duplex/status", timeout=2) as response:
            assert json.load(response)["audio"]["running"] is False
        native.assert_not_called()

        start = Request(screen.url + "duplex/start", data=b"{}", headers={"X-Jaeger": "fixture"})
        with pytest.raises(HTTPError) as error:
            urlopen(start, timeout=2)
        with error.value as response:
            assert response.code == 503
            assert "Fixture audio constructor" in json.load(response)["error"]
        with urlopen(screen.url + "?view=logs", timeout=2) as response:
            assert response.read() == b"Embedded Studio fixture"
    finally:
        screen.stop()
    native.assert_called_once()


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

    # Short identifier echo from TTS (e.g. "sub_ops_9199c621" heard back as "Sub-ops.") -> rejected
    guard.record_assistant_speech("Done — I spun up sub_ops_9199c621 to compare Hermes.", now=110.0)
    assert guard.check_candidate("Sub-ops.", now=113.0).is_own_voice is True
    assert guard.check_candidate("sub ops for her.", now=113.5).is_own_voice is True

    # Genuine human interruption -> accepted
    human = guard.check_candidate("Wait stop, what am I holding right now?", now=102.5)
    assert human.is_own_voice is False
    assert guard.snapshot()["own_voice_rejected"] == 3


def test_split_audio_without_hardware_aec_never_self_barges_or_loops() -> None:
    barges: list[float] = []
    utterances: list[bytes] = []
    duplex = NativeFullDuplexAudio(
        sample_rate=16000,
        block_ms=20,
        barge_in_ms=150,
        tts_start_grace_ms=180,
        silence_hangover_ms=120,
        min_speech_ms=160,
        on_barge_in=lambda: barges.append(time.monotonic()),
        on_utterance=utterances.append,
    )
    duplex._running = True
    duplex._split_audio_routing = True
    duplex._vp_active = False  # Hardware AEC off on split Mac Studio Speakers
    duplex._playing = True
    duplex._tts_started_at = 10.0

    t_axis = np.linspace(0, 0.02, 320, dtype=np.float32)
    speaker_bleed = (0.22 * np.sin(2 * np.pi * 240 * t_axis)).astype(np.float32)
    quiet = (0.002 * np.sin(2 * np.pi * 120 * t_axis)).astype(np.float32)

    # Loud speaker output during TTS playback must NOT self-barge or emit an utterance
    for i in range(30):
        duplex.process_mic_block(speaker_bleed, now=10.30 + i * 0.02)
    assert len(barges) == 0
    assert len(utterances) == 0

    # Room reverb immediately after playback ends (within 0.75 s cooldown) must also be dropped
    duplex._playing = False
    duplex._playback_ended_at = 11.0
    for i in range(20):
        duplex.process_mic_block(speaker_bleed, now=11.05 + i * 0.02)
    assert len(utterances) == 0

    # Real human speech AFTER cooldown completes is captured normally
    for i in range(15):
        duplex.process_mic_block(speaker_bleed, now=12.0 + i * 0.02)
    for i in range(10):
        duplex.process_mic_block(quiet, now=12.35 + i * 0.02)
    assert len(utterances) == 1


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
    assert "LATCHED" not in brief
    assert "Droid Body:" not in brief
    awake_brief = wm.build_awareness_brief(
        governor={"host_available_gb": 12.0, "estop_active": False, "idle_life_enabled": True},
        droid={"awake": True, "sleeping": False, "estop_latched": False, "pose": {"tracking": True}},
    )
    assert "Droid Body: awake (tracking)" in awake_brief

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


def test_avaudio_stuck_playback_recovery_and_input_stall_watchdog() -> None:
    duplex = NativeFullDuplexAudio()
    # Tightened v1.0.9 full-duplex turn latency defaults
    assert duplex.barge_in_ms == 150
    assert abs(duplex.tts_start_grace_s - 0.18) < 1e-6
    assert duplex.silence_hangover_ms == 460
    assert duplex.endpoint_probe_ms == 260

    # Simulate CoreAudio dropping a buffer completion callback while play queue is empty
    duplex._running = True
    duplex._playing = True
    duplex._queued_buffers = 2
    duplex._play_deadline_mono = 100.0
    assert duplex.check_playback_stuck(now=99.0) is False
    assert duplex._playing is True
    assert duplex.check_playback_stuck(now=100.5) is True
    assert duplex._playing is False
    assert duplex._queued_buffers == 0
    assert duplex.stuck_playback_recoveries == 1

    # Simulate CoreAudio input tap stall beyond watchdog timeout
    duplex._last_input_cb_at = 200.0
    assert duplex.check_input_stall(now=203.0) is False
    assert duplex.check_input_stall(now=207.0) is True
    st = duplex.status()
    assert st["stuck_playback_recoveries"] == 1
    assert st["watchdog_restarts"] == 0


def test_voice_worker_auto_restart_supervisor_and_cancel_tts(tmp_path, monkeypatch) -> None:
    import sys
    import jaeger_ai.interfaces.nexus.voice as voice_mod

    fake_worker = tmp_path / "fake_voice_worker.py"
    fake_worker.write_text(
        "import json, sys\n"
        "print(json.dumps({'ready': True, 'why': '', 'report': {'engine': 'kokoro'}}), flush=True)\n"
        "for line in sys.stdin:\n"
        "    msg = json.loads(line)\n"
        "    op = msg.get('op')\n"
        "    if op == 'ping':\n"
        "        print(json.dumps({'id': msg['id'], 'ok': True, 'pong': True}), flush=True)\n"
        "    elif op == 'cancel_tts':\n"
        "        print(json.dumps({'id': msg['id'], 'ok': True, 'cancelled': True}), flush=True)\n"
        "    elif op == 'crash':\n"
        "        sys.exit(1)\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(voice_mod, "WORKER", fake_worker)

    v = voice_mod.Voice(python=sys.executable, auto_restart=True, max_consecutive_crashes=3).start()
    try:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and not v.ready:
            time.sleep(0.02)
        assert v.ready is True
        assert v.ping(timeout=2.0) is True
        assert v.cancel_tts().get("cancelled") is True

        # Trigger a sudden worker crash; supervisor must auto-restart and recover readiness
        with pytest.raises(RuntimeError):
            v._ask({"op": "crash"}, timeout=2.0)

        deadline = time.monotonic() + 6.0
        while time.monotonic() < deadline and (v.restart_count < 1 or not v.ready):
            time.sleep(0.05)
        assert v.restart_count >= 1
        assert v.ready is True
        assert v.ping(timeout=2.0) is True
    finally:
        v.close()
        restarts_after_close = v.restart_count
        time.sleep(0.15)
        assert v.restart_count == restarts_after_close


def test_host_duplex_fast_path_replaces_stale_and_skips_room_check_when_watch_off(monkeypatch) -> None:
    import base64
    from jaeger_ai.interfaces.nexus.host_duplex import HostFullDuplexController
    from jaeger_ai.interfaces.nexus.live_turn import CancelScope, LiveMultimodalMetrics

    monkeypatch.delenv("JAEGER_DUPLEX_TTS_ENGINE", raising=False)
    assert HostFullDuplexController._duplex_tts_engine() == "kokoro"
    monkeypatch.setenv("JAEGER_DUPLEX_TTS_ENGINE", "auto")
    assert HostFullDuplexController._duplex_tts_engine() is None
    monkeypatch.delenv("JAEGER_DUPLEX_TTS_ENGINE", raising=False)

    gw_calls: list[tuple[str, str, dict]] = []
    bridge_sends: list[dict] = []
    cancel_tts_calls: list[int] = []

    class FakeGW:
        def call(self, method: str, path: str, body: dict | None = None, timeout: float = 1.0):
            gw_calls.append((method, path, dict(body or {})))
            if path == "/v1/watch/room-check":
                return 200, {"accepted": True}
            return 200, {"ok": True}

    class FakeVoice:
        def cancel_tts(self):
            cancel_tts_calls.append(1)
            return {"ok": True, "cancelled": True}

    class FakeBridge:
        def __init__(self):
            self.gw = FakeGW()
            self.voice = FakeVoice()

        def send(self, payload: dict):
            bridge_sends.append(dict(payload))
            return {"ok": True}

    class FakeWatchLive:
        running = False

    class FakeScreen:
        def __init__(self):
            self.bridge = FakeBridge()
            self.watch_live = FakeWatchLive()
            self.cancel_scope = CancelScope()
            self.live_metrics = LiveMultimodalMetrics()
            self.spoken_engines: list[str | None] = []

        def transcribe(self, pcm_b64: str) -> str:
            return "turn on the desk light"

        def speak(self, text: str, *, generation: int, engine: str | None = None) -> dict:
            self.spoken_engines.append(engine)
            return {"pcm": base64.b64encode(b"\x00\x00" * 120).decode("ascii"), "rate": 24000, "ms": 12}

    screen = FakeScreen()
    ctrl = HostFullDuplexController(screen)

    # Replace-with-newest utterance queue semantics
    ctrl._on_utterance_pcm(b"old-pcm")
    ctrl._on_utterance_pcm(b"new-pcm")
    assert ctrl._final_pcm == b"new-pcm"
    assert ctrl.utterances_dropped == 1

    # Watch-Along OFF -> ZERO /v1/watch/room-check HTTP calls on utterance or speak_direct
    ctrl._handle_utterance(b"\x01\x00" * 160)
    assert len(bridge_sends) == 1
    assert bridge_sends[0]["text"] == "turn on the desk light"
    assert not any(p == "/v1/watch/room-check" for _, p, _ in gw_calls)

    ctrl._audio = ctrl._create_audio()
    ctrl._audio._running = True
    ctrl._audio.play_pcm16 = lambda pcm, sample_rate=24000: None  # type: ignore[method-assign]
    sp = ctrl.speak_direct("Ready.")
    assert sp["spoken"] is True
    assert screen.spoken_engines == ["kokoro"]
    assert not any(p == "/v1/watch/room-check" for _, p, _ in gw_calls)

    # Watch-Along ON -> /v1/watch/room-check IS consulted
    screen.watch_live.running = True
    ctrl._handle_utterance(b"\x01\x00" * 160)
    assert any(p == "/v1/watch/room-check" for _, p, _ in gw_calls)

    # Barge-in interrupt forwards cancel_tts asynchronously to Voice worker
    ctrl.interrupt(defer_gateway=True, playback_stop_requested=True)
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and not cancel_tts_calls:
        time.sleep(0.01)
    assert len(cancel_tts_calls) == 1


def test_nexus_browser_voice_routes_match_full_duplex_fast_path() -> None:
    import json
    import urllib.request
    from jaeger_ai.interfaces.nexus.serve import Screen

    gw_calls: list[tuple[str, str, dict]] = []
    bridge_sends: list[dict] = []
    cancel_tts_calls: list[int] = []

    class FakeGW:
        def call(self, method: str, path: str, body: dict | None = None, timeout: float = 1.0):
            gw_calls.append((method, path, dict(body or {})))
            return 200, {"accepted": True}

    class FakeVoice:
        ready = True
        why = ""
        report = {"hearing": True, "engine": "kokoro"}

        def hear(self, pcm_b64: str) -> str:
            return "[chuckles] hey jaeger check status"

        def say(self, text: str, *, voice=None, engine=None, instruct=None) -> dict:
            return {"pcm": "AAAA", "rate": 24000, "ms": 15, "engine": engine or "kokoro", "voice": voice or "af_heart"}

        def cancel_tts(self) -> dict:
            cancel_tts_calls.append(1)
            return {"ok": True, "cancelled": True}

    class FakeBridge:
        def __init__(self):
            self.gw = FakeGW()
            self.voice = FakeVoice()
            self.character_id = "jaeger"

        def send(self, payload: dict):
            bridge_sends.append(dict(payload))
            return {"ok": True}

        def listen(self):
            import queue
            return queue.Queue()

        def unlisten(self, q):
            pass

    class FakeActions:
        def run(self, name, arg):
            return {}

    screen = Screen(FakeBridge(), FakeActions(), {"name": "Jaeger", "faces": [{"id": "jaeger", "voice": "af_heart"}]}, port=0).start()
    try:
        def _post(path: str, payload: dict) -> dict:
            req = urllib.request.Request(
                screen.url.rstrip("/") + path,
                data=json.dumps(payload).encode("utf-8"),
                method="POST",
                headers={"Content-Type": "application/json", "X-Jaeger": "1"},
            )
            with urllib.request.urlopen(req, timeout=3.0) as resp:  # noqa: S310
                return json.loads(resp.read().decode("utf-8"))

        # Watch-Along OFF -> /agent/audio cleans Whisper tags, skips /v1/watch/room-check, and sets voice_mode+interrupt
        res_audio = _post("/agent/audio", {"pcm": "AAAA"})
        assert res_audio["heard"] == "hey jaeger check status"
        assert bridge_sends[-1]["voice_mode"] is True
        assert bridge_sends[-1]["multitask_strategy"] == "interrupt"
        assert not any(p == "/v1/watch/room-check" for _, p, _ in gw_calls)

        # /agent/speak with live generation defaults to fast Kokoro and skips /v1/watch/room-check when Watch-Along OFF
        res_speak = _post("/agent/speak", {"text": "On it.", "generation": res_audio["generation"]})
        assert res_speak["ok"] is True
        assert res_speak["engine"] == "kokoro"
        assert not any(p == "/v1/watch/room-check" for _, p, _ in gw_calls)

        # /agent/interrupt cancels Voice worker TTS asynchronously even when host_duplex is not running
        res_int = _post("/agent/interrupt", {})
        assert res_int["ok"] is True
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not cancel_tts_calls:
            time.sleep(0.01)
        assert len(cancel_tts_calls) == 1
    finally:
        screen.stop()
