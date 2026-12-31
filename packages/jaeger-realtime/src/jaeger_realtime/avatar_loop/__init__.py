"""Avatar Home fast local MLX/oMLX voice, viseme, cue, and dispatcher handoff loop."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from .handoff import (
    AvatarHandoffTracker,
    AvatarLoopState,
    EventSinkFn,
    HandoffSubmission,
    SubmitRunFn,
)
from .streaming_stt import AvatarStreamingStt, AvatarSttPartial, SttBackendKind
from .tts_visemes import (
    KOKORO_FRAME_MS,
    KOKORO_MLX_MODEL_ID,
    KOKORO_SAMPLE_RATE,
    AvatarTtsVisemeSynthesizer,
    SynthesizedVisemeChunk,
    VisemeFrame,
    visemes_from_pcm16_wlipsync,
    visemes_from_pred_dur,
)
from .turn_model import AvatarTurnDecision, AvatarTurnModel, infer_model_license
from .vad import (
    AvatarVadSegmenter,
    SmartTurnHook,
    VadFrameResult,
    default_smart_turn_hook,
    pcm16_rms,
)


class AvatarLoopRuntime:
    """Coordinates local VAD, streaming STT, oMLX turn planning, Kokoro visemes, and handoff."""

    def __init__(
        self,
        *,
        loop_id: str,
        session_id: str,
        character_id: str = "ares",
        voice_session_id: str | None = None,
        duplex: str = "half_duplex",
        vad: AvatarVadSegmenter | None = None,
        stt: AvatarStreamingStt | None = None,
        turn_model: AvatarTurnModel | None = None,
        tts: AvatarTtsVisemeSynthesizer | None = None,
        handoff: AvatarHandoffTracker | None = None,
        on_event: EventSinkFn | None = None,
    ) -> None:
        self.loop_id = loop_id
        self.session_id = session_id
        self.character_id = character_id
        self.voice_session_id = voice_session_id
        self.duplex = duplex
        self.vad = vad or AvatarVadSegmenter()
        self.stt = stt or AvatarStreamingStt()
        self.turn_model = turn_model or AvatarTurnModel()
        self.tts = tts or AvatarTtsVisemeSynthesizer()
        self._on_event = on_event
        self.handoff = handoff or AvatarHandoffTracker(on_event=self._emit)
        self._lock = threading.RLock()
        self._state: AvatarLoopState = "listening"
        self._history: list[dict[str, str]] = []
        self._emit("avatar.loop.state", {"state": self._state, "loop_id": self.loop_id})

    @property
    def state(self) -> AvatarLoopState:
        with self._lock:
            return self._state

    def _emit(self, event_type: str, payload: dict[str, Any]) -> None:
        if self._on_event is not None:
            self._on_event(event_type, payload)

    def set_state(self, state: AvatarLoopState) -> AvatarLoopState:
        with self._lock:
            if self._state == state:
                return self._state
            self._state = state
        self._emit("avatar.loop.state", {"state": state, "loop_id": self.loop_id})
        return state

    def set_character(self, character_id: str) -> str:
        clean = (character_id or "").strip() or "ares"
        with self._lock:
            self.character_id = clean
        self._emit("avatar.cue", {"emotion": "attentive", "gaze": "user", "backchannel": None})
        return clean

    def handle_work_event(self, event_type: str, payload: dict[str, Any]) -> AvatarLoopState:
        next_state, _handoff = self.handoff.handle_work_event(
            event_type, payload, base_state=self.state,
        )
        return self.set_state(next_state)

    def run_text_turn(
        self,
        transcript: str,
        *,
        on_audio_chunk: Callable[[SynthesizedVisemeChunk], None] | None = None,
    ) -> AvatarTurnDecision:
        """Execute turn planning, optional dispatcher handoff, and TTS+viseme streaming."""
        self._emit("avatar.transcript", {"role": "user", "text": transcript, "final": True})
        self.set_state("thinking")
        decision = self.turn_model.plan_turn(
            transcript,
            history=self._history,
            active_work=self.handoff.has_active_work,
        )
        self._emit("avatar.cue", decision.to_cue_event())
        if decision.should_handoff and decision.handoff_task and self.handoff._submit_run_fn is not None:
            self.handoff.submit_task(session_id=self.session_id, prompt=decision.handoff_task)
        if decision.reply_text:
            self.set_state("speaking")
            self._emit("avatar.transcript", {"role": "assistant", "text": decision.reply_text, "final": True})
            for chunk in self.tts.synthesize_chunks(decision.reply_text):
                for vf in chunk.visemes:
                    self._emit("avatar.viseme", vf.to_event())
                if on_audio_chunk is not None:
                    on_audio_chunk(chunk)
        self._history.append({"role": "user", "content": transcript})
        if decision.reply_text:
            self._history.append({"role": "assistant", "content": decision.reply_text})
        self.set_state("working" if self.handoff.has_active_work else "listening")
        return decision

    def stop(self) -> None:
        self.vad.reset()
        self.stt.reset()
        self.set_state("off")


__all__ = [
    "KOKORO_FRAME_MS",
    "KOKORO_MLX_MODEL_ID",
    "KOKORO_SAMPLE_RATE",
    "AvatarHandoffTracker",
    "AvatarLoopRuntime",
    "AvatarLoopState",
    "AvatarStreamingStt",
    "AvatarSttPartial",
    "AvatarTtsVisemeSynthesizer",
    "AvatarTurnDecision",
    "AvatarTurnModel",
    "AvatarVadSegmenter",
    "EventSinkFn",
    "HandoffSubmission",
    "SmartTurnHook",
    "SttBackendKind",
    "SubmitRunFn",
    "SynthesizedVisemeChunk",
    "VadFrameResult",
    "VisemeFrame",
    "default_smart_turn_hook",
    "infer_model_license",
    "pcm16_rms",
    "visemes_from_pcm16_wlipsync",
    "visemes_from_pred_dur",
]
