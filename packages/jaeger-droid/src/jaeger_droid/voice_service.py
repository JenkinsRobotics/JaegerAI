"""Gateway-owned headless full-duplex voice service (works with zero UI open).

Closes the split-brain gap where voice capture depended on a browser tab or UI bridge:
- Owns mic capture, speaker playback, echo/chatter rejection, and barge-in cancellation
  directly behind ``jaeger_contracts.AudioDuplexPort``.
- Supports explicit mic mute (blocks live transcription), privacy-off handle release
  (target <= 2s), and deterministic barge-in cancellation (target p95 <= 500ms) that
  discards stale audio chunks and preserves the same continuous conversation session.
"""

from __future__ import annotations

import math
import os
import re
import threading
import time
import uuid
from typing import Any, Callable, Mapping, Sequence

from .avaudio_duplex import OwnVoiceGuard
import logging

logger = logging.getLogger(__name__)

_NON_SPEECH_RE = re.compile(r"^\s*(?:\[[^\]]+\]|\([^)]+\)|\*[^*]+\*|[.,!?;:\-—\s]+)+\s*$")


class SimulatedAudioDuplex:
    """Deterministic AudioDuplexPort for headless CI and A02/A05 acceptance verification."""

    def __init__(self, *, device_id: str = "primary_audio") -> None:
        self.device_id = device_id
        self._lock = threading.RLock()
        self._running = False
        self._muted = False
        self._handle_open = False
        self._playing = False
        self._active_playback_gen = 0
        self._playback_chunks: list[dict[str, Any]] = []
        self._played_chunks: list[dict[str, Any]] = []
        self._cancelled_chunks = 0
        self._cancel_latencies_ms: list[float] = []
        self._open_count = 0
        self._close_count = 0

    @property
    def running(self) -> bool:
        with self._lock:
            return self._running

    @property
    def muted(self) -> bool:
        with self._lock:
            return self._muted

    @property
    def handle_open(self) -> bool:
        with self._lock:
            return self._handle_open

    @property
    def playing(self) -> bool:
        with self._lock:
            return self._playing

    def start(self) -> dict[str, Any]:
        with self._lock:
            if self._running and self._handle_open:
                return {"ok": True, "already_running": True, "handle_open": True}
            self._running = True
            self._handle_open = True
            self._open_count += 1
            return {"ok": True, "device_id": self.device_id, "handle_open": True}

    def stop(self) -> dict[str, Any]:
        t0 = time.monotonic()
        with self._lock:
            was_open = self._handle_open
            self._running = False
            self._handle_open = False
            self._playing = False
            self._active_playback_gen += 1
            self._cancelled_chunks += len(self._playback_chunks)
            self._playback_chunks.clear()
            if was_open:
                self._close_count += 1
        return {
            "ok": True,
            "device_id": self.device_id,
            "handle_released": True,
            "elapsed_ms": round((time.monotonic() - t0) * 1000.0, 2),
        }

    def set_muted(self, muted: bool) -> None:
        with self._lock:
            self._muted = bool(muted)

    def enqueue_playback(self, text: str, *, generation: int) -> bool:
        with self._lock:
            if not self._running or generation != self._active_playback_gen:
                self._cancelled_chunks += 1
                return False
            self._playing = True
            chunk = {"text": text, "generation": generation, "ts": time.monotonic()}
            self._playback_chunks.append(chunk)
            self._played_chunks.append(chunk)
            return True

    def finish_playback(self, *, generation: int) -> None:
        with self._lock:
            if generation == self._active_playback_gen:
                self._playing = False
                self._playback_chunks.clear()

    def begin_playback_generation(self) -> int:
        with self._lock:
            self._active_playback_gen += 1
            return self._active_playback_gen

    def cancel_playback(self, reason: str = "barge_in") -> dict[str, Any]:
        t0 = time.monotonic()
        with self._lock:
            self._active_playback_gen += 1
            dropped = len(self._playback_chunks)
            self._cancelled_chunks += dropped
            self._playback_chunks.clear()
            was_playing = self._playing
            self._playing = False
            elapsed_ms = round((time.monotonic() - t0) * 1000.0, 3)
            self._cancel_latencies_ms.append(elapsed_ms)
            if len(self._cancel_latencies_ms) > 200:
                self._cancel_latencies_ms = self._cancel_latencies_ms[-200:]
        return {
            "ok": True,
            "reason": reason,
            "was_playing": was_playing,
            "dropped_chunks": dropped,
            "cancel_ms": elapsed_ms,
        }

    def status(self) -> Mapping[str, Any]:
        with self._lock:
            lats = sorted(self._cancel_latencies_ms)
            p95 = lats[min(len(lats) - 1, math.ceil(0.95 * len(lats)) - 1)] if lats else 0.0
            return {
                "device_id": self.device_id,
                "running": self._running,
                "muted": self._muted,
                "handle_open": self._handle_open,
                "playing": self._playing,
                "active_playback_gen": self._active_playback_gen,
                "played_count": len(self._played_chunks),
                "cancelled_chunks": self._cancelled_chunks,
                "barge_in_p95_ms": round(p95, 3),
                "open_count": self._open_count,
                "close_count": self._close_count,
                "simulated": True,
            }


class HeadlessVoiceService:
    """Headless host voice conversation coordinator owned by Gateway (zero UI dependency)."""

    def __init__(
        self,
        *,
        duplex: Any = None,
        session_id: str = "sess_jaeger_chat",
        turn_runner: Callable[[str, str], str] | None = None,
        cancel_turn_fn: Callable[[str], None] | None = None,
        estop_check: Callable[[], bool] | None = None,
        wake_aliases: Sequence[str] = ("jaeger", "droid"),
        active_window_s: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._lock = threading.RLock()
        self._duplex = duplex or SimulatedAudioDuplex()
        self._session_id = str(session_id or "sess_jaeger_chat")
        self._turn_runner = turn_runner
        self._cancel_turn_fn = cancel_turn_fn
        self._estop_check = estop_check
        self._wake_aliases = tuple(a.strip().lower() for a in wake_aliases if str(a).strip())
        self._active_window_s = max(1.0, float(active_window_s))
        self._clock = clock
        self._own_voice = OwnVoiceGuard()
        self._running = False
        self._stop_epoch = 0
        self._turn_gen = 0
        self._last_interaction_mono = 0.0
        self._exchanges = 0
        self._barge_ins = 0
        self._rejected_echo = 0
        self._rejected_chatter = 0
        self._rejected_muted = 0
        self._rejected_late = 0
        self._barge_in_latencies_ms: list[float] = []
        self._conversation_log: list[dict[str, Any]] = []

    @property
    def session_id(self) -> str:
        return self._session_id

    @property
    def running(self) -> bool:
        with self._lock:
            return self._running

    @property
    def muted(self) -> bool:
        return bool(self._duplex.muted)

    def start(self, *, reason: str = "policy") -> dict[str, Any]:
        if self._estop_check is not None and self._estop_check():
            return {"ok": False, "error": "estop_active"}
        res = self._duplex.start()
        if not res.get("ok"):
            return dict(res)
        with self._lock:
            self._running = True
        return {"ok": True, "session_id": self._session_id, "reason": reason, "duplex": dict(self._duplex.status())}

    def stop(self, *, reason: str = "privacy_off") -> dict[str, Any]:
        t0 = time.monotonic()
        with self._lock:
            self._stop_epoch += 1
            self._turn_gen += 1
            self._running = False
        res = self._duplex.stop()
        return {
            "ok": bool(res.get("ok", True)),
            "reason": reason,
            "stop_epoch": self._stop_epoch,
            "handle_released": not bool(getattr(self._duplex, "handle_open", False)),
            "elapsed_ms": round((time.monotonic() - t0) * 1000.0, 2),
        }

    def set_muted(self, muted: bool) -> dict[str, Any]:
        self._duplex.set_muted(bool(muted))
        return {"ok": True, "muted": self.muted}

    def interrupt(self, reason: str = "barge_in") -> dict[str, Any]:
        t0 = time.monotonic()
        with self._lock:
            self._turn_gen += 1
            self._barge_ins += 1
        if self._cancel_turn_fn is not None:
            try:
                self._cancel_turn_fn(self._session_id)
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)
        cancel_res = self._duplex.cancel_playback(reason=reason)
        elapsed_ms = round((time.monotonic() - t0) * 1000.0, 3)
        with self._lock:
            self._barge_in_latencies_ms.append(elapsed_ms)
            if len(self._barge_in_latencies_ms) > 200:
                self._barge_in_latencies_ms = self._barge_in_latencies_ms[-200:]
        return {
            "ok": True,
            "reason": reason,
            "turn_gen": self._turn_gen,
            "cancel_ms": elapsed_ms,
            "duplex": cancel_res,
        }

    def _is_addressed(self, text: str, *, addressed: bool | None) -> bool:
        if addressed is True:
            return True
        if addressed is False:
            return False
        low = text.strip().lower()
        # Room co-presence mode: once the speaker gate + sound gate have filtered input,
        # treat every surviving utterance as addressed (droid-in-conversation, not an assistant).
        if (os.environ.get("JAEGER_VOICE_ALWAYS_ON", "") or "").strip().lower() in ("1", "true", "yes", "on"):
            return True
        if any(alias in low for alias in self._wake_aliases):
            return True
        # Continue conversation without repeating wake word while active window is warm
        if self._last_interaction_mono > 0.0 and (self._clock() - self._last_interaction_mono) <= self._active_window_s:
            return True
        return False

    def handle_transcript(
        self,
        transcript: str,
        *,
        addressed: bool | None = None,
        from_own_playback: bool = False,
        barge_in: bool = False,
        epoch: int | None = None,
    ) -> dict[str, Any]:
        """Process one local STT transcript through mute, echo, chatter, barge-in, and turn dispatch."""
        with self._lock:
            if not self._running:
                self._rejected_late += 1
                return {"ok": False, "accepted": False, "reason": "voice_stopped"}
            if epoch is not None and epoch != self._stop_epoch:
                self._rejected_late += 1
                return {"ok": False, "accepted": False, "reason": "stale_stop_epoch"}
            if self._estop_check is not None and self._estop_check():
                return {"ok": False, "accepted": False, "reason": "estop_active"}
            if self._duplex.muted:
                self._rejected_muted += 1
                return {"ok": False, "accepted": False, "reason": "mic_muted"}

        cleaned = str(transcript or "").strip()
        if not cleaned or _NON_SPEECH_RE.match(cleaned):
            with self._lock:
                self._rejected_chatter += 1
            return {"ok": False, "accepted": False, "reason": "non_speech"}

        # Reject self-playback echo via playback reference / OwnVoiceGuard
        if from_own_playback:
            with self._lock:
                self._rejected_echo += 1
            return {"ok": False, "accepted": False, "reason": "own_playback_rejected"}
        echo_check = self._own_voice.check_candidate(cleaned)
        if echo_check.is_own_voice:
            with self._lock:
                self._rejected_echo += 1
            return {"ok": False, "accepted": False, "reason": f"echo_rejected:{echo_check.reason}"}

        if not self._is_addressed(cleaned, addressed=addressed):
            with self._lock:
                self._rejected_chatter += 1
            return {"ok": False, "accepted": False, "reason": "unaddressed_chatter"}

        cancel_info: dict[str, Any] | None = None
        if barge_in or bool(getattr(self._duplex, "playing", False)):
            cancel_info = self.interrupt(reason="barge_in")

        with self._lock:
            self._turn_gen += 1
            my_gen = self._turn_gen
            my_epoch = self._stop_epoch
            self._last_interaction_mono = self._clock()

        reply = ""
        if self._turn_runner is not None:
            reply = str(self._turn_runner(self._session_id, cleaned) or "").strip()

        # Drop stale reply if interrupted or stopped while generating!
        with self._lock:
            if not self._running or my_epoch != self._stop_epoch or my_gen != self._turn_gen:
                self._rejected_late += 1
                return {"ok": False, "accepted": False, "reason": "superseded_by_interrupt_or_stop"}

        spoken = False
        if reply:
            self._own_voice.record_assistant_speech(reply)
            if hasattr(self._duplex, "begin_playback_generation"):
                pb_gen = self._duplex.begin_playback_generation()
                spoken = bool(self._duplex.enqueue_playback(reply, generation=pb_gen))
            else:
                spoken = True

        with self._lock:
            self._exchanges += 1
            entry = {
                "turn_id": uuid.uuid4().hex[:10],
                "session_id": self._session_id,
                "user": cleaned,
                "reply": reply,
                "spoken": spoken,
                "barge_in": cancel_info is not None,
                "ts": time.time(),
            }
            self._conversation_log.append(entry)
            if len(self._conversation_log) > 200:
                self._conversation_log = self._conversation_log[-200:]
        return {
            "ok": True,
            "accepted": True,
            "session_id": self._session_id,
            "reply": reply,
            "spoken": spoken,
            "barge_in": cancel_info,
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            lats = sorted(self._barge_in_latencies_ms)
            p95 = lats[min(len(lats) - 1, math.ceil(0.95 * len(lats)) - 1)] if lats else 0.0
            return {
                "running": self._running,
                "muted": self.muted,
                "session_id": self._session_id,
                "stop_epoch": self._stop_epoch,
                "exchanges": self._exchanges,
                "barge_ins": self._barge_ins,
                "barge_in_p95_ms": round(p95, 3),
                "rejected_echo": self._rejected_echo,
                "rejected_chatter": self._rejected_chatter,
                "rejected_muted": self._rejected_muted,
                "rejected_late": self._rejected_late,
                "duplex": dict(self._duplex.status()),
            }


__all__ = ["HeadlessVoiceService", "SimulatedAudioDuplex"]
