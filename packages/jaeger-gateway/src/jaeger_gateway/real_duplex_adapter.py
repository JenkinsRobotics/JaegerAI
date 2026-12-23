"""Adapter wiring NativeFullDuplexAudio into the HeadlessVoiceService duplex contract.

The room engine (VAD, endpointing, AEC, barge-in) exists in ``jaeger_droid.avaudio_duplex``
but was never integrated with the gateway's voice coordinator, whose ``SimulatedAudioDuplex``
neither captures nor speaks. This adapter exposes ``NativeFullDuplexAudio`` behind the
Simulated interface so ``HeadlessVoiceService`` drives real capture/playback unchanged.

Env knobs:
- ``JAEGER_VOICE_REAL_DUPLEX=1``  (bootstrap selects this adapter)
- ``JAEGER_VOICE_TTS_VOICE``      (macOS ``say`` voice for server-side TTS; default Tom)
- ``JAEGER_DUPLEX_PREFER_INTERNAL_SPEAKERS=0`` keeps the route on the default output device
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import io
import os
import shutil
import subprocess
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import Any, Callable, Mapping


def _tts_say(text: str, *, voice: str, rate: int) -> bytes:
    """macOS ``say`` -> 24k mono s16le PCM via ffmpeg. Returns raw PCM bytes."""
    with tempfile.TemporaryDirectory(prefix="jaeger-voice-tts-") as folder:
        aiff = Path(folder) / "out.aiff"
        wav = Path(folder) / "out.wav"
        subprocess.run(
            ["say", "-v", voice, "-o", str(aiff), text],
            capture_output=True, check=True, timeout=60,
        )
        subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(aiff),
             "-ar", str(rate), "-ac", "1", "-c:a", "pcm_s16le", str(wav)],
            capture_output=True, check=True, timeout=60,
        )
        return wav.read_bytes()


def _pcm_to_wav(pcm: bytes, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


class RealDuplexAdapter:
    """HeadlessVoiceService duplex contract backed by NativeFullDuplexAudio."""

    def __init__(
        self,
        *,
        native: Any = None,
        tts_fn: Callable[..., bytes] | None = None,
        device_id: str = "coreaudio_default",
    ) -> None:
        self._tts_voice = (os.environ.get("JAEGER_VOICE_TTS_VOICE") or "Tom").strip()
        self._tts_fn = tts_fn or _tts_say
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
        self._busy = threading.Semaphore(1)
        if native is None:
            from jaeger_droid.avaudio_duplex import NativeFullDuplexAudio

            native = NativeFullDuplexAudio(on_utterance=self._on_utterance)
        self.native = native

    # ── capture side ────────────────────────────────────────────────
    def _on_utterance(self, pcm: bytes) -> None:
        handler = self.utterance_handler
        if handler is None or self._muted or not self.native.running:
            return
        if not self._busy.acquire(blocking=False):
            return  # previous utterance still transcribing; drop
        thread = threading.Thread(target=self._utterance_worker, args=(pcm, handler), daemon=True)
        thread.start()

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
        return self._playing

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

    # playback: text -> say -> pcm -> native.play_pcm16 (worker thread)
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
        return {"ok": True, "reason": reason, "was_playing": was_playing,
                "dropped_chunks": 0, "cancel_ms": elapsed}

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
    from jaeger_droid import HeadlessVoiceService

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
        service.handle_transcript(transcript)

    adapter.attach_utterance_handler(_room_utterance)
    return service
