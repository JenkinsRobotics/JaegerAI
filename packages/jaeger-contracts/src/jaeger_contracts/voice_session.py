"""Shared voice session contracts used across Gateway, Realtime, Nexus, macOS, and iOS doors."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

VoiceDoor = Literal[
    "wake",
    "composer",
    "mac_hotkey",
    "mac_menubar",
    "ios_action_button",
    "ios_siri",
    "ios_lock_widget",
]

VALID_VOICE_DOORS: frozenset[str] = frozenset({
    "wake",
    "composer",
    "mac_hotkey",
    "mac_menubar",
    "ios_action_button",
    "ios_siri",
    "ios_lock_widget",
})

VoiceState = Literal["off", "listening", "thinking", "speaking", "working"]

VALID_VOICE_STATES: frozenset[str] = frozenset({
    "off",
    "listening",
    "thinking",
    "speaking",
    "working",
})

VoiceDuplexMode = Literal["full_duplex", "half_duplex"]


@dataclass(frozen=True, slots=True)
class VoiceSession:
    """Canonical representation of the single active voice session shared by all doors."""

    voice_session_id: str
    session_id: str
    generation: int = 0
    agent_id: str = "jaeger"
    teammate_id: str | None = None
    duplex: VoiceDuplexMode = "half_duplex"
    state: VoiceState = "listening"
    opened_by: VoiceDoor = "composer"
    active_doors: tuple[VoiceDoor, ...] = field(default_factory=tuple)
    opened_at: float = 0.0
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["active_doors"] = list(self.active_doors)
        return payload


__all__ = [
    "VALID_VOICE_DOORS",
    "VALID_VOICE_STATES",
    "VoiceDoor",
    "VoiceDuplexMode",
    "VoiceSession",
    "VoiceState",
]
