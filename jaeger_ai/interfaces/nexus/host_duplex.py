"""Native macOS Apple-AEC Full-Duplex Voice Controller wired directly into Nexus Screen.

Bridges ``jaeger_droid.NativeFullDuplexAudio`` (single AVAudioEngine with FaceTime-grade
hardware Voice Processing AEC + AVAudioPlayerNode) to Nexus's active Gateway session:
  - Streams AEC-cleaned user utterances -> warm Whisper STT (81 ms) -> 3-way echo & media-bleed
    guard -> active Gateway session (`sess_jaeger_chat`).
  - Subscribes to Gateway SSE ``text.delta`` / ``done`` events -> clause-level Kokoro 24 kHz TTS
    -> ``AVAudioPlayerNode`` (sharing the same AVAudioEngine for sample-accurate AEC reference!).
  - Sustained voice over active playback triggers instant hardware stop (< 5 ms) + ``CancelScope``
    generation bump + Gateway stream abort so canceled speech never resumes.
"""

from __future__ import annotations

import base64
import os
import queue
import re
import subprocess
import sys
import threading
import time
from typing import Any, Callable

from jaeger_droid import CrossSensorSurpriseGate, NativeFullDuplexAudio, OwnVoiceGuard, avaudio_available

try:
    from jaeger_wake import WakeWordGate as _WakeWordGate, build_default_backend as _build_wake_backend
except Exception:  # noqa: BLE001
    _WakeWordGate = None
    _build_wake_backend = None

_CLAUSE_SPLIT_RE = re.compile(r'([\s\S]*?(?:[.!?](?=\s|$)|\n\n))([\s\S]*)')
_FIRST_CLAUSE_RE = re.compile(r'([\s\S]*?(?:[.!?;:](?=\s|$)|\s—\s|\n))([\s\S]*)')
_FIRST_COMMA_RE = re.compile(r'([\s\S]{14,}?,(?=\s))([\s\S]*)')
_WHISPER_NOISE_RE = re.compile(r'\[[^\]]*\]|\([^)]*\)')
_FILLER_ONLY_RE = re.compile(r'^(?:um+|uh+|er+|ah+|hmm+|mm+|oh+)[.!?,…\s]*$', re.IGNORECASE)
_DANGLING_TAIL_WORDS = frozenset({
    'um', 'uh', 'er', 'hmm', 'well',
    'your', 'my', 'our', 'their', 'his', 'her', 'its',
    'the', 'a', 'an', 'this', 'that', 'these', 'those',
    'to', 'for', 'with', 'from', 'into', 'onto', 'about', 'of',
    'and', 'or', 'but', 'if', 'because', 'when', 'while', 'can', 'could', 'would', 'should', 'will',
})


def _is_incomplete_trailing_clause(text: str) -> bool:
    """Return True when a partial voice transcript ends mid-thought (semantic_vad pause grace)."""
    cleaned = _WHISPER_NOISE_RE.sub(' ', text or '').strip()
    if not cleaned:
        return False
    if cleaned.endswith(('...', '…', ',', '-', '—')):
        return True
    words = re.findall(r"[a-zA-Z']+", cleaned.lower())
    if not words:
        return False
    if words[-1] in ('um', 'uh', 'er', 'hmm'):
        return True
    if cleaned.endswith(('.', '!', '?')):
        return False
    return words[-1] in _DANGLING_TAIL_WORDS


def _clean_transcript_for_chat(text: str) -> str:
    """Drop Whisper non-speech tags ([BLANK_AUDIO], [INAUDIBLE], [chuckles], (music)), tiny noise, and lone fillers."""
    cleaned = _WHISPER_NOISE_RE.sub(' ', text or '')
    cleaned = re.sub(r'\s+', ' ', cleaned).strip()
    if _FILLER_ONLY_RE.match(cleaned):
        return ''
    # Require at least 2 alphanumeric chars so coughs/clicks/punctuation never trigger a LLM turn
    alnum = [ch for ch in cleaned if ch.isalnum()]
    if len(alnum) < 2:
        return ''
    return cleaned


def _extract_clauses(buf: str, *, min_chars: int = 20, first_clause: bool = False) -> tuple[list[str], str]:
    ready: list[str] = []
    rest = buf
    is_first = bool(first_clause)
    while rest:
        thresh = 10 if is_first else min_chars
        if len(rest) < thresh:
            break
        m = _FIRST_CLAUSE_RE.match(rest) if is_first else _CLAUSE_SPLIT_RE.match(rest)
        if not m and is_first and len(rest) >= 16:
            m = _FIRST_COMMA_RE.match(rest)
        if not m:
            break
        cand = m.group(1).strip()
        tail = m.group(2)
        if cand:
            ready.append(cand)
            is_first = False
        rest = tail
    return ready, rest


class InterferenceDuckingGuard:
    """Never lowers external/Safari output volume unless repeated mic interference is detected.

    When >= 2 room-bleed/interference hits occur inside ``window_s``, trims macOS system output
    volume moderately (preserving the exact prior level) and automatically restores it after
    ``restore_after_s`` of clean audio or immediately on ``restore()`` (sleep/stop/E-Stop).
    """

    def __init__(
        self,
        *,
        trigger_hits: int = 2,
        window_s: float = 15.0,
        duck_factor: float = 0.72,
        restore_after_s: float = 10.0,
        get_volume: Callable[[], int | None] | None = None,
        set_volume: Callable[[int], None] | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._trigger_hits = max(1, int(trigger_hits))
        self._window_s = float(window_s)
        self._duck_factor = min(0.95, max(0.35, float(duck_factor)))
        self._restore_after_s = float(restore_after_s)
        self._get_volume = get_volume or self._macos_get_volume
        self._set_volume = set_volume or self._macos_set_volume
        self._hits: list[float] = []
        self._saved_volume: int | None = None
        self._ducked = False
        self._ducked_until = 0.0
        self.duck_events = 0

    @staticmethod
    def _macos_get_volume() -> int | None:
        if sys.platform != "darwin":
            return None
        try:
            r = subprocess.run(
                ["/usr/bin/osascript", "-e", "output volume of (get volume settings)"],
                capture_output=True, text=True, timeout=1.5,
            )
            if r.returncode == 0 and r.stdout.strip().isdigit():
                return int(r.stdout.strip())
        except Exception:  # noqa: BLE001
            pass
        return None

    @staticmethod
    def _macos_set_volume(vol: int) -> None:
        if sys.platform != "darwin":
            return
        clamped = max(0, min(100, int(vol)))
        try:
            subprocess.run(
                ["/usr/bin/osascript", "-e", f"set volume output volume {clamped}"],
                capture_output=True, text=True, timeout=1.5,
            )
        except Exception:  # noqa: BLE001
            pass

    def record_interference(self, *, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            self._hits = [t for t in self._hits if (ts - t) <= self._window_s]
            self._hits.append(ts)
            if len(self._hits) < self._trigger_hits:
                return False
            self._ducked_until = ts + self._restore_after_s
            if self._ducked:
                return True
            cur = self._get_volume()
            if cur is None or cur <= 15:
                return False
            self._saved_volume = cur
            target = max(12, int(round(cur * self._duck_factor)))
            self._set_volume(target)
            self._ducked = True
            self.duck_events += 1
            return True

    def maybe_restore(self, *, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else float(now)
        with self._lock:
            if not self._ducked or ts < self._ducked_until:
                return False
            saved = self._saved_volume
            self._ducked = False
            self._saved_volume = None
            self._hits.clear()
        if saved is not None:
            self._set_volume(saved)
        return True

    def restore(self) -> bool:
        with self._lock:
            if not self._ducked:
                self._hits.clear()
                return False
            saved = self._saved_volume
            self._ducked = False
            self._saved_volume = None
            self._hits.clear()
        if saved is not None:
            self._set_volume(saved)
        return True

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "ducked": self._ducked,
                "saved_volume": self._saved_volume,
                "duck_events": self.duck_events,
                "recent_hits": len(self._hits),
            }


class HostFullDuplexController:
    """Runs native Apple AVAudioEngine full-duplex voice in the same Nexus conversation."""

    def __init__(self, screen: Any) -> None:
        self._screen = screen
        self._lock = threading.Lock()
        self.surprise_gate = CrossSensorSurpriseGate()
        self.own_voice_guard = OwnVoiceGuard()
        self.interference_ducking = InterferenceDuckingGuard()
        wake_mode = (os.environ.get("JAEGER_DUPLEX_WAKE_MODE") or "always_on").strip().lower()
        if wake_mode not in ("always_on", "wake_word"):
            wake_mode = "always_on"
        self.wake_gate: Any = (
            _WakeWordGate(
                mode=wake_mode,
                backend=_build_wake_backend() if _build_wake_backend is not None else None,
            )
            if _WakeWordGate is not None
            else None
        )
        self._partial_stt_enabled = (os.environ.get("JAEGER_DUPLEX_PARTIAL_STT") or "").strip().lower() in ("1", "true", "yes", "on")
        self._gimbal_cues_enabled = (os.environ.get("JAEGER_DUPLEX_GIMBAL_CUES") or "1").strip().lower() not in ("0", "false", "no", "off")
        self._audio: NativeFullDuplexAudio | None = None
        self._sub_queue: queue.Queue | None = None
        self._event_thread: threading.Thread | None = None
        self._tts_queue: queue.Queue[tuple[int, str]] = queue.Queue()
        self._tts_thread: threading.Thread | None = None
        self._stt_thread: threading.Thread | None = None
        self._keepalive_thread: threading.Thread | None = None
        self._stt_ready = threading.Condition()
        self._partial_pcm: bytes | None = None
        self._endpoint_probe: tuple[bytes, int, float] | None = None
        self._final_pcm: bytes | None = None
        self._stt_revision = 0
        self._cancel_gateway = False
        self._stop_ev = threading.Event()
        self._delta_buf = ""
        self._active_gen = 0
        self._accept_reply = False
        self._turn_clauses = 0
        self._tool_earcon_played = False
        self._last_gimbal_cue_at = 0.0
        self.last_partial = ""
        self.last_heard = ""
        self.own_voice_drops = 0
        self.media_bleed_drops = 0
        self.clauses_spoken = 0
        self.tool_earcons_played = 0
        self.partial_replaced = 0
        self.utterances_dropped = 0
        self.utterance_errors = 0
        self.tts_errors = 0
        self.keepalive_pings = 0

    def _create_audio(self) -> NativeFullDuplexAudio:
        return NativeFullDuplexAudio(
            voice_processing=True,
            prefer_internal_speakers=True,
            input_device_id=int(os.environ["JAEGER_DUPLEX_INPUT_DEVICE_ID"]) if os.environ.get("JAEGER_DUPLEX_INPUT_DEVICE_ID") else None,
            output_device_id=int(os.environ["JAEGER_DUPLEX_OUTPUT_DEVICE_ID"]) if os.environ.get("JAEGER_DUPLEX_OUTPUT_DEVICE_ID") else None,
            barge_in_ms=150,
            tts_start_grace_ms=180,
            silence_hangover_ms=460,
            on_utterance=self._on_utterance_pcm,
            on_partial=self._on_partial_pcm if self._partial_stt_enabled else None,
            on_endpoint_probe=self._on_endpoint_probe,
            on_barge_in=self._on_barge_in,
            on_vad_state=self._on_vad_state,
            surprise_gate=self.surprise_gate,
        )

    @property
    def running(self) -> bool:
        return bool(self._audio and self._audio.running)

    @property
    def is_speaking(self) -> bool:
        return bool((self._audio and self._audio.is_playing) or not self._tts_queue.empty())

    def start(self) -> dict[str, Any]:
        if self.running:
            return {"ok": True, "already_running": True, **self.status()}
        if self._stt_thread is not None and self._stt_thread.is_alive():
            raise RuntimeError("Previous native voice transcription is still stopping")
        # Opening Studio work and log views does not require the native audio stack.
        with self._lock:
            if self._audio is None:
                try:
                    self._audio = self._create_audio()
                except TypeError as exc:
                    raise RuntimeError(f"Native voice initialization failed: {exc}") from exc
        self._stop_ev.clear()
        self._accept_reply = False
        res = self._audio.start()
        self._sub_queue = self._screen.bridge.listen()
        self._event_thread = threading.Thread(target=self._event_loop, name="jaeger-host-duplex-ev", daemon=True)
        self._tts_thread = threading.Thread(target=self._tts_loop, name="jaeger-host-duplex-tts", daemon=True)
        self._stt_thread = threading.Thread(target=self._stt_loop, name="jaeger-host-duplex-stt", daemon=True)
        self._keepalive_thread = threading.Thread(target=self._keepalive_loop, name="jaeger-host-duplex-keepalive", daemon=True)
        self._event_thread.start()
        self._tts_thread.start()
        self._stt_thread.start()
        self._keepalive_thread.start()
        # Non-blocking primary model warm-up so turn 1 in live voice mode avoids cold-start lag
        threading.Thread(target=self._warm_gateway_model, name="jaeger-host-duplex-warm", daemon=True).start()
        return {"ok": True, **res, **self.status()}

    def _keepalive_loop(self) -> None:
        """Keep the primary conversational model hot during long multi-hour Droid sessions."""
        interval_s = max(60.0, float(os.environ.get("JAEGER_DUPLEX_WARM_INTERVAL_S") or "240"))
        while not self._stop_ev.wait(interval_s):
            if not self._audio.running:
                return
            self._warm_gateway_model()
            self.keepalive_pings += 1

    def _warm_gateway_model(self) -> None:
        try:
            self._screen.bridge.gw.call("POST", "/v1/system/warm", {"keep_alive": "15m"}, timeout=3.0)
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _duplex_tts_engine() -> str | None:
        eng = (os.environ.get("JAEGER_DUPLEX_TTS_ENGINE") or "").strip().lower()
        if eng in ("auto", "default"):
            return None
        # Default to warm Kokoro 82M for lowest full-duplex latency & minimal GPU contention
        return eng or "kokoro"

    def _trigger_gimbal_cue(self, name: str) -> None:
        """Send a non-blocking, rate-limited gimbal-only gesture cue without delaying speech."""
        if not self._gimbal_cues_enabled or self._stop_ev.is_set():
            return
        now = time.monotonic()
        if (now - self._last_gimbal_cue_at) < 1.2:
            return
        self._last_gimbal_cue_at = now

        def _send() -> None:
            try:
                self._screen.bridge.gw.call(
                    "POST",
                    "/v1/droid/act",
                    {"action": "gesture", "name": name, "reason": "host_duplex"},
                    timeout=0.5,
                )
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=_send, name=f"jaeger-gimbal-cue-{name}", daemon=True).start()

    def _cancel_gimbal_gesture_async(self) -> None:
        """Atomically cancel any active multi-step gimbal gesture on barge-in (non-blocking)."""
        if not self._gimbal_cues_enabled:
            return

        def _send() -> None:
            try:
                self._screen.bridge.gw.call(
                    "POST",
                    "/v1/droid/act",
                    {"action": "cancel_gesture", "reason": "barge_in"},
                    timeout=0.4,
                )
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=_send, name="jaeger-gimbal-cancel", daemon=True).start()

    def stop(self) -> dict[str, Any]:
        self._stop_ev.set()
        with self._stt_ready:
            self._partial_pcm = self._final_pcm = None
            self._endpoint_probe = None
            self._cancel_gateway = False
            self._stt_revision += 1
            self._stt_ready.notify()
        if self._audio is not None:
            self._audio.stop()
        self.interference_ducking.restore()
        if self._sub_queue is not None:
            try:
                self._screen.bridge.unlisten(self._sub_queue)
            except Exception:  # noqa: BLE001
                pass
            self._sub_queue = None
        while not self._tts_queue.empty():
            try:
                self._tts_queue.get_nowait()
            except queue.Empty:
                break
        if self._event_thread is not None and self._event_thread.is_alive():
            self._event_thread.join(timeout=1.5)
        if self._tts_thread is not None and self._tts_thread.is_alive():
            self._tts_thread.join(timeout=1.5)
        return {"ok": True, **self.status()}

    def toggle(self) -> dict[str, Any]:
        return self.stop() if self.running else self.start()

    def play_wake_chime(self) -> None:
        if self.running:
            self._audio.play_wake_chime()

    def speak_direct(self, text: str) -> dict[str, Any]:
        """Speak a direct host-duplex line via warm Kokoro without injecting a fake user bubble."""
        cleaned = (text or "").strip()
        if not cleaned or not self.running:
            return {"ok": False, "spoken": False}
        gen = self._screen.cancel_scope.new_response()
        sp = self._screen.speak(cleaned, generation=gen, engine=self._duplex_tts_engine())
        pcm_b64 = str(sp.get("pcm") or "")
        if not pcm_b64 or sp.get("cancelled"):
            return {"ok": False, "spoken": False, "cancelled": bool(sp.get("cancelled"))}
        self.own_voice_guard.record_assistant_speech(cleaned)
        watch_live = getattr(self._screen, "watch_live", None)
        if watch_live is not None and getattr(watch_live, "running", False):
            try:
                self._screen.bridge.gw.call("POST", "/v1/watch/room-check", {"assistant_playback": cleaned}, timeout=0.35)
            except Exception:  # noqa: BLE001
                pass
        self._audio.play_pcm16(base64.b64decode(pcm_b64), sample_rate=int(sp.get("rate") or 24000))
        self.clauses_spoken += 1
        return {"ok": True, "spoken": True, "text": cleaned, "generation": gen, "tts_ms": sp.get("ms")}

    def interrupt(self, *, defer_gateway: bool = False, playback_stop_requested: bool = False) -> dict[str, Any]:
        ms = None if playback_stop_requested or self._audio is None else self._audio.interrupt_playback()
        new_gen = self._screen.cancel_scope.cancel()
        with self._lock:
            self._delta_buf = ""
            self._active_gen = new_gen
            self._accept_reply = False
        while not self._tts_queue.empty():
            try:
                self._tts_queue.get_nowait()
            except queue.Empty:
                break
        self._screen.live_metrics.record("barge_in", generation=new_gen, stop_enqueued_ms=ms, trigger="host_duplex")
        voice = getattr(getattr(self._screen, "bridge", None), "voice", None)
        if voice is not None and hasattr(voice, "cancel_tts"):
            threading.Thread(target=voice.cancel_tts, name="jaeger-duplex-cancel-tts", daemon=True).start()
        self._cancel_gimbal_gesture_async()
        gw_res: dict[str, Any] = {}
        if defer_gateway:
            with self._stt_ready:
                self._cancel_gateway = True
                self._stt_ready.notify()
        else:
            raw = self._screen.bridge.send({"op": "interrupt", "reason": "Voice barge-in"})
            if isinstance(raw, dict):
                gw_res = raw
        return {**gw_res, "ok": True, "generation": new_gen, "stop_enqueued_ms": ms}

    def _on_barge_in(self) -> None:
        self.interrupt(defer_gateway=True, playback_stop_requested=True)

    def _on_vad_state(self, state: str) -> None:
        self._screen.live_metrics.record("host_vad", state=state)
        if state == "hearing":
            self._trigger_gimbal_cue("listen")

    def _on_partial_pcm(self, pcm16: bytes) -> None:
        with self._stt_ready:
            if self._stop_ev.is_set():
                return
            if self._partial_pcm is not None:
                self.partial_replaced += 1
            self._partial_pcm = pcm16
            self._stt_ready.notify()

    def _on_utterance_pcm(self, pcm16: bytes) -> None:
        with self._stt_ready:
            if self._stop_ev.is_set():
                return
            self._stt_revision += 1
            self._partial_pcm = None
            self._endpoint_probe = None
            # Keep newest utterance instead of discarding fresh user speech behind stale audio
            if self._final_pcm is not None:
                self.utterances_dropped += 1
            self._final_pcm = pcm16
            self._stt_ready.notify()

    def _on_endpoint_probe(self, pcm: bytes, revision: int, silence: float) -> None:
        with self._stt_ready:
            if not self._stop_ev.is_set():
                self._endpoint_probe = (pcm, revision, silence)
                self._stt_ready.notify()

    def _stt_loop(self) -> None:
        while True:
            with self._stt_ready:
                self._stt_ready.wait_for(lambda: self._stop_ev.is_set() or self._cancel_gateway
                                         or self._final_pcm is not None or self._partial_pcm is not None
                                         or self._endpoint_probe is not None)
                if self._stop_ev.is_set():
                    return
                cancel = self._cancel_gateway
                final = partial = probe = None
                if cancel:
                    self._cancel_gateway = False
                elif self._final_pcm is not None:
                    final, self._final_pcm = self._final_pcm, None
                elif self._endpoint_probe is not None:
                    probe, self._endpoint_probe = self._endpoint_probe, None
                else:
                    partial, self._partial_pcm = self._partial_pcm, None
                revision = self._stt_revision
            try:
                if cancel:
                    self._screen.bridge.send({"op": "interrupt", "reason": "Voice barge-in"})
                elif final is not None:
                    self._handle_utterance(final)
                elif probe is not None:
                    pcm, probe_revision, silence = probe
                    if self._partial_stt_enabled and _is_incomplete_trailing_clause(self.last_partial):
                        self._audio.extend_silence_hangover(850)
                        self._audio.report_endpoint(probe_revision, False)
                        self._screen.live_metrics.record(
                            "host_endpoint",
                            complete=False,
                            reason="semantic_dangling_tail",
                            partial=self.last_partial[-60:],
                        )
                    else:
                        decision = self._screen.smart_turn.evaluate_pcm16(base64.b64encode(pcm).decode("ascii"),
                                                                         trailing_silence_ms=silence)
                        self._audio.report_endpoint(probe_revision, bool(decision["complete"]))
                        self._screen.live_metrics.record("host_endpoint", **decision)
                elif partial is not None:
                    text = self._screen.transcribe(base64.b64encode(partial).decode("ascii")).strip()
                    with self._stt_ready:
                        if text and revision == self._stt_revision and not self._stop_ev.is_set():
                            self.last_partial = text
            except Exception as exc:  # noqa: BLE001
                self._screen.live_metrics.record("host_stt_worker_error", error=type(exc).__name__)

    def _handle_utterance(self, pcm16: bytes) -> None:
        try:
            # Optional pre-STT wake-word room standby gate (skips Whisper completely in noisy rooms!)
            if self.wake_gate is not None and self.wake_gate.mode == "wake_word":
                if not self.wake_gate.is_awake_for_speech():
                    pre_hit = self.wake_gate.process_audio_chunk(pcm16, sample_rate=16000)
                    if pre_hit is None and self.wake_gate.status().get("pre_stt_ready"):
                        return
            b64 = base64.b64encode(pcm16).decode("ascii")
            heard = _clean_transcript_for_chat(self._screen.transcribe(b64))
            if not heard or self._stop_ev.is_set():
                return
            if self.wake_gate is not None and self.wake_gate.mode == "wake_word":
                ok_wake, heard = self.wake_gate.check_transcript_alias(heard)
                if not ok_wake or not heard:
                    return
            # Layer C: 3-way own-voice echo rejection
            own = self.own_voice_guard.check_candidate(heard)
            if own.is_own_voice:
                self.own_voice_drops += 1
                self._screen.live_metrics.record("own_voice_rejected", text=heard[:120], similarity=own.similarity)
                return
            # Extra acoustic-tail guard when hardware AEC is unavailable (e.g. split Mac Studio Speakers):
            # drop short <= 3-word speaker-bleed fragments heard while speaking or within 1.8 s of TTS.
            audio_aec = bool(self._audio and getattr(self._audio, "_vp_active", False))
            since_tts = self.own_voice_guard.seconds_since_last_speech()
            heard_words = heard.split()
            if (
                not audio_aec
                and len(heard_words) <= 3
                and (self.is_speaking or (since_tts is not None and since_tts < 1.8))
            ):
                self.own_voice_drops += 1
                self._screen.live_metrics.record("own_voice_rejected", text=heard[:120], reason="no_aec_short_echo_tail")
                return
            # Media playback bleed suppression via Gateway DualStreamAudioHub — skip HTTP when Watch-Along is OFF!
            watch_live = getattr(self._screen, "watch_live", None)
            watch_running = bool(watch_live is not None and getattr(watch_live, "running", False))
            if watch_running:
                st, chk = self._screen.bridge.gw.call("POST", "/v1/watch/room-check", {"text": heard}, timeout=0.35)
                if st == 200 and isinstance(chk, dict) and chk.get("accepted") is False:
                    self.media_bleed_drops += 1
                    self.interference_ducking.record_interference()
                    self._screen.live_metrics.record("room_bleed_filtered", text=heard[:120], overlap=chk.get("overlap_ratio"))
                    return
            self.interference_ducking.maybe_restore()
            if self._stop_ev.is_set():
                return
            gen = self._screen.cancel_scope.new_response()
            with self._lock:
                self._active_gen = gen
                self._delta_buf = ""
                self._tool_earcon_played = False
            self.last_heard = heard
            # Realtime API single-turn semantics: voice turns format for speech and interrupt stale queued/active runs
            self._screen.bridge.send({
                "op": "text",
                "text": heard,
                "voice_mode": True,
                "multitask_strategy": "interrupt",
            })
        except Exception as exc:  # noqa: BLE001
            self.utterance_errors += 1
            self._screen.live_metrics.record("host_utterance_error", error=f"{type(exc).__name__}: {exc}")

    def _event_loop(self) -> None:
        q = self._sub_queue
        if q is None:
            return
        while not self._stop_ev.is_set():
            try:
                ev = q.get(timeout=0.15)
            except queue.Empty:
                self.interference_ducking.maybe_restore()
                continue
            if not isinstance(ev, dict):
                continue
            kind = str(ev.get("event") or "")
            if kind == "user":
                with self._lock:
                    self._active_gen = self._screen.cancel_scope.new_response()
                    self._accept_reply = True
                    self._delta_buf = ""
                    self._turn_clauses = 0
                    self._tool_earcon_played = False
            elif kind == "tool" and str(ev.get("phase") or "") == "running":
                play_cue = False
                with self._lock:
                    if self._accept_reply and self._turn_clauses == 0 and not self._tool_earcon_played:
                        self._tool_earcon_played = True
                        play_cue = True
                if play_cue:
                    self._audio.play_thinking_earcon()
                    self.tool_earcons_played += 1
            elif kind in ("delta", "text.delta"):
                delta = str(ev.get("text") or ev.get("delta") or "")
                if not delta:
                    continue
                with self._lock:
                    if not self._accept_reply:
                        continue
                    gen = self._active_gen
                    self._delta_buf += delta
                    ready, self._delta_buf = _extract_clauses(
                        self._delta_buf,
                        first_clause=(self._turn_clauses == 0),
                    )
                    self._turn_clauses += len(ready)
                for clause in ready:
                    self._tts_queue.put((gen, clause))
            elif kind in ("assistant", "reply", "assistant_reply"):
                full_txt = str(ev.get("text") or "").strip()
                with self._lock:
                    if self._accept_reply and not self._delta_buf and not self._turn_clauses and full_txt:
                        self._delta_buf = full_txt
            elif kind == "done":
                with self._lock:
                    gen = self._active_gen
                    tail = self._delta_buf.strip() if self._accept_reply else ""
                    self._accept_reply = False
                    self._delta_buf = ""
                if tail:
                    self._tts_queue.put((gen, tail))
            elif kind == "history":
                # Bridge reconnect snapshot: reset any stranded streaming turn state cleanly
                with self._lock:
                    self._accept_reply = False
                    self._delta_buf = ""

    def _tts_loop(self) -> None:
        while not self._stop_ev.is_set():
            try:
                gen, clause = self._tts_queue.get(timeout=0.15)
            except queue.Empty:
                continue
            if self._screen.cancel_scope.is_stale(gen):
                continue
            try:
                sp = self._screen.speak(clause, generation=gen, engine=self._duplex_tts_engine())
                if sp.get("cancelled") or self._screen.cancel_scope.is_stale(gen):
                    continue
                pcm_b64 = str(sp.get("pcm") or "")
                if not pcm_b64:
                    continue
                self.own_voice_guard.record_assistant_speech(clause)
                pcm_bytes = base64.b64decode(pcm_b64)
                rate = int(sp.get("rate") or 24000)
                self._audio.play_pcm16(pcm_bytes, sample_rate=rate)
                self.clauses_spoken += 1
            except Exception as exc:  # noqa: BLE001
                self.tts_errors += 1
                self._screen.live_metrics.record("host_tts_error", error=f"{type(exc).__name__}: {exc}")

    def status(self) -> dict[str, Any]:
        audio = self._audio
        return {
            "audio": audio.status() if audio else {
                "available": avaudio_available(), "running": False, "playing": False, "voice_processing_aec": False,
            },
            "own_voice_guard": self.own_voice_guard.snapshot(),
            "interference_ducking": self.interference_ducking.snapshot(),
            "own_voice_drops": self.own_voice_drops,
            "media_bleed_drops": self.media_bleed_drops,
            "clauses_spoken": self.clauses_spoken,
            "tool_earcons_played": self.tool_earcons_played,
            "voice_mode_v2": True,
            "wake_gate": self.wake_gate.status() if self.wake_gate is not None else None,
            "partial_stt_enabled": self._partial_stt_enabled,
            "tts_engine_default": self._duplex_tts_engine() or "configured",
            "partial_replaced": self.partial_replaced,
            "utterances_dropped": self.utterances_dropped,
            "utterance_errors": self.utterance_errors,
            "tts_errors": self.tts_errors,
            "keepalive_pings": self.keepalive_pings,
            "last_partial": self.last_partial[:140],
            "last_heard": self.last_heard[:140],
            "cancel_generation": self._screen.cancel_scope.generation,
        }
