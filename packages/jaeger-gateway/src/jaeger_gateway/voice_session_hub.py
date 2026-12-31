"""Single shared VoiceSessionHub backing every door and routing audio through VoiceEngineRegistry."""

from __future__ import annotations

import io
import logging
import os
import subprocess
import tempfile
import threading
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any

from aiohttp import web
from jaeger_contracts.voice_session import (
    VoiceDoor,
    VoiceDuplexMode,
    VoiceSession,
    VoiceState,
)
from jaeger_realtime import (
    DuplexPolicyDecision,
    VoiceEngineRegistry,
    build_default_voice_registry,
    resolve_duplex_mode,
)
from jaeger_realtime.streaming_stt import ChunkedMlxWhisperStreamer
from jaeger_realtime.voice_session import VoiceSessionStateMachine

from .voice_routing import parse_spoken_teammate_directive, resolve_voice_target_session

logger = logging.getLogger(__name__)

VOICE_SESSION_HUB_KEY: web.AppKey[VoiceSessionHub] = web.AppKey("voice_session_hub", object)  # type: ignore[arg-type]


def _pcm_to_wav_bytes(pcm_bytes: bytes, sample_rate: int = 24000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def _wav_to_mp3_bytes(wav_bytes: bytes) -> bytes:
    with tempfile.TemporaryDirectory(prefix="jaeger_tts_") as td:
        wav_path = Path(td) / "speech.wav"
        mp3_path = Path(td) / "speech.mp3"
        wav_path.write_bytes(wav_bytes)
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav_path), "-codec:a", "libmp3lame", "-qscale:a", "4", str(mp3_path)],
            check=True,
            timeout=20,
            capture_output=True,
        )
        return mp3_path.read_bytes()


class VoiceSessionHub:
    """Single voice session hub shared by wake, composer, macOS, iOS, and phone doors."""

    def __init__(
        self,
        *,
        registry: VoiceEngineRegistry | None = None,
        store: Any | None = None,
        modules: Any | None = None,
        state_dir: Path | str | None = None,
        work_active_provider: Callable[[], bool] | None = None,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        self.registry = registry or build_default_voice_registry()
        self.store = store
        self.modules = modules
        self.state_dir = Path(state_dir).expanduser() if state_dir is not None else None
        self._work_active_provider = work_active_provider
        self._active_work_runs: set[str] = set()
        self._on_event = on_event
        self._lock = threading.RLock()
        self._transcript_log: list[dict[str, Any]] = []
        self._sm = VoiceSessionStateMachine(
            default_agent_id="jaeger",
            on_change=self._on_session_change,
        )

    def _on_session_change(self, sess: VoiceSession | None) -> None:
        if self._on_event is not None:
            self._on_event(
                "voice.session_changed",
                {"session": sess.to_dict() if sess is not None else None, "state": self.effective_state()},
            )

    def _receipt_path(self) -> Path | None:
        if self.state_dir is not None:
            return self.state_dir / "voice_duplex_hardware_cert.json"
        return None

    def duplex_decision(self) -> DuplexPolicyDecision:
        mod_enabled: bool | None = None
        if self.modules is not None:
            try:
                mod_enabled = bool(self.modules.is_enabled("voice_duplex"))
            except KeyError:
                mod_enabled = False
        return resolve_duplex_mode(
            receipt_path=self._receipt_path(),
            registry=self.registry,
            module_enabled=mod_enabled,
        )

    def set_work_run_active(self, run_id: str, active: bool) -> None:
        rid = (run_id or "").strip()
        if not rid:
            return
        with self._lock:
            if active:
                self._active_work_runs.add(rid)
            else:
                self._active_work_runs.discard(rid)

    def is_work_active(self) -> bool:
        with self._lock:
            if self._active_work_runs:
                return True
        if self._work_active_provider is not None:
            return bool(self._work_active_provider())
        return False

    def effective_state(self) -> VoiceState:
        """Compute truthful VoiceState: working only when a work.* run is active."""
        active = self._sm.active
        if active is None:
            return "off"
        if active.state in ("speaking", "thinking"):
            return active.state
        if self.is_work_active():
            return "working"
        return active.state

    @property
    def active_session(self) -> VoiceSession | None:
        return self._sm.active

    def open_session(
        self,
        *,
        door: VoiceDoor,
        session_id: str | None = None,
        generation: int | None = None,
    ) -> tuple[VoiceSession, bool]:
        target_sid, resolved_gen = resolve_voice_target_session(
            store=self.store,
            requested_session_id=session_id,
            default_agent_id="jaeger",
        )
        gen = resolved_gen if generation is None else int(generation)
        dec = self.duplex_decision()
        duplex: VoiceDuplexMode = dec.mode
        return self._sm.open_or_join(
            door=door,
            session_id=target_sid,
            generation=gen,
            duplex=duplex,
        )

    def address_teammate(self, voice_session_id: str, teammate_id: str) -> VoiceSession:
        return self._sm.address_teammate(voice_session_id, teammate_id)

    def apply_spoken_directive(self, transcript: str, *, known_teammates: tuple[str, ...] | None = None) -> tuple[str | None, str]:
        teammate, cleaned = parse_spoken_teammate_directive(transcript, known_teammates=known_teammates)
        active = self._sm.active
        if teammate and active is not None:
            self._sm.address_teammate(active.voice_session_id, teammate)
        return teammate, cleaned

    def set_state(self, state: VoiceState) -> VoiceSession | None:
        return self._sm.set_state(state)

    def barge_in(self) -> VoiceSession | None:
        return self._sm.barge_in()

    def close_session(self, voice_session_id: str | None = None) -> bool:
        return self._sm.close(voice_session_id)

    def append_transcript(
        self,
        *,
        session_id: str,
        generation: int,
        role: str,
        text: str,
    ) -> tuple[bool, str]:
        """Write a voice transcript entry through the (session_id, generation) write fence."""
        ok, reason = self._sm.validate_write_fence(session_id=session_id, generation=generation)
        if not ok:
            return False, reason
        entry = {
            "session_id": session_id,
            "generation": int(generation),
            "role": str(role or "user"),
            "text": str(text or "").strip(),
        }
        with self._lock:
            self._transcript_log.append(entry)
        if self.store is not None:
            append_fn = getattr(self.store, "append_message", None) or getattr(self.store, "add_message", None)
            if callable(append_fn):
                try:
                    append_fn(session_id, role, entry["text"])
                except TypeError:
                    logger.debug("Store append signature differs; recorded in hub log", exc_info=True)
        return True, "ok"

    def transcript_entries(self, session_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if session_id is None:
                return list(self._transcript_log)
            return [e for e in self._transcript_log if e["session_id"] == session_id]

    def transcribe_audio(self, audio_bytes: bytes, *, sample_rate: int = 16000) -> dict[str, Any]:
        """Transcribe audio bytes via VoiceEngineRegistry (MLX Whisper primary + failover)."""
        fd, tmp_path = tempfile.mkstemp(prefix="jaeger_hub_stt_", suffix=".wav")
        os.close(fd)
        try:
            if audio_bytes[:4] == b"RIFF":
                Path(tmp_path).write_bytes(audio_bytes)
            else:
                with wave.open(tmp_path, "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(sample_rate)
                    wf.writeframes(audio_bytes)
            res = self.registry.transcribe(tmp_path, sample_rate=sample_rate)
            return {
                "transcript": res.text,
                "text": res.text,
                "provider": res.engine,
                "model_id": res.model_id,
                "latency_ms": res.latency_ms,
            }
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                logger.debug("Failed to unlink temp hub STT file %s", tmp_path)

    def synthesize_speech(self, text: str, *, voice: str = "", fmt: str = "mp3") -> tuple[bytes, str, str, int]:
        """Synthesize speech via VoiceEngineRegistry (Kokoro MLX primary + failover)."""
        res = self.registry.synthesize(text, voice=voice)
        sr = int(res.sample_rate or 24000)
        raw_obj = getattr(res, "audio", None)
        if raw_obj is None:
            raw_obj = getattr(res, "audio_bytes", b"")
        if isinstance(raw_obj, (bytes, bytearray, memoryview)):
            raw = bytes(raw_obj)
        else:
            import numpy as np

            arr = np.asarray(raw_obj, dtype=np.float32).reshape(-1)
            arr = np.clip(arr, -1.0, 1.0)
            raw = (arr * 32767.0).astype("<i2").tobytes()
        if fmt == "pcm":
            return raw, "audio/pcm", res.engine, sr
        wav_bytes = raw if raw[:4] == b"RIFF" else _pcm_to_wav_bytes(raw, sample_rate=sr)
        if fmt == "wav":
            return wav_bytes, "audio/wav", res.engine, sr
        try:
            mp3_bytes = _wav_to_mp3_bytes(wav_bytes)
            return mp3_bytes, "audio/mpeg", res.engine, sr
        except (OSError, subprocess.SubprocessError):
            logger.debug("ffmpeg mp3 conversion unavailable; returning wav", exc_info=True)
            return wav_bytes, "audio/wav", res.engine, sr

    def create_streaming_stt(self, *, chunk_interval_ms: int = 500) -> ChunkedMlxWhisperStreamer:
        return ChunkedMlxWhisperStreamer(chunk_interval_ms=chunk_interval_ms)

    def snapshot(self) -> dict[str, Any]:
        dec = self.duplex_decision()
        snap = self._sm.snapshot()
        return {
            "active": snap["active"],
            "state": self.effective_state(),
            "working": self.is_work_active(),
            "duplex": dec.mode,
            "duplex_decision": dec.to_dict(),
            "barge_in_count": snap["barge_in_count"],
            "session": snap["session"],
            "engines": self.registry.status(),
        }


def ensure_voice_session_hub(
    app: web.Application,
    *,
    registry: VoiceEngineRegistry | None = None,
    store: Any | None = None,
    modules: Any | None = None,
    state_dir: Path | str | None = None,
) -> VoiceSessionHub:
    existing = app.get(VOICE_SESSION_HUB_KEY)
    if existing is not None:
        return existing
    hub = VoiceSessionHub(
        registry=registry,
        store=store,
        modules=modules,
        state_dir=state_dir,
    )
    app[VOICE_SESSION_HUB_KEY] = hub
    return hub


__all__ = [
    "VOICE_SESSION_HUB_KEY",
    "VoiceSessionHub",
    "ensure_voice_session_hub",
]
