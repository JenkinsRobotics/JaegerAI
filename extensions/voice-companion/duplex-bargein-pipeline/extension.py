"""Duplex Voice Turn-Taking & Barge-In Pipeline extension.

Inspired by Pipecat (BSD-2-Clause, Copyright (c) 2024-2026 Daily) frame/turn
interruption semantics and Hugging Face speech-to-speech (Apache-2.0) VAD
barge-in hysteresis. Pure Python standard library, zero hardware activation.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
import logging
import re
import threading
import time
from typing import Any

logger = logging.getLogger(__name__)

VALID_STATES: frozenset[str] = frozenset(
    {"idle", "listening", "thinking", "speaking", "interrupted", "muted"}
)

_STOP_INTENT_RULES: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("stop_all", "stop everything", re.compile(r"\bstop\s+everything\b")),
    ("stop_all", "emergency stop", re.compile(r"\bemergency\s+stop\b")),
    ("stop_all", "cancel", re.compile(r"\bcancel(?:\s+(?:that|now|all|everything))?\b")),
    ("stop_vision", "stop watching", re.compile(r"\bstop\s+(?:watching|looking)\b")),
    ("stop_audio", "stop listening", re.compile(r"\bstop\s+listening\b")),
    ("stop_audio", "mute", re.compile(r"\bmute(?:\s+(?:mic|microphone|yourself|audio))?\b")),
    ("pause", "pause", re.compile(r"\bpause(?:\s+(?:now|please|that|speaking))?\b")),
)


class LocalStopIntentMatcher:
    """Offline zero-latency matcher for safety and privacy stop phrases."""

    def __init__(self) -> None:
        self._rules = _STOP_INTENT_RULES

    @staticmethod
    def _normalize(text: str) -> str:
        cleaned = re.sub(r"[^a-z0-9\s]", " ", text.lower())
        return " ".join(cleaned.split())

    def match(self, text: str) -> dict[str, Any]:
        """Match *text* against local stop/privacy phrases."""
        t0 = time.perf_counter()
        raw = text if isinstance(text, str) else ""
        normalized = self._normalize(raw)
        if not normalized:
            latency_ms = (time.perf_counter() - t0) * 1000.0
            return {
                "matched": False,
                "action": None,
                "matched_phrase": None,
                "normalized_text": "",
                "latency_ms": round(latency_ms, 4),
            }

        for action, phrase, pattern in self._rules:
            if pattern.search(normalized):
                latency_ms = (time.perf_counter() - t0) * 1000.0
                return {
                    "matched": True,
                    "action": action,
                    "matched_phrase": phrase,
                    "normalized_text": normalized,
                    "latency_ms": round(latency_ms, 4),
                }

        latency_ms = (time.perf_counter() - t0) * 1000.0
        return {
            "matched": False,
            "action": None,
            "matched_phrase": None,
            "normalized_text": normalized,
            "latency_ms": round(latency_ms, 4),
        }


class DuplexTurnStateMachine:
    """Thread-safe duplex voice turn state machine with sub-5ms barge-in flush."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] | None = None,
        speech_energy_threshold: float = 0.25,
        bargein_energy_threshold: float = 0.35,
        min_speech_onset_ms: float = 120.0,
        bargein_onset_ms: float = 100.0,
        silence_timeout_ms: float = 650.0,
    ) -> None:
        self._clock: Callable[[], float] = clock if clock is not None else time.monotonic
        self._lock = threading.RLock()
        self.speech_energy_threshold = float(speech_energy_threshold)
        self.bargein_energy_threshold = float(bargein_energy_threshold)
        self.min_speech_onset_ms = max(0.0, float(min_speech_onset_ms))
        self.bargein_onset_ms = max(0.0, float(bargein_onset_ms))
        self.silence_timeout_ms = max(1.0, float(silence_timeout_ms))

        self._state: str = "idle"
        self._generation_id: int = 0
        self._active_tts_generation_id: int | None = None
        self._flushed_generation_ids: list[int] = []
        self._last_bargein_latency_ms: float | None = None
        self._transition_count: int = 0
        self._last_event: str = "init"
        self._speech_accum_ms: float = 0.0
        self._silence_started_at: float | None = None
        self._last_frame_at: float | None = None

    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    @property
    def generation_id(self) -> int:
        with self._lock:
            return self._generation_id

    @property
    def active_tts_generation_id(self) -> int | None:
        with self._lock:
            return self._active_tts_generation_id

    def _set_state(self, new_state: str) -> None:
        if new_state not in VALID_STATES:
            raise ValueError(f"Unsupported duplex state: {new_state!r}")
        if new_state != self._state:
            self._state = new_state
            self._transition_count += 1

    def _flush_active_tts(self) -> tuple[int | None, float]:
        t0 = time.perf_counter()
        flushed = self._active_tts_generation_id
        if flushed is not None:
            self._flushed_generation_ids.append(flushed)
            if len(self._flushed_generation_ids) > 64:
                self._flushed_generation_ids = self._flushed_generation_ids[-64:]
        self._active_tts_generation_id = None
        self._generation_id += 1
        latency_ms = (time.perf_counter() - t0) * 1000.0
        self._last_bargein_latency_ms = round(latency_ms, 4)
        return flushed, self._last_bargein_latency_ms

    def _frame_delta_ms(self, now_s: float, duration_ms: float | None) -> float:
        if duration_ms is not None:
            return max(0.0, float(duration_ms))
        if self._last_frame_at is None:
            return 0.0
        return max(0.0, (now_s - self._last_frame_at) * 1000.0)

    def _handle_vad_frame(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        now_s = float(payload["now_s"]) if payload.get("now_s") is not None else float(self._clock())
        raw_energy = payload.get("energy", payload.get("speech_prob", 0.0))
        energy = float(raw_energy)
        duration_ms = payload.get("duration_ms")
        delta_ms = self._frame_delta_ms(now_s, float(duration_ms) if duration_ms is not None else None)
        self._last_frame_at = now_s

        if self._state == "muted":
            return self.snapshot()

        if self._state == "speaking":
            if energy >= self.bargein_energy_threshold:
                self._speech_accum_ms += delta_ms
                if payload.get("force_bargein") or self._speech_accum_ms >= self.bargein_onset_ms:
                    flushed_id, latency_ms = self._flush_active_tts()
                    self._speech_accum_ms = 0.0
                    self._silence_started_at = None
                    self._set_state("interrupted")
                    snap = self.snapshot()
                    snap["flushed_generation_id"] = flushed_id
                    snap["bargein_latency_ms"] = latency_ms
                    return snap
            else:
                self._speech_accum_ms = 0.0
            return self.snapshot()

        if self._state == "interrupted":
            if energy >= self.speech_energy_threshold:
                self._silence_started_at = None
                self._speech_accum_ms = 0.0
                self._set_state("listening")
            else:
                if self._silence_started_at is None:
                    self._silence_started_at = now_s
                elif (now_s - self._silence_started_at) * 1000.0 >= self.silence_timeout_ms:
                    self._silence_started_at = None
                    self._set_state("idle")
            return self.snapshot()

        if self._state in ("idle", "thinking"):
            if energy >= self.speech_energy_threshold:
                self._speech_accum_ms += delta_ms
                self._silence_started_at = None
                if self._speech_accum_ms >= self.min_speech_onset_ms:
                    self._speech_accum_ms = 0.0
                    self._set_state("listening")
            else:
                self._speech_accum_ms = 0.0
            return self.snapshot()

        if self._state == "listening":
            if energy >= self.speech_energy_threshold:
                self._silence_started_at = None
            else:
                if self._silence_started_at is None:
                    self._silence_started_at = now_s
                elif (now_s - self._silence_started_at) * 1000.0 >= self.silence_timeout_ms:
                    self._silence_started_at = None
                    self._set_state("thinking")
            return self.snapshot()

        return self.snapshot()

    def process_event(self, event: str, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Advance the state machine on *event* and return the updated snapshot."""
        ev = str(event or "").strip().lower()
        data = dict(payload) if isinstance(payload, Mapping) else {}
        with self._lock:
            self._last_event = ev
            if ev == "vad_frame":
                return self._handle_vad_frame(data)
            if ev == "mute":
                if self._active_tts_generation_id is not None:
                    self._flush_active_tts()
                self._speech_accum_ms = 0.0
                self._silence_started_at = None
                self._set_state("muted")
                return self.snapshot()
            if ev == "unmute":
                if self._state == "muted":
                    self._set_state("idle")
                return self.snapshot()
            if ev == "reset":
                self._active_tts_generation_id = None
                self._speech_accum_ms = 0.0
                self._silence_started_at = None
                self._last_frame_at = None
                self._set_state("idle")
                return self.snapshot()
            if ev in ("barge_in", "interrupt"):
                flushed_id, latency_ms = self._flush_active_tts()
                self._speech_accum_ms = 0.0
                self._silence_started_at = None
                if self._state != "muted":
                    self._set_state("interrupted")
                snap = self.snapshot()
                snap["flushed_generation_id"] = flushed_id
                snap["bargein_latency_ms"] = latency_ms
                return snap
            if ev == "assistant_start_thinking":
                if self._state != "muted":
                    self._set_state("thinking")
                return self.snapshot()
            if ev == "assistant_start_speaking":
                if self._state == "muted":
                    return self.snapshot()
                explicit_gen = data.get("generation_id")
                if explicit_gen is not None:
                    self._generation_id = max(self._generation_id, int(explicit_gen))
                else:
                    self._generation_id += 1
                self._active_tts_generation_id = self._generation_id
                self._speech_accum_ms = 0.0
                self._silence_started_at = None
                self._set_state("speaking")
                return self.snapshot()
            if ev == "assistant_finish_speaking":
                gen_filter = data.get("generation_id")
                if gen_filter is None or int(gen_filter) == self._active_tts_generation_id:
                    self._active_tts_generation_id = None
                    if self._state == "speaking":
                        self._set_state("idle")
                return self.snapshot()
            raise ValueError(f"Unsupported duplex event: {event!r}")

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "state": self._state,
                "muted": self._state == "muted",
                "generation_id": self._generation_id,
                "active_tts_generation_id": self._active_tts_generation_id,
                "flushed_generation_ids": list(self._flushed_generation_ids),
                "last_bargein_latency_ms": self._last_bargein_latency_ms,
                "transition_count": self._transition_count,
                "last_event": self._last_event,
            }


class DuplexBargeInProvider:
    """Slot provider facade for `slot:speech` (`voice-duplex-bargein`)."""

    def __init__(self, *, clock: Callable[[], float] | None = None) -> None:
        self.state_machine = DuplexTurnStateMachine(clock=clock)
        self.stop_matcher = LocalStopIntentMatcher()

    def process_event(self, event: str, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        return self.state_machine.process_event(event, payload)

    def check_stop_intent(self, text: str) -> dict[str, Any]:
        return self.stop_matcher.match(text)

    def snapshot(self) -> dict[str, Any]:
        return self.state_machine.snapshot()


_PROVIDER = DuplexBargeInProvider()


def _handle_duplex_state(arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
    _ = arguments
    return _PROVIDER.snapshot()


def _handle_duplex_event(arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
    args = dict(arguments) if isinstance(arguments, Mapping) else {}
    event = str(args.pop("event", "")).strip()
    if not event:
        raise ValueError("Missing required 'event' argument.")
    return _PROVIDER.process_event(event, args)


def _handle_check_stop_intent(arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
    args = arguments or {}
    return _PROVIDER.check_stop_intent(str(args.get("text") or ""))


def register(ctx: Any) -> None:
    """Register duplex voice turn-taking tools and `slot:speech` provider."""
    global _PROVIDER
    cfg = dict(getattr(ctx, "config", {}) or {})
    _PROVIDER = DuplexBargeInProvider()
    if "speech_energy_threshold" in cfg:
        _PROVIDER.state_machine.speech_energy_threshold = float(cfg["speech_energy_threshold"])
    if "bargein_energy_threshold" in cfg:
        _PROVIDER.state_machine.bargein_energy_threshold = float(cfg["bargein_energy_threshold"])
    if "silence_timeout_ms" in cfg:
        _PROVIDER.state_machine.silence_timeout_ms = max(1.0, float(cfg["silence_timeout_ms"]))

    ctx.register_tool(
        "voice_duplex_state",
        _handle_duplex_state,
        description="Return current duplex voice turn-taking state, active TTS generation ID, and barge-in metrics.",
        parameters={"type": "object", "properties": {}},
        read_only=True,
    )
    ctx.register_tool(
        "voice_duplex_event",
        _handle_duplex_event,
        description="Dispatch a duplex voice lifecycle or VAD frame event (vad_frame, barge_in, assistant_start_speaking, assistant_finish_speaking, mute, unmute, reset).",
        parameters={
            "type": "object",
            "properties": {
                "event": {"type": "string", "description": "Event name to dispatch."},
                "energy": {"type": "number", "description": "VAD energy or speech probability [0.0..1.0]."},
                "duration_ms": {"type": "number", "description": "Frame duration in milliseconds."},
                "now_s": {"type": "number", "description": "Optional deterministic timestamp in seconds."},
                "generation_id": {"type": "integer", "description": "Optional TTS generation ID."},
                "force_bargein": {"type": "boolean", "description": "Immediately interrupt speaking state."},
            },
            "required": ["event"],
        },
        read_only=False,
    )
    ctx.register_tool(
        "voice_check_stop_intent",
        _handle_check_stop_intent,
        description="Run offline zero-latency local stop/privacy intent matching against a transcript phrase.",
        parameters={
            "type": "object",
            "properties": {"text": {"type": "string", "description": "Transcript text to check."}},
            "required": ["text"],
        },
        read_only=True,
    )
    if hasattr(ctx, "register_slot"):
        ctx.register_slot(
            "speech",
            "voice-duplex-bargein",
            _PROVIDER,
            priority=60,
            description="In-process duplex voice turn-taking and sub-5ms barge-in interruption pipeline.",
            capabilities=("duplex_turn_fsm", "vad_bargein", "local_stop_intent"),
        )


def teardown() -> None:
    """Reset duplex voice state machine on plugin unload."""
    global _PROVIDER
    _PROVIDER = DuplexBargeInProvider()
    logger.debug("duplex-bargein-pipeline torn down")
