"""Adapter wiring NativeFullDuplexAudio into the HeadlessVoiceService duplex contract,
with optional ``jaeger-kokoro-tts`` synthesis and optional ``jaeger-wake`` keyword gating.

Safety & layering invariants:
- Lives cleanly in standalone ``jaeger-droid`` (zero ``jaeger_ai`` / ``jaeger_gateway`` imports).
- Optional ``jaeger-kokoro-tts`` backend is opt-in and falls back gracefully to the existing
  macOS ``say`` path if Kokoro or its weights are unavailable or fail at runtime.
- Optional ``jaeger-wake`` keyword trigger is default OFF and never crashes if ONNX models
  or optional wake packages are absent.
- Never opens physical microphones or speakers during import or constructor when a mock/custom
  ``native`` device is supplied.

Env knobs:
- ``JAEGER_VOICE_REAL_DUPLEX=1``     (bootstrap selects this adapter)
- ``JAEGER_VOICE_TTS_BACKEND=kokoro`` (opt-in Kokoro TTS backend with graceful ``say`` fallback)
- ``JAEGER_VOICE_TTS_VOICE``         (macOS ``say`` voice default ``Tom``; Kokoro voice via ``JAEGER_KOKORO_VOICE``)
- ``JAEGER_VOICE_WAKE_ENABLED=1``    (opt-in ``jaeger-wake`` gate; default OFF)
"""

from __future__ import annotations

import io
import logging
import os
import struct
import subprocess
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

logger = logging.getLogger(__name__)


def _env_truthy(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _tts_say(text: str, *, voice: str, rate: int) -> bytes:
    """macOS ``say`` -> 24k mono raw s16le PCM via ffmpeg (no WAV header)."""
    clean_voice = (voice or "Tom").strip()
    if not clean_voice or clean_voice.startswith("-") or any(c in clean_voice for c in "\r\n\x00"):
        raise ValueError("Invalid speech synthesis voice.")
    with tempfile.TemporaryDirectory(prefix="jaeger-voice-tts-") as folder:
        aiff = Path(folder) / "out.aiff"
        pcm = Path(folder) / "out.pcm"
        subprocess.run(
            ["say", "-v", clean_voice, "-o", str(aiff), "-f", "-"],
            input=str(text or "").encode("utf-8"),
            capture_output=True,
            check=True,
            timeout=60,
        )
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-y",
                "-i",
                str(aiff),
                "-ar",
                str(rate),
                "-ac",
                "1",
                "-f",
                "s16le",
                "-c:a",
                "pcm_s16le",
                str(pcm),
            ],
            capture_output=True,
            check=True,
            timeout=60,
        )
        raw = pcm.read_bytes()
        return raw[: len(raw) - (len(raw) % 2)]


def _pcm_to_wav(pcm: bytes, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def float32_samples_to_pcm16(chunks: Iterable[Any]) -> bytes:
    """Convert iterable of float32 mono chunks (Kokoro SpeechChunk / ndarray / sequence) to s16le bytes."""
    out = bytearray()
    try:
        import numpy as np  # type: ignore[import-not-found]
    except ImportError:
        np = None

    for chunk in chunks:
        if chunk is None:
            continue
        if isinstance(chunk, (bytes, bytearray)):
            out.extend(chunk)
            continue
        if np is not None:
            arr = np.asarray(chunk, dtype=np.float32).reshape(-1)
            if arr.size == 0:
                continue
            clipped = np.clip(arr, -1.0, 1.0)
            pcm = np.round(clipped * 32767.0).astype("<i2").tobytes()
            out.extend(pcm)
        else:
            vals = [max(-1.0, min(1.0, float(x))) for x in chunk]
            if not vals:
                continue
            ints = [int(round(v * 32767.0)) for v in vals]
            out.extend(struct.pack(f"<{len(ints)}h", *ints))
    return bytes(out)


class KokoroTTSAdapter:
    """Optional ``jaeger-kokoro-tts`` synthesis adapter with automatic fallback to macOS ``say``.

    - Lazy-loads ``jaeger_kokoro_tts.KokoroTTS`` on first synthesis unless an explicit
      ``engine`` or ``engine_factory`` is supplied.
    - Never crashes if ``jaeger-kokoro-tts`` or weights are missing; transparently falls
      back to ``fallback_fn`` and records diagnostic counters.
    """

    def __init__(
        self,
        *,
        enabled: bool = True,
        voice: str | None = None,
        lang: str = "a",
        speed: float = 1.0,
        engine: Any = None,
        engine_factory: Callable[[], Any] | None = None,
        fallback_fn: Callable[..., bytes] = _tts_say,
    ) -> None:
        self._lock = threading.Lock()
        self._enabled = bool(enabled)
        self._voice = (voice or os.environ.get("JAEGER_KOKORO_VOICE") or "af_heart").strip()
        self._lang = str(lang or "a").strip()
        self._speed = max(0.5, min(2.0, float(speed)))
        self._engine = engine
        self._engine_factory = engine_factory
        self._fallback_fn = fallback_fn
        self._available: bool | None = True if engine is not None else None
        self._active_backend = "kokoro" if (self._enabled and engine is not None) else "say_fallback"
        self._kokoro_calls = 0
        self._fallback_calls = 0
        self._last_error = ""

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def active_backend(self) -> str:
        return self._active_backend

    @property
    def last_error(self) -> str:
        return self._last_error

    def _ensure_engine(self) -> Any | None:
        with self._lock:
            if not self._enabled:
                return None
            if self._engine is not None:
                self._available = True
                return self._engine
            try:
                if self._engine_factory is not None:
                    eng = self._engine_factory()
                else:
                    from jaeger_kokoro_tts import KokoroTTS  # type: ignore[import-not-found]

                    eng = KokoroTTS(voice=self._voice, lang=self._lang)
                self._engine = eng
                self._available = eng is not None
                if self._available:
                    self._last_error = ""
                return self._engine
            except Exception as exc:  # noqa: BLE001
                self._available = False
                self._last_error = f"kokoro_unavailable:{exc}"
                logger.warning("[jaeger-voice] Kokoro TTS unavailable, falling back to say: %s", exc, exc_info=True)
                return None

    def synthesize(self, text: str, *, voice: str = "Tom", rate: int = 24000) -> bytes:
        """Synthesize text to 16-bit mono PCM bytes using Kokoro when available, else fallback."""
        cleaned = str(text or "").strip()
        if not cleaned:
            return b""

        if self._enabled:
            eng = self._ensure_engine()
            if eng is not None:
                try:
                    # Prefer Kokoro's streaming .synth(text, voice=..., rate=speed) -> float32 chunks
                    if hasattr(eng, "synth") and callable(eng.synth):
                        chunks = eng.synth(cleaned, voice=self._voice, rate=self._speed)
                        pcm = float32_samples_to_pcm16(chunks)
                    elif hasattr(eng, "render") and callable(eng.render):
                        rendered = eng.render(cleaned)
                        pcm = float32_samples_to_pcm16([rendered]) if rendered is not None else b""
                    else:
                        raise RuntimeError("kokoro_engine_missing_synth_method")
                    if pcm:
                        self._kokoro_calls += 1
                        self._active_backend = "kokoro"
                        self._last_error = ""
                        return pcm
                    self._last_error = "kokoro_empty_audio"
                except Exception as exc:  # noqa: BLE001
                    self._last_error = f"kokoro_synth_failed:{exc}"
                    logger.warning(
                        "[jaeger-voice] Kokoro synthesis failed, falling back to say: %s",
                        exc,
                        exc_info=True,
                    )

        self._fallback_calls += 1
        self._active_backend = "say_fallback"
        return self._fallback_fn(cleaned, voice=voice, rate=rate)

    __call__ = synthesize

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self._enabled,
            "available": bool(self._available) if self._available is not None else False,
            "active_backend": self._active_backend,
            "voice": self._voice,
            "kokoro_calls": self._kokoro_calls,
            "fallback_calls": self._fallback_calls,
            "last_error": self._last_error,
        }


class WakeTriggerAdapter:
    """Optional ``jaeger-wake`` pre-STT keyword trigger bridge (default OFF, zero crash if ONNX absent)."""

    def __init__(
        self,
        *,
        enabled: bool = False,
        gate: Any = None,
        backend: Any = None,
        aliases: Sequence[str] = ("jaeger", "droid"),
        active_window_s: float = 30.0,
        on_wake: Callable[[Any], None] | None = None,
        auto_discover_backend: bool = True,
    ) -> None:
        self._lock = threading.Lock()
        self._enabled = bool(enabled)
        self._on_wake = on_wake
        self._gate: Any = gate
        self._available = False
        self._pre_stt_ready = False
        self._last_error = ""
        self._triggers = 0
        self._suppressed = 0
        self._last_keyword = ""

        if not self._enabled:
            return

        if self._gate is not None:
            self._available = True
            st = self._safe_gate_status()
            self._pre_stt_ready = bool(st.get("pre_stt_ready", backend is not None))
            return

        try:
            from jaeger_wake import WakeWordGate, build_default_backend  # type: ignore[import-not-found]

            resolved_backend = backend
            if resolved_backend is None and auto_discover_backend:
                try:
                    resolved_backend = build_default_backend()
                except Exception as exc:  # noqa: BLE001
                    self._last_error = f"wake_backend_discovery_failed:{exc}"
                    logger.debug("[jaeger-voice] wake backend discovery failed: %s", exc, exc_info=True)
                    resolved_backend = None
            self._gate = WakeWordGate(
                mode="wake_word",
                backend=resolved_backend,
                aliases=aliases,
                active_window_s=active_window_s,
                on_wake=self._handle_wake_detection,
            )
            self._available = True
            self._pre_stt_ready = resolved_backend is not None
        except Exception as exc:  # noqa: BLE001
            self._available = False
            self._pre_stt_ready = False
            self._last_error = f"jaeger_wake_unavailable:{exc}"
            logger.warning("[jaeger-voice] jaeger-wake unavailable, wake gate inactive: %s", exc, exc_info=True)

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def available(self) -> bool:
        return self._available

    @property
    def pre_stt_ready(self) -> bool:
        return self._pre_stt_ready

    @property
    def gate(self) -> Any:
        return self._gate

    def _safe_gate_status(self) -> dict[str, Any]:
        if self._gate is None:
            return {}
        try:
            raw = self._gate.status()
            return dict(raw) if isinstance(raw, Mapping) else {}
        except Exception:  # noqa: BLE001
            logger.debug("[jaeger-voice] wake gate status failed", exc_info=True)
            return {}

    def _handle_wake_detection(self, detection: Any) -> None:
        kw = str(getattr(detection, "keyword", "") or "")
        with self._lock:
            self._triggers += 1
            self._last_keyword = kw
        cb = self._on_wake
        if cb is not None:
            try:
                cb(detection)
            except Exception as exc:  # noqa: BLE001
                self._last_error = f"on_wake_callback_error:{exc}"
                logger.warning("[jaeger-voice] on_wake callback raised: %s", exc, exc_info=True)

    def should_forward_pcm(self, pcm: bytes, *, sample_rate: int = 16000) -> tuple[bool, Any | None]:
        """Evaluate an incoming PCM16 audio chunk before STT dispatch.

        Returns ``(should_forward, detection_or_none)``:
        - Disabled or unavailable -> ``(True, None)`` (never breaks capture).
        - Enabled with a pre-STT backend -> runs ``process_audio_chunk``; forwards if
          keyword fired OR gate is within its active conversation window, else suppresses.
        - Enabled without ONNX/pre-STT backend -> returns ``(True, None)`` so post-STT
          transcript alias gating still works with zero crashes!
        """
        if not self._enabled or not self._available or self._gate is None:
            return True, None

        det = None
        try:
            if hasattr(self._gate, "process_audio_chunk"):
                det = self._gate.process_audio_chunk(pcm, sample_rate=sample_rate)
        except Exception as exc:  # noqa: BLE001
            self._last_error = f"wake_chunk_error:{exc}"
            logger.debug("[jaeger-voice] wake chunk processing failed: %s", exc, exc_info=True)
            return True, None

        if det is not None and bool(getattr(det, "detected", False)):
            # If a custom gate was injected without our internal callback, still notify on_wake!
            if self._triggers == 0 or self._last_keyword != str(getattr(det, "keyword", "")):
                if getattr(self._gate, "_on_wake", None) is not self._handle_wake_detection:
                    self._handle_wake_detection(det)
            return True, det

        if self._pre_stt_ready:
            awake = False
            try:
                awake = bool(self._gate.is_awake_for_speech())
            except Exception:  # noqa: BLE001
                logger.debug("[jaeger-voice] wake gate awake check failed", exc_info=True)
                awake = True
            if not awake:
                with self._lock:
                    self._suppressed += 1
                return False, None
        return True, None

    def check_transcript(self, transcript: str) -> tuple[bool, str]:
        """Optional post-STT alias filter when enabled without a pre-STT ONNX model."""
        if not self._enabled or not self._available or self._gate is None:
            return True, transcript
        if hasattr(self._gate, "check_transcript_alias"):
            accepted, stripped = self._gate.check_transcript_alias(transcript)
            if not accepted:
                with self._lock:
                    self._suppressed += 1
            return bool(accepted), str(stripped)
        return True, transcript

    def status(self) -> dict[str, Any]:
        gate_st = self._safe_gate_status()
        with self._lock:
            return {
                "enabled": self._enabled,
                "available": self._available,
                "pre_stt_ready": self._pre_stt_ready,
                "triggers": self._triggers,
                "suppressed": self._suppressed,
                "last_keyword": self._last_keyword or str(gate_st.get("last_keyword") or ""),
                "last_error": self._last_error,
                "gate": gate_st,
            }


class RealDuplexAdapter:
    """HeadlessVoiceService duplex contract backed by NativeFullDuplexAudio."""

    def __init__(
        self,
        *,
        native: Any = None,
        tts_fn: Callable[..., bytes] | None = None,
        device_id: str = "coreaudio_default",
        enable_kokoro: bool | None = None,
        kokoro_voice: str | None = None,
        kokoro_engine: Any = None,
        kokoro_adapter: KokoroTTSAdapter | None = None,
        enable_wake: bool | None = None,
        wake_gate: Any = None,
        wake_backend: Any = None,
        wake_aliases: Sequence[str] = ("jaeger", "droid"),
        on_wake_trigger: Callable[[Any], None] | None = None,
        wake_adapter: WakeTriggerAdapter | None = None,
    ) -> None:
        self._tts_voice = (os.environ.get("JAEGER_VOICE_TTS_VOICE") or "Tom").strip()
        self._kokoro_adapter: KokoroTTSAdapter | None = None

        if tts_fn is not None:
            self._tts_fn = tts_fn
            self._tts_mode = "custom"
        else:
            env_kokoro = (os.environ.get("JAEGER_VOICE_TTS_BACKEND") or "").strip().lower() == "kokoro"
            use_kokoro = (
                kokoro_adapter is not None
                or kokoro_engine is not None
                or (env_kokoro if enable_kokoro is None else bool(enable_kokoro))
            )
            if use_kokoro:
                self._kokoro_adapter = kokoro_adapter or KokoroTTSAdapter(
                    enabled=True,
                    voice=kokoro_voice,
                    engine=kokoro_engine,
                    fallback_fn=_tts_say,
                )
                self._tts_fn = self._kokoro_adapter.synthesize
                self._tts_mode = "kokoro"
            else:
                self._tts_fn = _tts_say
                self._tts_mode = "say"

        wake_on = (
            wake_adapter.enabled
            if wake_adapter is not None
            else (
                bool(enable_wake)
                if enable_wake is not None
                else (wake_gate is not None or wake_backend is not None or _env_truthy("JAEGER_VOICE_WAKE_ENABLED", False))
            )
        )
        self._wake_adapter = wake_adapter or WakeTriggerAdapter(
            enabled=wake_on,
            gate=wake_gate,
            backend=wake_backend,
            aliases=wake_aliases,
            on_wake=on_wake_trigger,
        )

        self._muted = False
        self._gen = 0
        self._handle_open = False
        self._playing_lock = threading.Lock()
        self._playing = False
        self._played_count = 0
        self._playback_queued = 0
        self._last_error = ""
        self._cancel_ms_history: list[float] = []
        self.device_id_override = device_id
        self.utterance_handler: Callable[[bytes], None] | None = None
        self.barge_in_handler: Callable[[], None] | None = None
        self._busy = threading.Semaphore(1)
        if native is None:
            from .avaudio_duplex import NativeFullDuplexAudio

            native = NativeFullDuplexAudio(
                on_utterance=self._on_utterance,
                on_barge_in=self._on_native_barge_in,
            )
        self.native = native

    @property
    def kokoro_adapter(self) -> KokoroTTSAdapter | None:
        return self._kokoro_adapter

    @property
    def wake_adapter(self) -> WakeTriggerAdapter:
        return self._wake_adapter

    def _on_native_barge_in(self) -> None:
        self.cancel_playback("barge_in")
        cb = self.barge_in_handler
        if cb is not None:
            try:
                cb()
            except Exception:  # noqa: BLE001
                logger.debug("barge_in_handler error", exc_info=True)

    # ── capture side ────────────────────────────────────────────────
    def _on_utterance(self, pcm: bytes) -> None:
        handler = self.utterance_handler
        if handler is None or self._muted or not self.native.running:
            return
        should_forward, _det = self._wake_adapter.should_forward_pcm(pcm, sample_rate=16000)
        if not should_forward:
            return
        is_barge_in = self.playing
        if is_barge_in:
            self.cancel_playback("barge_in")
        if not self._busy.acquire(blocking=False):
            if not is_barge_in:
                return  # previous utterance still transcribing; drop non-barge-in duplicate
            # Barge-in utterance supersedes active playback/turn — run concurrently so coordinator interrupts
            threading.Thread(target=self._utterance_worker_unbounded, args=(pcm, handler), daemon=True).start()
            return
        thread = threading.Thread(target=self._utterance_worker, args=(pcm, handler), daemon=True)
        thread.start()

    def _utterance_worker_unbounded(self, pcm: bytes, handler: Callable[[bytes], None]) -> None:
        try:
            handler(pcm)
        except Exception as exc:  # noqa: BLE001 - capture loop must never die
            self._last_error = f"utterance_error: {exc}"
            logger.warning("[jaeger-voice] %s", self._last_error, exc_info=True)

    def _utterance_worker(self, pcm: bytes, handler: Callable[[bytes], None]) -> None:
        try:
            handler(pcm)
        except Exception as exc:  # noqa: BLE001 - capture loop must never die
            self._last_error = f"utterance_error: {exc}"
            logger.warning("[jaeger-voice] %s", self._last_error, exc_info=True)
        finally:
            self._busy.release()

    def attach_utterance_handler(self, handler: Callable[[bytes], None]) -> None:
        self.utterance_handler = handler

    # ── duplex contract (mirrors SimulatedAudioDuplex) ──────────────
    @property
    def handle_open(self) -> bool:
        return self._handle_open

    @property
    def muted(self) -> bool:
        return self._muted

    @property
    def playing(self) -> bool:
        return bool(self._playing or getattr(self.native, "is_playing", False))

    @property
    def running(self) -> bool:
        return bool(self.native.running)

    def start(self) -> dict[str, Any]:
        res = self.native.start()
        ok = bool(res.get("ok", True)) if isinstance(res, dict) else True
        self._handle_open = bool(ok)
        return {"ok": bool(ok), "device_id": self.device_id_override, "handle_open": bool(ok), "native": res}

    def stop(self) -> dict[str, Any]:
        was_open = self._handle_open
        self._handle_open = False
        try:
            self.native.stop()
        except Exception:  # noqa: BLE001
            logger.debug("native duplex stop failed", exc_info=True)
        return {"ok": True, "was_handle_open": was_open}

    def set_muted(self, muted: bool) -> None:
        self._muted = bool(muted)

    # playback: text -> kokoro/say -> pcm -> native.play_pcm16
    def begin_playback_generation(self) -> int:
        self._gen += 1
        return self._gen

    def enqueue_playback(self, text: str, *, generation: int) -> bool:
        if self._muted or generation != self._gen or not self.native.running:
            return False
        self._speak_worker(str(text), generation)
        return True

    def _speak_worker(self, text: str, generation: int) -> None:
        with self._playing_lock:
            self._playing = True
        try:
            rate = int(getattr(self.native, "playback_rate", 24000))
            pcm = self._tts_fn(text, voice=self._tts_voice, rate=rate)
            if generation == self._gen and not self._muted and pcm:
                self.native.play_pcm16(pcm, sample_rate=rate)
                self._played_count += 1
                self._playback_queued += 1
                self._last_error = ""
        except Exception as exc:  # noqa: BLE001
            self._last_error = f"playback_error: {exc}"
            logger.warning("[jaeger-voice] %s", self._last_error, exc_info=True)
        finally:
            with self._playing_lock:
                self._playing = False

    def finish_playback(self, *, generation: int) -> None:
        with self._playing_lock:
            self._playing = False

    def cancel_playback(self, reason: str = "barge_in") -> dict[str, Any]:
        t0 = time.monotonic()
        self._gen += 1
        was_playing = self._playing
        try:
            self.native.interrupt_playback()
        except Exception:  # noqa: BLE001
            logger.debug("native playback interrupt failed", exc_info=True)
        elapsed = round((time.monotonic() - t0) * 1000.0, 3)
        self._cancel_ms_history = (self._cancel_ms_history + [elapsed])[-200:]
        return {
            "ok": True,
            "reason": reason,
            "was_playing": was_playing,
            "dropped_chunks": 0,
            "cancel_ms": elapsed,
        }

    def status(self) -> Mapping[str, Any]:
        hist = sorted(self._cancel_ms_history)
        p95 = hist[min(len(hist) - 1, max(0, round(0.95 * len(hist)) - 1))] if hist else 0.0
        native_st: Mapping[str, Any] = {}
        try:
            st_fn = getattr(self.native, "status", None)
            if callable(st_fn):
                raw_st = st_fn()
                if isinstance(raw_st, Mapping):
                    native_st = raw_st
        except Exception:  # noqa: BLE001
            logger.debug("native duplex status unavailable", exc_info=True)
            native_st = {}
        tts_backend = (
            self._kokoro_adapter.active_backend
            if self._kokoro_adapter is not None
            else self._tts_mode
        )
        out: dict[str, Any] = {
            "device_id": self.device_id_override,
            "running": self.running,
            "muted": self._muted,
            "handle_open": self._handle_open,
            "playing": self._playing,
            "active_playback_gen": self._gen,
            "played_count": self._played_count,
            "playback_queued": self._playback_queued,
            "cancelled_chunks": 0,
            "barge_in_p95_ms": p95,
            "open_count": 1 if self._handle_open else 0,
            "close_count": 0 if self._handle_open else 1,
            "simulated": False,
            "tts_backend": tts_backend,
            "kokoro": self._kokoro_adapter.status() if self._kokoro_adapter is not None else {"enabled": False},
            "wake": self._wake_adapter.status(),
            "last_error": self._last_error,
        }
        if "input_callbacks" in native_st:
            out["input_callbacks"] = native_st["input_callbacks"]
            out["last_input_age_s"] = native_st.get("last_input_age_s")
        return out


def room_service(
    adapter: RealDuplexAdapter,
    *,
    transcribe: Callable[..., Mapping[str, Any]],
    runner: Callable[[str, str], str] | None,
    estop: Callable[[], bool] | None = None,
    cancel_turn_fn: Callable[[str], None] | None = None,
    session_id: str = "sess_jaeger_chat",
) -> Any:
    """Build a HeadlessVoiceService wired end-to-end to RealDuplexAdapter (PCM->WAV->STT->LLM->TTS)."""
    from .voice_service import HeadlessVoiceService

    service = HeadlessVoiceService(
        duplex=adapter,
        session_id=session_id,
        turn_runner=runner,
        estop_check=estop,
        cancel_turn_fn=cancel_turn_fn,
    )

    def _room_utterance(pcm: bytes) -> None:
        if not pcm or adapter.muted or not service.running:
            return
        wav_bytes = pcm if pcm[:4] == b"RIFF" else _pcm_to_wav(pcm, rate=16000)
        res = transcribe(wav_bytes, require_speaker_gate=True)
        transcript = str((res or {}).get("transcript") or "").strip()
        if not transcript:
            return
        if str((res or {}).get("intent") or "") == "sleep":
            try:
                service.stop(reason="voice_sleep_command")
            except Exception:  # noqa: BLE001
                logger.debug("voice sleep stop failed", exc_info=True)
            return
        # If wake gating is enabled without pre-STT ONNX backend, apply post-STT alias filter
        if adapter.wake_adapter.enabled and not adapter.wake_adapter.pre_stt_ready:
            accepted, stripped = adapter.wake_adapter.check_transcript(transcript)
            if not accepted:
                return
            transcript = stripped or transcript
        service.handle_transcript(transcript)

    adapter.attach_utterance_handler(_room_utterance)
    return service


__all__ = [
    "KokoroTTSAdapter",
    "RealDuplexAdapter",
    "WakeTriggerAdapter",
    "_pcm_to_wav",
    "_tts_say",
    "float32_samples_to_pcm16",
    "room_service",
]
