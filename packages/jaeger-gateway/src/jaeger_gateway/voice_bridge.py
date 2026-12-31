"""Gateway adapter wiring FullDuplexVoiceBridge into /api/audio/* HTTP and WebSocket routes."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from aiohttp import web
from jaeger_realtime.voice_loop import FullDuplexVoiceBridge

AsyncVoiceResponder = Callable[[str], Awaitable[str] | AsyncIterator[str]]


class GatewayVoiceBridgeSession:
    """Per-session coordinator around FullDuplexVoiceBridge with async LLM/TTS cancellation."""

    def __init__(self, session_id: str, *, use_llm_gate: bool = False) -> None:
        self.session_id = session_id
        self.bridge = FullDuplexVoiceBridge(
            responder=lambda _text: "",
            use_llm_gate=use_llm_gate,
        )
        self._ext_tts_task: asyncio.Task[Any] | None = None
        self._ext_tts_cancel: threading.Event | None = None
        self._ext_utterance_task: asyncio.Task[Any] | None = None

    @property
    def has_active_turn(self) -> bool:
        ext_tts = self._ext_tts_task is not None and not self._ext_tts_task.done()
        ext_utt = self._ext_utterance_task is not None and not self._ext_utterance_task.done()
        return self.bridge.has_active_turn or ext_tts or ext_utt

    def record_assistant_speech(self, text: str) -> None:
        if text.strip():
            self.bridge.session.record_assistant_speech(text)

    def register_tts(self, task: asyncio.Task[Any], cancel_ev: threading.Event, text: str = "") -> None:
        if text.strip():
            self.bridge.session.record_assistant_speech(text)
        self.bridge.session.begin_speaking()
        self._ext_tts_task = task
        self._ext_tts_cancel = cancel_ev

    def clear_tts(self, task: asyncio.Task[Any], cancel_ev: threading.Event) -> None:
        if self._ext_tts_task is task:
            self._ext_tts_task = None
        if self._ext_tts_cancel is cancel_ev:
            self._ext_tts_cancel = None
        if self.bridge.is_speaking:
            self.bridge.session.end_speaking()

    def register_utterance(self, task: asyncio.Task[Any]) -> None:
        self._ext_utterance_task = task

    def clear_utterance(self, task: asyncio.Task[Any]) -> None:
        if self._ext_utterance_task is task:
            self._ext_utterance_task = None

    async def cancel_active(self, reason: str = "barge_in") -> dict[str, Any]:
        """Cancel any in-flight LLM stream and/or TTS synthesis task on this session."""
        bridge_res = await self.bridge.cancel_active(reason)

        ext_tts_cancel = self._ext_tts_cancel
        ext_tts_task = self._ext_tts_task
        ext_utt_task = self._ext_utterance_task
        self._ext_tts_cancel = None
        self._ext_tts_task = None
        self._ext_utterance_task = None

        tts_cancelled = bool(bridge_res["tts_cancelled"])
        llm_cancelled = bool(bridge_res["llm_cancelled"])

        if ext_tts_cancel is not None:
            ext_tts_cancel.set()
            tts_cancelled = True

        if ext_tts_task is not None and not ext_tts_task.done():
            ext_tts_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await ext_tts_task
            tts_cancelled = True

        if ext_utt_task is not None and not ext_utt_task.done():
            ext_utt_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await ext_utt_task
            llm_cancelled = True

        if self.bridge.is_speaking:
            self.bridge.session.end_speaking()

        return {
            "cancelled": bool(bridge_res["cancelled"]) or tts_cancelled or llm_cancelled,
            "llm_cancelled": llm_cancelled,
            "tts_cancelled": tts_cancelled,
            "barge_in_count": self.bridge.session.snapshot()["barge_in_count"],
        }

    async def maybe_barge_in_from_transcript(self, text: str) -> bool:
        """If speaking or mid-turn and transcript is non-echo user speech, cancel active turn."""
        if not text.strip():
            return False
        if not (self.bridge.is_speaking or self.has_active_turn):
            return False
        decision = self.bridge.session.on_heard_transcript(text, in_active_dialog=True)
        if decision.action != "reply":
            return False
        await self.cancel_active(decision.transcript)
        return True

    def snapshot(self) -> dict[str, Any]:
        snap = self.bridge.session.snapshot()
        return {
            "session_id": self.session_id,
            "speaking": bool(self.bridge.is_speaking),
            "has_active_turn": self.has_active_turn,
            "barge_in_count": int(snap["barge_in_count"]),
            "turn_count": len(self.bridge.history),
        }


class VoiceBridgeRegistry:
    """App-scoped registry of GatewayVoiceBridgeSession instances."""

    def __init__(self, *, max_sessions: int = 64) -> None:
        self._sessions: dict[str, GatewayVoiceBridgeSession] = {}
        self._max_sessions = max(1, int(max_sessions))

    def get_or_create(self, session_id: str = "default") -> GatewayVoiceBridgeSession:
        key = str(session_id or "default").strip() or "default"
        existing = self._sessions.get(key)
        if existing is not None:
            return existing
        if len(self._sessions) >= self._max_sessions:
            oldest = next(iter(self._sessions))
            self._sessions.pop(oldest, None)
        session = GatewayVoiceBridgeSession(key)
        self._sessions[key] = session
        return session

    def count(self) -> int:
        return len(self._sessions)

    def snapshot(self) -> dict[str, Any]:
        return {
            "enabled": True,
            "engine": "FullDuplexVoiceBridge",
            "sessions": len(self._sessions),
        }


VOICE_BRIDGE_REGISTRY_KEY: web.AppKey[VoiceBridgeRegistry] = web.AppKey(
    "voice_bridge_registry", VoiceBridgeRegistry,
)
VOICE_BRIDGE_RESPONDER_KEY: web.AppKey[Any] = web.AppKey(
    "voice_bridge_responder", object,
)


logger = logging.getLogger(__name__)

_RUNTIME_RESPOND_TIMEOUT_S = 180.0


def _phone_runtime(app: web.Application) -> Any | None:
    """Return the gateway runtime stored on the app, if the server installed one."""
    from .compat.hermes.phone_ws_rpc_dispatch import PHONE_RUNTIME_KEY

    return app.get(PHONE_RUNTIME_KEY)


def make_runtime_voice_responder(app: web.Application, session_id: str = "default") -> AsyncVoiceResponder:
    """Default production responder: run the utterance through the runtime's chat coordinator."""

    async def _respond(prompt: str) -> str:
        runtime = _phone_runtime(app)
        coordinator = getattr(runtime, "coordinator", None) if runtime is not None else None
        if coordinator is None:
            raise RuntimeError("Voice bridge responder is not configured.")
        submit = getattr(coordinator, "submit", None)
        if submit is None:
            raise RuntimeError("Voice bridge responder is not configured.")
        from .voice_routing import (
            parse_spoken_teammate_directive,
            resolve_voice_target_session,
        )
        from .voice_session_hub import VOICE_SESSION_HUB_KEY

        hub = app.get(VOICE_SESSION_HUB_KEY)
        teammate_id, cleaned_prompt = parse_spoken_teammate_directive(prompt)
        if teammate_id and hub is not None and hub.active_session is not None:
            hub.address_teammate(hub.active_session.voice_session_id, teammate_id)
        store = getattr(runtime, "store", None)
        if store is not None:
            target_sid, _gen = resolve_voice_target_session(
                store=store,
                requested_session_id=None if session_id in ("", "default") else session_id,
            )
            sid = target_sid
        else:
            sid = f"voice-bridge:{str(session_id or 'default').strip() or 'default'}"
        _rid, fut = submit(sid, cleaned_prompt or prompt, voice_mode=True)
        try:
            outcome = await asyncio.to_thread(fut.result, _RUNTIME_RESPOND_TIMEOUT_S)
        except asyncio.CancelledError:
            cancel = getattr(coordinator, "cancel_active", None)
            if callable(cancel):
                try:
                    await asyncio.to_thread(cancel, sid, reason="voice barge-in")
                except (OSError, RuntimeError, ValueError) as exc:
                    logger.debug("voice bridge coordinator cancel failed: %s", exc)
            raise
        if isinstance(outcome, dict):
            return str(outcome.get("content") or outcome.get("text") or "")
        return str(outcome or "")

    return _respond


def resolve_voice_bridge_responder(app: web.Application, session_id: str = "default") -> AsyncVoiceResponder:
    """Explicit VOICE_BRIDGE_RESPONDER_KEY wins; otherwise use the runtime chat coordinator."""
    override = app.get(VOICE_BRIDGE_RESPONDER_KEY)
    if callable(override):
        return override
    return make_runtime_voice_responder(app, session_id)


def ensure_voice_bridge_registry(app: web.Application) -> VoiceBridgeRegistry:
    """Attach a VoiceBridgeRegistry to the aiohttp app if not already present."""
    registry = app.get(VOICE_BRIDGE_REGISTRY_KEY)
    if registry is None:
        registry = VoiceBridgeRegistry()
        app[VOICE_BRIDGE_REGISTRY_KEY] = registry
    return registry


__all__ = [
    "VOICE_BRIDGE_REGISTRY_KEY",
    "VOICE_BRIDGE_RESPONDER_KEY",
    "AsyncVoiceResponder",
    "GatewayVoiceBridgeSession",
    "VoiceBridgeRegistry",
    "ensure_voice_bridge_registry",
    "make_runtime_voice_responder",
    "resolve_voice_bridge_responder",
]
