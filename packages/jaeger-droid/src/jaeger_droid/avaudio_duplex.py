"""Native macOS Apple AVAudioEngine Full-Duplex I/O with Hardware Voice Processing AEC.

Combines the proven Jenkins Robotics audio building blocks inside standalone ``jaeger-droid``
(zero ``jaeger_os`` / ``jaeger_ai`` / PortAudio dependencies):
  - Single unified ``AVAudioEngine`` hosting BOTH ``inputNode`` (``setVoiceProcessingEnabled_(True)``
    for FaceTime-grade Apple AEC + Noise Suppression + AGC) AND ``AVAudioPlayerNode`` ->
    ``mainMixerNode`` so Apple's Voice Processing AudioUnit gets a sample-accurate internal
    far-end echo reference.
  - ``DuplexModeGate`` (half / full duplex mode policy).
  - ``OwnVoiceGuard`` (3-way self-echo & barge-in protection: Apple hardware AEC +
    rolling assistant-reply similarity guard + 250 ms TTS start-grace + 200 ms sustained-voice
    barge-in debounce).
  - Adaptive RMS VAD + ``CrossSensorSurpriseGate`` + 350 ms pre-roll ring buffer + ~1 Hz partial
    utterance callback + instant sample-level ``interrupt_playback()`` (< 5 ms hardware cutoff).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from difflib import SequenceMatcher
import math
import os
import queue
import re
import sys
import threading
import time
from typing import Any, Callable

try:
    import numpy as np
except ImportError:  # pragma: no cover — optional on headless / Portable Core installs
    np = None  # type: ignore[assignment]

from .sensory_gate import VETO, CrossSensorSurpriseGate
import logging

logger = logging.getLogger(__name__)

from .avaudio_devices import (
    _default_coreaudio_device,
    avaudio_available,
    find_internal_speaker_device,
    list_coreaudio_devices,
    set_default_coreaudio_output,
)
from .avaudio_guards import (
    _ECHO_STOPWORDS,
    _WORD_RE,
    DuplexModeGate,
    EchoCheckResult,
    OwnVoiceGuard,
    SpeechActivityClassifier,
    _resample_linear,
)
from .avaudio_playback import NativeDuplexPlaybackMixin


def _teardown_failed_engine(input_node: Any, engine: Any) -> None:
    try:
        if input_node is not None:
            input_node.removeTapOnBus_(0)
        if engine is not None:
            engine.stop()
            engine.reset()
    except Exception as exc:  # noqa: BLE001
        logger.debug("_teardown_failed_engine: suppressed %s: %s", type(exc).__name__, exc, exc_info=True)


class NativeFullDuplexAudio(NativeDuplexPlaybackMixin):
    """Single-AVAudioEngine full-duplex capture (with Apple AEC) + low-latency playback."""

    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        playback_rate: int = 24000,
        block_ms: int = 20,
        voice_processing: bool = True,
        prefer_internal_speakers: bool = True,
        input_device_id: int | None = None,
        output_device_id: int | None = None,
        barge_in_ms: int = 150,
        tts_start_grace_ms: int = 180,
        silence_hangover_ms: int = 460,
        endpoint_probe_ms: int = 260,
        min_speech_ms: int = 260,
        max_speech_ms: int = 14000,
        pre_roll_ms: int = 360,
        partial_interval_ms: int = 900,
        input_watchdog_timeout_s: float = 6.0,
        playback_stuck_grace_s: float = 2.0,
        vad_threshold: float | None = None,
        on_utterance: Callable[[bytes], None] | None = None,
        on_partial: Callable[[bytes], None] | None = None,
        on_endpoint_probe: Callable[[bytes, int, float], None] | None = None,
        on_barge_in: Callable[[], None] | None = None,
        on_vad_state: Callable[[str], None] | None = None,
        surprise_gate: CrossSensorSurpriseGate | None = None,
    ) -> None:
        self.sample_rate = int(sample_rate)
        self.playback_rate = int(playback_rate)
        self.block_ms = int(block_ms)
        self.block_samples = max(160, int(self.sample_rate * self.block_ms / 1000))
        self.voice_processing = bool(voice_processing)
        env_internal = (os.environ.get("JAEGER_DUPLEX_PREFER_INTERNAL_SPEAKERS") or "").strip().lower()
        if env_internal in ("0", "false", "no", "off"):
            self.prefer_internal_speakers = False
        elif env_internal in ("1", "true", "yes", "on"):
            self.prefer_internal_speakers = True
        else:
            self.prefer_internal_speakers = bool(prefer_internal_speakers)
        self.input_device_id = input_device_id
        self.output_device_id = output_device_id
        self._selected_device_ids: dict[str, int] = {}
        self._device_route_modes: dict[str, str] = {}
        self._output_device_name = ""
        self._split_audio_routing = False
        self._other_audio_ducking = "off"
        self._aec_error = ""
        self.barge_in_ms = int(barge_in_ms)
        self.tts_start_grace_s = float(tts_start_grace_ms) / 1000.0
        self.silence_hangover_ms = int(silence_hangover_ms)
        self.endpoint_probe_ms = max(120, int(endpoint_probe_ms))
        self.min_speech_ms = int(min_speech_ms)
        self.max_speech_ms = int(max_speech_ms)
        self._input_watchdog_timeout_s = max(2.0, float(input_watchdog_timeout_s))
        self._playback_stuck_grace_s = max(0.5, float(playback_stuck_grace_s))
        self.pre_roll_blocks = max(3, int(math.ceil(pre_roll_ms / max(1, self.block_ms))))
        self.partial_interval_s = max(0.35, float(partial_interval_ms) / 1000.0)
        if vad_threshold is not None:
            self.vad_threshold = max(0.0015, float(vad_threshold))
        else:
            env_vad = (os.environ.get("JAEGER_DUPLEX_VAD_THRESHOLD") or "").strip()
            try:
                self.vad_threshold = max(0.002, float(env_vad)) if env_vad else 0.009
            except ValueError:
                self.vad_threshold = 0.009

        self._on_utterance = on_utterance
        self._on_partial = on_partial
        self._on_endpoint_probe = on_endpoint_probe
        self._endpoint_revision = 0
        self._endpoint_sent = False
        self._endpoint_result: tuple[int, bool] | None = None
        self._on_barge_in = on_barge_in
        self._on_vad_state = on_vad_state
        self.surprise_gate = surprise_gate or CrossSensorSurpriseGate()
        self.mode_gate = DuplexModeGate("full")

        self._lock = threading.Lock()
        self._engine: Any = None
        self._play_engine: Any = None
        self._player: Any = None
        self._play_fmt: Any = None
        self._hw_rate: float = 48000.0
        self._hw_channels: int = 1
        self._running = False
        self._vp_active = False

        # Playback state
        self._play_q: queue.Queue[tuple[int, np.ndarray] | None] = queue.Queue()
        self._pending_player_stop: float | None = None
        self._play_worker: threading.Thread | None = None
        self._watchdog_thread: threading.Thread | None = None
        self._stop_ev = threading.Event()
        self._queued_buffers = 0
        self._pending_cbs: list[Any] = []
        self._playing = False
        self._tts_started_at = 0.0
        self._playback_ended_at = 0.0
        self._play_deadline_mono = 0.0
        self.no_aec_cooldown_s = 0.75
        self._play_epoch = 0
        self._last_input_cb_at = 0.0
        self._input_callbacks = 0
        self._last_watchdog_restart_at = 0.0

        # VAD + pre-roll state
        self._carry = np.zeros(0, dtype=np.float32) if np is not None else []
        self._pre_roll: deque[np.ndarray] = deque(maxlen=self.pre_roll_blocks)
        self._speech_chunks: list[np.ndarray] = []
        self._in_speech = False
        self._speech_ms = 0.0
        self._silence_ms = 0.0
        self._effective_hangover_ms = float(self.silence_hangover_ms)
        self._barge_loud_ms = 0.0
        self._last_partial_at = 0.0
        self._noise_floor = 0.0018
        self._vad_state = "off"
        vad_env_aggr = (os.environ.get("JAEGER_DUPLEX_VAD_AGGRESSIVENESS") or "2").strip()
        try:
            vad_aggr = int(vad_env_aggr)
        except ValueError:
            vad_aggr = 2
        vad_cls_enabled = (os.environ.get("JAEGER_DUPLEX_SPEECH_VAD") or "1").strip().lower() not in ("0", "false", "off")
        self._speech_vad = SpeechActivityClassifier(
            sample_rate=self.sample_rate,
            aggressiveness=vad_aggr,
            enabled=vad_cls_enabled,
        )

        # Live telemetry
        self.barge_in_count = 0
        self.utterances_emitted = 0
        self.mic_vetoes = 0
        self.vad_non_speech_drops = 0
        self.last_rms = 0.0
        self.last_interrupt_ms: float | None = None
        self.last_error = ""
        self.watchdog_restarts = 0
        self.stuck_playback_recoveries = 0

    @property
    def running(self) -> bool:
        return self._running

    @property
    def is_playing(self) -> bool:
        self.check_playback_stuck()
        with self._lock:
            return self._playing or self._queued_buffers > 0

    def check_playback_stuck(self, *, now: float | None = None) -> bool:
        """Auto-clear stuck ``_playing=True`` if CoreAudio dropped a buffer completion callback."""
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            if not (self._playing or self._queued_buffers > 0):
                return False
            if not self._play_q.empty():
                return False
            if self._play_deadline_mono <= 0.0 or ts <= self._play_deadline_mono:
                return False
            self._queued_buffers = 0
            self._playing = False
            self._playback_ended_at = ts
            self._play_deadline_mono = 0.0
            self.stuck_playback_recoveries += 1
            return True

    def check_input_stall(self, *, now: float | None = None) -> bool:
        """Return True if the live CoreAudio input tap has stopped firing beyond the watchdog threshold."""
        ts = time.monotonic() if now is None else float(now)
        if not self._running or self._last_input_cb_at <= 0.0:
            return False
        return (ts - self._last_input_cb_at) > self._input_watchdog_timeout_s

    def _start_watchdog_locked(self) -> None:
        self._last_input_cb_at = time.monotonic()
        if self._watchdog_thread is None or not self._watchdog_thread.is_alive():
            self._watchdog_thread = threading.Thread(
                target=self._watchdog_loop,
                name="jaeger-duplex-watchdog",
                daemon=True,
            )
            self._watchdog_thread.start()

    def _watchdog_loop(self) -> None:
        while not self._stop_ev.wait(1.0):
            if self._stop_ev.is_set():
                return
            self.check_playback_stuck()
            now = time.monotonic()
            stalled = (not self._running) or self.check_input_stall(now=now)
            if stalled and (now - self._last_watchdog_restart_at) >= max(5.0, self._input_watchdog_timeout_s):
                self._last_watchdog_restart_at = now
                self._restart_audio_engines()

    def _restart_audio_engines(self) -> bool:
        """Self-heal silent AVAudioEngine stalls (e.g. CoreAudio route/config change)."""
        if self._stop_ev.is_set():
            return False
        try:
            self.watchdog_restarts += 1
            self.last_error = "input_tap_stalled_restarting"
            self._teardown_engines_only()
            # Re-run full engine setup cleanly without spawning duplicate worker threads
            self._running = False
            self.start()
            return True
        except Exception as exc:  # noqa: BLE001
            logger.debug("_restart_audio_engines: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
            self.last_error = f"watchdog_restart_failed: {exc}"
            return False

    def _teardown_engines_only(self) -> None:
        with self._lock:
            player, play_engine, engine = self._player, self._play_engine, self._engine
            self._engine = None
            self._play_engine = None
            self._player = None
            self._play_fmt = None
            self._vp_active = False
            self._split_audio_routing = False
            self._pending_cbs.clear()
        try:
            if player is not None:
                player.stop()
            if play_engine is not None:
                play_engine.stop()
            if engine is not None:
                engine.inputNode().removeTapOnBus_(0)
                engine.stop()
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)

    def start(self) -> dict[str, Any]:
        """Start full-duplex audio, routing Jaeger's voice to Mac internal speakers without ducking other audio."""
        if self._running:
            return {"ok": True, "already_running": True, **self.status()}
        self._selected_device_ids.clear()
        self._device_route_modes.clear()
        self._output_device_name = ""
        self._split_audio_routing = False
        self._other_audio_ducking = "off"
        self._aec_error = ""
        try:
            import AVFoundation as av  # type: ignore
        except ImportError as exc:
            self.last_error = str(exc)
            raise RuntimeError("Native full-duplex requires pyobjc-framework-AVFoundation") from exc

        # Resolve target output device: explicit override > built-in Mac internal speakers > system default.
        target_out_id = self.output_device_id
        if target_out_id is None and self.prefer_internal_speakers:
            internal_spk = find_internal_speaker_device()
            if internal_spk is not None and internal_spk.get("id"):
                target_out_id = int(internal_spk["id"])
                self._output_device_name = str(internal_spk.get("name") or "Internal Speakers")

        sys_default_out = _default_coreaudio_device("output")
        # When Jaeger's output device (e.g. Mac Studio Speakers) differs from system default output
        # (e.g. LG UltraFine monitor playing Safari/YouTube), use split dual AVAudioEngines so:
        #   1. Jaeger's voice ALWAYS plays from Mac internal speakers without mutating system default.
        #   2. Mic capture reads cleanly from the real input device (e.g. Insta360 Link 2) with ZERO
        #      macOS VoiceProcessingIO volume ducking on Safari / external monitor audio.
        use_split = bool(target_out_id is not None and sys_default_out is not None and target_out_id != sys_default_out)

        def _tap_block(buffer: Any, _when: Any) -> None:
            try:
                self._on_input_buffer(buffer)
            except Exception as exc:  # noqa: BLE001
                logger.debug("_tap_block: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                print(f"[avaudio-duplex] input tap error: {exc}", file=sys.stderr)

        if use_split and target_out_id is not None:
            eng_in = None
            eng_out = None
            try:
                eng_in = av.AVAudioEngine.alloc().init()
                in_node = eng_in.inputNode()
                if self.input_device_id is not None and _default_coreaudio_device("input") != self.input_device_id:
                    in_node.AUAudioUnit().setDeviceID_error_(self.input_device_id, None)
                    self._selected_device_ids["input"] = self.input_device_id
                    self._device_route_modes["input"] = "explicit_audio_unit"
                else:
                    def_in = _default_coreaudio_device("input")
                    if def_in:
                        self._selected_device_ids["input"] = def_in
                        self._device_route_modes["input"] = "verified_system_default"
                hw_fmt = in_node.inputFormatForBus_(0)
                if hw_fmt is None or float(hw_fmt.sampleRate()) <= 0.0:
                    hw_fmt = in_node.outputFormatForBus_(0)
                if hw_fmt is None or float(hw_fmt.sampleRate()) <= 0.0:
                    raise RuntimeError("AVAudioEngine reports no active input device")
                self._hw_rate = float(hw_fmt.sampleRate())
                self._hw_channels = max(1, int(hw_fmt.channelCount()))
                in_node.installTapOnBus_bufferSize_format_block_(0, self.block_samples, hw_fmt, _tap_block)
                eng_in.prepare()
                ok_in, err_in = eng_in.startAndReturnError_(None)
                if not ok_in:
                    raise RuntimeError(f"Capture engine start failed: {err_in}")

                eng_out = av.AVAudioEngine.alloc().init()
                out_node = eng_out.outputNode()
                pl = av.AVAudioPlayerNode.alloc().init()
                p_fmt = av.AVAudioFormat.alloc().initWithCommonFormat_sampleRate_channels_interleaved_(
                    av.AVAudioPCMFormatFloat32,
                    float(self.playback_rate),
                    1,
                    False,
                )
                eng_out.attachNode_(pl)
                eng_out.connect_to_format_(pl, eng_out.mainMixerNode(), p_fmt)
                res_dev = out_node.AUAudioUnit().setDeviceID_error_(target_out_id, None)
                ok_dev = res_dev[0] if isinstance(res_dev, tuple) else bool(res_dev)
                if not ok_dev or int(out_node.AUAudioUnit().deviceID()) != target_out_id:
                    raise RuntimeError(f"Could not route output to internal speakers ({target_out_id})")
                eng_out.prepare()
                ok_out, err_out = eng_out.startAndReturnError_(None)
                if not ok_out:
                    raise RuntimeError(f"Internal-speaker playback engine start failed: {err_out}")
                pl.play()

                self._selected_device_ids["output"] = target_out_id
                self._device_route_modes["output"] = "internal_speaker_split"
                self._engine = eng_in
                self._play_engine = eng_out
                self._player = pl
                self._play_fmt = p_fmt
                self._vp_active = False
                self._split_audio_routing = True
                self._other_audio_ducking = "off"
                self._stop_ev.clear()
                self._running = True
                self._vad_state = "listening"
                self.last_error = ""
                if self._play_worker is None or not self._play_worker.is_alive():
                    self._play_worker = threading.Thread(target=self._playback_loop, name="jaeger-duplex-play", daemon=True)
                    self._play_worker.start()
                self._start_watchdog_locked()
                return {"ok": True, **self.status()}
            except Exception as split_exc:  # noqa: BLE001
                self._aec_error = f"split routing fallback: {split_exc}"
                if eng_in is not None:
                    try:
                        eng_in.inputNode().removeTapOnBus_(0)
                        eng_in.stop()
                    except Exception:  # noqa: BLE001
                        logger.debug("Suppressed exception", exc_info=True)
                if eng_out is not None:
                    try:
                        eng_out.stop()
                    except Exception:  # noqa: BLE001
                        logger.debug("Suppressed exception", exc_info=True)

        def _build_engine(*, enable_vp: bool) -> tuple[Any, Any, Any, Any, Any, bool]:
            eng = av.AVAudioEngine.alloc().init()
            in_node = eng.inputNode()
            out_node = eng.outputNode()
            selected = {}
            route_modes = {}
            for label, node, device in (("input", in_node, self.input_device_id),
                                        ("output", out_node, target_out_id)):
                if device is not None:
                    # With separate physical defaults AVAudioEngine may expose a
                    # private aggregate ID, not either underlying physical ID.
                    if _default_coreaudio_device(label) == device:
                        selected[label] = device
                        route_modes[label] = "verified_system_default"
                        continue
                    unit = node.AUAudioUnit()
                    res = unit.setDeviceID_error_(device, None)
                    ok = res[0] if isinstance(res, tuple) else res
                    if not ok or int(unit.deviceID()) != device:
                        raise RuntimeError(f"Could not select physical Core Audio {label} device {device}")
                    selected[label] = device
                    route_modes[label] = "explicit_audio_unit"
            pl = av.AVAudioPlayerNode.alloc().init()
            p_fmt = av.AVAudioFormat.alloc().initWithCommonFormat_sampleRate_channels_interleaved_(
                av.AVAudioPCMFormatFloat32,
                float(self.playback_rate),
                1,
                False,
            )
            eng.attachNode_(pl)
            eng.connect_to_format_(pl, eng.mainMixerNode(), p_fmt)

            # Attach player BEFORE enabling VoiceProcessingIO on both inputNode and outputNode
            # so macOS VoiceProcessingIO initializes cleanly without CoreAudio -10875.
            vp_ok_local = False
            if enable_vp:
                try:
                    res_in = in_node.setVoiceProcessingEnabled_error_(True, None)
                    ok_in = bool(res_in[0]) if isinstance(res_in, tuple) else bool(res_in)
                    res_out = out_node.setVoiceProcessingEnabled_error_(True, None)
                    ok_out = bool(res_out[0]) if isinstance(res_out, tuple) else bool(res_out)
                    vp_ok_local = bool(ok_in and ok_out)
                    if not vp_ok_local:
                        self._aec_error = str(res_in[1] if isinstance(res_in, tuple) and len(res_in) > 1 else "Voice Processing unavailable")
                    else:
                        self._aec_error = ""
                        # Prevent macOS VoiceProcessingIO from aggressively ducking Safari/media volume
                        try:
                            if hasattr(in_node, "setVoiceProcessingOtherAudioDuckingConfiguration_") and hasattr(av, "AVAudioVoiceProcessingOtherAudioDuckingConfiguration"):
                                min_lvl = getattr(av, "AVAudioVoiceProcessingOtherAudioDuckingLevelMin", 10)
                                cfg = av.AVAudioVoiceProcessingOtherAudioDuckingConfiguration(False, min_lvl)
                                in_node.setVoiceProcessingOtherAudioDuckingConfiguration_(cfg)
                                self._other_audio_ducking = "min"
                        except Exception:  # noqa: BLE001
                            logger.debug("Suppressed exception", exc_info=True)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("_build_engine: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                    self._aec_error = str(exc)
                    print(f"[avaudio-duplex] voice processing unavailable: {exc}", file=sys.stderr)
            # Verify the requested route again before installing a microphone tap.
            for label, node in (("input", in_node), ("output", out_node)):
                if label not in selected:
                    continue
                actual = (_default_coreaudio_device(label) if route_modes[label] == "verified_system_default"
                          else int(node.AUAudioUnit().deviceID()))
                if actual != selected[label]:
                    raise RuntimeError(f"Voice Processing changed the selected Core Audio {label} route")
            self._selected_device_ids = selected
            self._device_route_modes = route_modes
            # Use outputFormatForBus_(0) (the Voice-Processed AEC bus format), never raw multi-channel inputFormatForBus_(0)
            tap_fmt = in_node.outputFormatForBus_(0)
            if tap_fmt is None or float(tap_fmt.sampleRate()) <= 0.0:
                tap_fmt = in_node.inputFormatForBus_(0)
            if tap_fmt is None or float(tap_fmt.sampleRate()) <= 0.0:
                raise RuntimeError("AVAudioEngine reports no active input device")
            return eng, in_node, pl, p_fmt, tap_fmt, vp_ok_local

        engine = input_node = player = play_fmt = hw_fmt = None
        vp_ok = False
        started = False
        last_err = None
        # Try Apple hardware Voice Processing AEC first; if the active default device is a virtual
        # driver (e.g. Jump Desktop Audio) that rejects VoiceProcessingIO (-10875), fall back cleanly.
        modes = [True, False] if self.voice_processing else [False]
        for try_vp in modes:
            for _ in range(2):
                engine = input_node = player = play_fmt = hw_fmt = None
                try:
                    engine, input_node, player, play_fmt, hw_fmt, vp_ok = _build_engine(enable_vp=try_vp)
                    self._hw_rate = float(hw_fmt.sampleRate())
                    self._hw_channels = max(1, int(hw_fmt.channelCount()))
                    input_node.installTapOnBus_bufferSize_format_block_(0, self.block_samples, hw_fmt, _tap_block)
                    engine.prepare()
                    ok, err = engine.startAndReturnError_(None)
                    if ok:
                        started = True
                        break
                    last_err = err
                except Exception as exc:  # noqa: BLE001
                    logger.debug("start: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                    last_err = exc
                if try_vp:
                    self._aec_error = str(last_err or "Voice Processing engine failed to start")
                _teardown_failed_engine(input_node, engine)
                time.sleep(0.25)
            if started: break

        if not started or engine is None or player is None:
            desc = last_err.localizedDescription() if hasattr(last_err, "localizedDescription") else str(last_err or "unknown")
            self.last_error = f"AVAudioEngine start failed: {desc}"
            raise RuntimeError(self.last_error)

        player.play()
        self._engine = engine
        self._player = player
        self._play_fmt = play_fmt
        self._vp_active = vp_ok
        self._stop_ev.clear()
        self._running = True
        self._vad_state = "listening"
        self.last_error = ""
        if self._play_worker is None or not self._play_worker.is_alive():
            self._play_worker = threading.Thread(target=self._playback_loop, name="jaeger-duplex-play", daemon=True)
            self._play_worker.start()
        self._start_watchdog_locked()
        return {"ok": True, **self.status()}

    def stop(self) -> None:
        watchdog_alive = self._watchdog_thread is not None and self._watchdog_thread.is_alive()
        play_alive = self._play_worker is not None and self._play_worker.is_alive()
        if not self._running and not watchdog_alive and not play_alive:
            return
        self._stop_ev.set()
        self._running = False
        self._vad_state = "off"
        try:
            self.interrupt_playback()
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)
        if self._play_worker is not None and self._play_worker.is_alive():
            self._play_worker.join(timeout=1.5)
        if self._watchdog_thread is not None and self._watchdog_thread.is_alive() and self._watchdog_thread is not threading.current_thread():
            self._watchdog_thread.join(timeout=1.5)
        try:
            if self._player is not None:
                self._player.stop()
            if self._play_engine is not None:
                self._play_engine.stop()
            if self._engine is not None:
                self._engine.inputNode().removeTapOnBus_(0)
                self._engine.stop()
        except Exception as exc:  # noqa: BLE001
            logger.debug("stop: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
            print(f"[avaudio-duplex] stop warning: {exc}", file=sys.stderr)
        finally:
            self._engine = None
            self._play_engine = None
            self._player = None
            self._play_fmt = None
            self._vp_active = False
            self._split_audio_routing = False

    def status(self) -> dict[str, Any]:
        return {
            "available": avaudio_available(),
            "running": self._running,
            "voice_processing_aec": self._vp_active,
            "split_audio_routing": self._split_audio_routing,
            "output_device_name": self._output_device_name,
            "other_audio_ducking": self._other_audio_ducking,
            "selected_device_ids": dict(self._selected_device_ids),
            "device_route_modes": dict(self._device_route_modes),
            "aec_error": self._aec_error,
            "duplex_mode": self.mode_gate.mode,
            "vad_state": self._vad_state,
            "playing": self.is_playing,
            "hw_sample_rate": self._hw_rate,
            "hw_channels": self._hw_channels,
            "barge_in_count": self.barge_in_count,
            "utterances_emitted": self.utterances_emitted,
            "mic_vetoes": self.mic_vetoes,
            "vad_backend": self._speech_vad.backend,
            "vad_non_speech_drops": self.vad_non_speech_drops,
            "last_rms": self.last_rms,
            "noise_floor": round(self._noise_floor, 5),
            "vad_threshold": round(max(self.vad_threshold, self._noise_floor * 3.0), 5),
            "last_interrupt_ms": self.last_interrupt_ms,
            "mic_health": self.surprise_gate.last_mic.reason,
            "last_error": self.last_error,
            "watchdog_restarts": self.watchdog_restarts,
            "stuck_playback_recoveries": self.stuck_playback_recoveries,
            "input_callbacks": self._input_callbacks,
            "last_input_age_s": round(max(0.0, time.monotonic() - self._last_input_cb_at), 2) if self._last_input_cb_at > 0 else None,
        }


__all__ = [
    "DuplexModeGate",
    "EchoCheckResult",
    "NativeFullDuplexAudio",
    "OwnVoiceGuard",
    "SpeechActivityClassifier",
    "avaudio_available",
    "find_internal_speaker_device",
    "list_coreaudio_devices",
    "set_default_coreaudio_output",
]
