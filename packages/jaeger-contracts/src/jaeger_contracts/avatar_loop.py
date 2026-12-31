"""Shared Avatar Home fast-loop contracts across Gateway, Realtime, and Nexus."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal

AvatarLoopState = Literal["off", "listening", "thinking", "speaking", "working"]

VALID_AVATAR_LOOP_STATES: frozenset[str] = frozenset({
    "off",
    "listening",
    "thinking",
    "speaking",
    "working",
})

AvatarDuplexMode = Literal["full_duplex", "half_duplex"]
AvatarTranscriptRole = Literal["user", "assistant", "system"]


@dataclass(frozen=True, slots=True)
class AvatarLoopStartRequest:
    """Payload for POST /v1/avatar/loop/start."""

    character_id: str = "ares"
    voice_session_id: str | None = None
    session_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class AvatarLoopStartResponse:
    """Response returned by POST /v1/avatar/loop/start."""

    loop_id: str
    character_id: str
    session_id: str
    duplex: AvatarDuplexMode = "half_duplex"
    voice_session_id: str | None = None
    state: AvatarLoopState = "listening"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class AvatarLoopStateEvent:
    """SSE event: avatar.loop.state."""

    state: AvatarLoopState
    loop_id: str = ""
    event_type: Literal["avatar.loop.state"] = "avatar.loop.state"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class AvatarVisemeEvent:
    """SSE event: avatar.viseme (40 Hz / 25 ms lip-sync cue ahead of audio)."""

    t_ms: float
    viseme: str
    weight: float = 1.0
    event_type: Literal["avatar.viseme"] = "avatar.viseme"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class AvatarCueEvent:
    """SSE event: avatar.cue (non-verbal emotion, gaze, or backchannel)."""

    emotion: str | None = None
    gaze: str | None = None
    backchannel: str | None = None
    event_type: Literal["avatar.cue"] = "avatar.cue"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class AvatarTranscriptEvent:
    """SSE event: avatar.transcript (streaming partial or final utterance)."""

    role: AvatarTranscriptRole = "user"
    text: str = ""
    final: bool = False
    event_type: Literal["avatar.transcript"] = "avatar.transcript"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class AvatarHandoffEvent:
    """SSE event: avatar.handoff (task delegated to Gateway runs/dispatcher)."""

    run_id: str
    status: str
    assignment_id: str | None = None
    detail: str = ""
    event_type: Literal["avatar.handoff"] = "avatar.handoff"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


__all__ = [
    "VALID_AVATAR_LOOP_STATES",
    "AvatarCueEvent",
    "AvatarDuplexMode",
    "AvatarHandoffEvent",
    "AvatarLoopStartRequest",
    "AvatarLoopStartResponse",
    "AvatarLoopState",
    "AvatarLoopStateEvent",
    "AvatarTranscriptEvent",
    "AvatarTranscriptRole",
    "AvatarVisemeEvent",
]
