"""Full-duplex voice bridge connecting STT -> AmbientSpeechGate -> Responder -> LLMSpeechGate -> TTS.

Designed to satisfy Directive §13's 10-turn voice exchange + mid-speech barge-in
acceptance test plus VoiceLLM's self-speech echo filter, LLM ``<ignore>``/``<reply>``
gating, mutual farewell detection, and follow-up chime hooks while remaining 100%
testable with either live hardware or injected callbacks.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import threading
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from .presence import (
    AmbientSpeechGate,
    GateDecision,
    LLMSpeechGate,
    RealtimeVoiceSession,
    is_farewell,
)

AsyncResponder = Callable[[str], Awaitable[str] | AsyncIterator[str]]
AsyncTtsFn = Callable[[str, threading.Event], Awaitable[None]]



def _current_task_cancelling() -> bool:
    """True when the task running handle_utterance_async was itself cancelled."""
    current = asyncio.current_task()
    return current is not None and current.cancelling() > 0


async def _cancel_child(task: asyncio.Task[Any]) -> None:
    if not task.done():
        task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


class FullDuplexVoiceBridge:
    """Coordinates continuous room listening, echo rejection, LLM gating, and barge-in."""

    def __init__(
        self,
        *,
        responder: Callable[[str], str],
        on_tts_start: Callable[[str], None] | None = None,
        on_tts_cancel: Callable[[str], None] | None = None,
        on_chime: Callable[[str], None] | None = None,
        session: RealtimeVoiceSession | None = None,
        use_llm_gate: bool = True,
        async_responder: AsyncResponder | None = None,
        async_tts: AsyncTtsFn | None = None,
        on_state_change: Callable[[str], None] | None = None,
    ) -> None:
        self._responder = responder
        self._on_tts_start = on_tts_start
        self._on_tts_cancel = on_tts_cancel
        self._async_responder = async_responder
        self._async_tts = async_tts
        self._use_llm_gate = bool(use_llm_gate)
        self._cancelled_turns: deque[str] = deque(maxlen=256)
        self._lock = threading.RLock()
        self.session = session or RealtimeVoiceSession(
            gate=AmbientSpeechGate(),
            on_barge_in=self._handle_barge_in,
            on_chime=on_chime,
        )
        self._history: deque[dict[str, Any]] = deque(maxlen=256)
        self._turn_count = 0
        self._on_state_change = on_state_change
        self._active_llm_task: asyncio.Task[str] | None = None
        self._active_tts_task: asyncio.Task[None] | None = None
        self._active_tts_cancel: threading.Event | None = None

    def _emit_state(self, state: str) -> None:
        if self._on_state_change is not None:
            self._on_state_change(state)

    def _handle_barge_in(self, interrupting_text: str) -> None:
        self._cancelled_turns.append(interrupting_text)
        if self._active_tts_cancel is not None:
            self._active_tts_cancel.set()
        if self._on_tts_cancel is not None:
            self._on_tts_cancel(interrupting_text)
        self._emit_state("listening")

    @property
    def is_speaking(self) -> bool:
        """True while the session is currently outputting assistant speech."""
        return bool(self.session.snapshot().get("speaking", False))

    @property
    def has_active_turn(self) -> bool:
        """True while an async LLM generation or TTS synthesis task is still running."""
        llm_running = self._active_llm_task is not None and not self._active_llm_task.done()
        tts_running = self._active_tts_task is not None and not self._active_tts_task.done()
        return llm_running or tts_running

    async def cancel_active(self, reason: str = "barge_in") -> dict[str, Any]:
        """Cancel any in-flight async LLM stream and/or TTS synthesis task cleanly."""
        llm_task = self._active_llm_task
        tts_task = self._active_tts_task
        tts_cancel = self._active_tts_cancel
        self._active_llm_task = None
        self._active_tts_task = None
        self._active_tts_cancel = None

        llm_cancelled = False
        tts_cancelled = False

        if tts_cancel is not None:
            tts_cancel.set()
            tts_cancelled = True

        if llm_task is not None and not llm_task.done():
            llm_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await llm_task
            llm_cancelled = True

        if tts_task is not None and not tts_task.done():
            tts_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await tts_task
            tts_cancelled = True

        with self._lock:
            was_speaking = self.is_speaking
            if was_speaking:
                self.session.end_speaking()
            if llm_cancelled or tts_cancelled or was_speaking:
                self._handle_barge_in(reason)
            barge_in_count = self.session.snapshot()["barge_in_count"]

        return {
            "cancelled": llm_cancelled or tts_cancelled or was_speaking,
            "llm_cancelled": llm_cancelled,
            "tts_cancelled": tts_cancelled,
            "barge_in_count": barge_in_count,
        }

    def handle_utterance(
        self,
        transcript: str,
        *,
        in_active_dialog: bool = False,
        still_speaking: bool = False,
        now: float | None = None,
    ) -> dict[str, Any]:
        """Process one transcribed room utterance with echo filter, LLM gate, and barge-in."""
        with self._lock:
            if still_speaking:
                self.session.begin_speaking()
            decision: GateDecision = self.session.on_heard_transcript(
                transcript,
                in_active_dialog=in_active_dialog,
                now=now,
            )
            if decision.action != "reply":
                return {"action": "ignore", "decision": decision.to_dict(), "reply": ""}

        raw_reply = self._responder(decision.transcript)
        reply = raw_reply
        if self._use_llm_gate:
            llm_gate = LLMSpeechGate()
            gate_action, cleaned = llm_gate.evaluate_complete(raw_reply)
            if gate_action == "ignore":
                with self._lock:
                    self.session.note_llm_ignored()
                return {
                    "action": "ignore",
                    "decision": GateDecision("ignore", "llm_gate_ignored", decision.transcript, 0.95).to_dict(),
                    "reply": "",
                }
            reply = cleaned

        if not (reply or "").strip():
            with self._lock:
                self.session.note_llm_ignored()
            return {
                "action": "ignore",
                "decision": GateDecision("ignore", "empty_reply", decision.transcript, 0.95).to_dict(),
                "reply": "",
            }

        with self._lock:
            self.session.record_assistant_speech(reply, now=now)
            self.session.begin_speaking()
        try:
            if self._on_tts_start is not None:
                self._on_tts_start(reply)
        finally:
            with self._lock:
                self.session.end_speaking()

        return self._finalize_turn(decision, reply)

    async def handle_utterance_async(
        self,
        transcript: str,
        *,
        in_active_dialog: bool = False,
        still_speaking: bool = False,
        now: float | None = None,
        responder: AsyncResponder | None = None,
        tts_fn: AsyncTtsFn | None = None,
        on_llm_delta: Callable[[str], Awaitable[None] | None] | None = None,
    ) -> dict[str, Any]:
        """Async full-duplex turn with real asyncio cancellation of in-flight LLM and TTS on barge-in."""
        had_active = self.has_active_turn
        with self._lock:
            if still_speaking or had_active:
                self.session.begin_speaking()
            decision: GateDecision = self.session.on_heard_transcript(
                transcript,
                in_active_dialog=in_active_dialog,
                now=now,
            )
            if decision.action != "reply":
                if had_active and not still_speaking and not self.is_speaking:
                    self.session.begin_speaking()
                return {"action": "ignore", "decision": decision.to_dict(), "reply": ""}

        if had_active or still_speaking:
            await self.cancel_active(decision.transcript)

        active_responder = responder or self._async_responder

        self._emit_state("thinking")

        async def _run_llm() -> str:
            if active_responder is None:
                result: Any = await asyncio.to_thread(self._responder, decision.transcript)
            else:
                result = active_responder(decision.transcript)
            if inspect.isawaitable(result):
                result = await result
            if hasattr(result, "__aiter__"):
                chunks: list[str] = []
                async for piece in result:  # type: ignore[union-attr]
                    text_piece = str(piece)
                    chunks.append(text_piece)
                    if on_llm_delta is not None:
                        cb_res = on_llm_delta(text_piece)
                        if inspect.isawaitable(cb_res):
                            await cb_res
                return "".join(chunks)
            return str(result)

        llm_task = asyncio.create_task(_run_llm())
        self._active_llm_task = llm_task
        try:
            raw_reply = await asyncio.shield(llm_task)
        except asyncio.CancelledError:
            if _current_task_cancelling():
                await _cancel_child(llm_task)
                raise
            return {
                "action": "cancelled",
                "decision": decision.to_dict(),
                "reply": "",
                "cancelled": True,
                "stage": "llm",
            }
        finally:
            if self._active_llm_task is llm_task:
                self._active_llm_task = None

        if hasattr(raw_reply, "__aiter__"):
            collected: list[str] = []
            async for piece in raw_reply:  # type: ignore[union-attr]
                collected.append(str(piece))
            raw_reply = "".join(collected)
        reply = str(raw_reply)
        if self._use_llm_gate:
            llm_gate = LLMSpeechGate()
            gate_action, cleaned = llm_gate.evaluate_complete(reply)
            if gate_action == "ignore":
                with self._lock:
                    self.session.note_llm_ignored()
                return {
                    "action": "ignore",
                    "decision": GateDecision("ignore", "llm_gate_ignored", decision.transcript, 0.95).to_dict(),
                    "reply": "",
                }
            reply = cleaned

        if not (reply or "").strip():
            with self._lock:
                self.session.note_llm_ignored()
            return {
                "action": "ignore",
                "decision": GateDecision("ignore", "empty_reply", decision.transcript, 0.95).to_dict(),
                "reply": "",
            }

        active_tts = tts_fn or self._async_tts
        tts_cancel_ev = threading.Event()
        with self._lock:
            self.session.record_assistant_speech(reply, now=now)
            self.session.begin_speaking()
            self._active_tts_cancel = tts_cancel_ev
        self._emit_state("speaking")

        async def _run_tts() -> None:
            if active_tts is not None:
                await active_tts(reply, tts_cancel_ev)
            elif self._on_tts_start is not None:
                await asyncio.to_thread(self._on_tts_start, reply)

        tts_task = asyncio.create_task(_run_tts())
        self._active_tts_task = tts_task
        try:
            await asyncio.shield(tts_task)
        except asyncio.CancelledError:
            tts_cancel_ev.set()
            if _current_task_cancelling():
                await _cancel_child(tts_task)
                raise
            return {
                "action": "cancelled",
                "decision": decision.to_dict(),
                "reply": reply,
                "cancelled": True,
                "stage": "tts",
            }
        finally:
            if self._active_tts_task is tts_task:
                self._active_tts_task = None
            if self._active_tts_cancel is tts_cancel_ev:
                self._active_tts_cancel = None
            with self._lock:
                self.session.end_speaking()
            self._emit_state("listening")

        if tts_cancel_ev.is_set():
            return {
                "action": "cancelled",
                "decision": decision.to_dict(),
                "reply": reply,
                "cancelled": True,
                "stage": "tts",
            }

        return self._finalize_turn(decision, reply)

    def _finalize_turn(self, decision: GateDecision, reply: str) -> dict[str, Any]:
        with self._lock:
            # Mutual farewell closes the follow-up window without chiming for more speech.
            end_of_conversation = is_farewell(decision.transcript) and is_farewell(reply)
            if end_of_conversation:
                self.session.gate.clear_followup_window()
            else:
                self.session.emit_chime("followup")

            self._turn_count += 1
            entry = {
                "turn": self._turn_count,
                "user": decision.transcript,
                "assistant": reply,
                "reason": decision.reason,
                "end_of_conversation": end_of_conversation,
            }
            self._history.append(entry)
            return {
                "action": "reply",
                "decision": decision.to_dict(),
                "reply": reply,
                "turn": entry["turn"],
                "end_of_conversation": end_of_conversation,
                "barge_in_count": self.session.snapshot()["barge_in_count"],
            }

    @staticmethod
    def default_duplex_mode(
        *,
        receipt_path: str | None = None,
        aec_available: bool = True,
    ) -> dict[str, Any]:
        """Resolve default full_duplex vs half_duplex mode from hardware certification."""
        from .duplex_policy import resolve_duplex_mode

        return resolve_duplex_mode(
            receipt_path=receipt_path,
            aec_available=aec_available,
        ).to_dict()

    @property
    def history(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._history)


__all__ = ["FullDuplexVoiceBridge"]
