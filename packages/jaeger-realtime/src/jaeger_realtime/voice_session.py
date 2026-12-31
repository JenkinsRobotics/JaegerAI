"""Shared voice session state machine: one active session across all doors."""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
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
    "wake", "composer", "mac_hotkey", "mac_menubar",
    "ios_action_button", "ios_siri", "ios_lock_widget",
})
VoiceState = Literal["off", "listening", "thinking", "speaking", "working"]
VALID_VOICE_STATES: frozenset[str] = frozenset({"off", "listening", "thinking", "speaking", "working"})
VoiceDuplexMode = Literal["full_duplex", "half_duplex"]


@dataclass(frozen=True, slots=True)
class VoiceSession:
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


class VoiceSessionStateMachine:
    """Thread-safe state machine for the single active Jaeger voice session."""

    def __init__(
        self,
        *,
        default_agent_id: str = "jaeger",
        on_change: Callable[[VoiceSession | None], None] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._default_agent_id = default_agent_id
        self._on_change = on_change
        self._clock = clock or time.time
        self._active: VoiceSession | None = None
        self._barge_in_count: int = 0

    @property
    def active(self) -> VoiceSession | None:
        with self._lock:
            return self._active

    @property
    def barge_in_count(self) -> int:
        with self._lock:
            return self._barge_in_count

    def _emit(self, snap: VoiceSession | None) -> None:
        if self._on_change is not None:
            self._on_change(snap)

    def open_or_join(
        self,
        *,
        door: VoiceDoor,
        session_id: str,
        generation: int = 0,
        duplex: VoiceDuplexMode = "half_duplex",
        agent_id: str | None = None,
    ) -> tuple[VoiceSession, bool]:
        """Open a new shared VoiceSession, or join the active one if already open.

        Returns (voice_session, joined_existing).
        """
        if door not in VALID_VOICE_DOORS:
            raise ValueError(f"Unsupported voice door: {door}")
        now = float(self._clock())
        with self._lock:
            if self._active is not None:
                doors = list(self._active.active_doors)
                if door not in doors:
                    doors.append(door)
                updated = VoiceSession(
                    voice_session_id=self._active.voice_session_id,
                    session_id=self._active.session_id,
                    generation=self._active.generation,
                    agent_id=self._active.agent_id,
                    teammate_id=self._active.teammate_id,
                    duplex=duplex,
                    state=self._active.state if self._active.state != "off" else "listening",
                    opened_by=self._active.opened_by,
                    active_doors=tuple(doors),
                    opened_at=self._active.opened_at,
                    updated_at=now,
                )
                self._active = updated
                snap = updated
                joined = True
            else:
                vsid = f"vs_{uuid.uuid4().hex[:12]}"
                created = VoiceSession(
                    voice_session_id=vsid,
                    session_id=session_id,
                    generation=int(generation),
                    agent_id=(agent_id or self._default_agent_id).strip() or self._default_agent_id,
                    teammate_id=None,
                    duplex=duplex,
                    state="listening",
                    opened_by=door,
                    active_doors=(door,),
                    opened_at=now,
                    updated_at=now,
                )
                self._active = created
                snap = created
                joined = False
        self._emit(snap)
        return snap, joined

    def address_teammate(self, voice_session_id: str, teammate_id: str) -> VoiceSession:
        """Bring a named Teammate into the active session while Lead keeps ownership."""
        tid = (teammate_id or "").strip()
        if not tid:
            raise ValueError("teammate_id is required")
        now = float(self._clock())
        with self._lock:
            if self._active is None or self._active.voice_session_id != voice_session_id:
                raise KeyError(f"Unknown active voice_session_id: {voice_session_id}")
            updated = VoiceSession(
                voice_session_id=self._active.voice_session_id,
                session_id=self._active.session_id,
                generation=self._active.generation,
                agent_id=self._active.agent_id,
                teammate_id=tid,
                duplex=self._active.duplex,
                state=self._active.state,
                opened_by=self._active.opened_by,
                active_doors=self._active.active_doors,
                opened_at=self._active.opened_at,
                updated_at=now,
            )
            self._active = updated
            snap = updated
        self._emit(snap)
        return snap

    def set_state(self, state: VoiceState) -> VoiceSession | None:
        if state not in VALID_VOICE_STATES:
            raise ValueError(f"Unsupported voice state: {state}")
        now = float(self._clock())
        with self._lock:
            if self._active is None:
                return None
            if self._active.state == state:
                return self._active
            updated = VoiceSession(
                voice_session_id=self._active.voice_session_id,
                session_id=self._active.session_id,
                generation=self._active.generation,
                agent_id=self._active.agent_id,
                teammate_id=self._active.teammate_id,
                duplex=self._active.duplex,
                state=state,
                opened_by=self._active.opened_by,
                active_doors=self._active.active_doors,
                opened_at=self._active.opened_at,
                updated_at=now,
            )
            self._active = updated
            snap = updated
        self._emit(snap)
        return snap

    def set_duplex(self, duplex: VoiceDuplexMode) -> VoiceSession | None:
        now = float(self._clock())
        with self._lock:
            if self._active is None or self._active.duplex == duplex:
                return self._active
            updated = VoiceSession(
                voice_session_id=self._active.voice_session_id,
                session_id=self._active.session_id,
                generation=self._active.generation,
                agent_id=self._active.agent_id,
                teammate_id=self._active.teammate_id,
                duplex=duplex,
                state=self._active.state,
                opened_by=self._active.opened_by,
                active_doors=self._active.active_doors,
                opened_at=self._active.opened_at,
                updated_at=now,
            )
            self._active = updated
            snap = updated
        self._emit(snap)
        return snap

    def barge_in(self) -> VoiceSession | None:
        """Stop active speech and return the session immediately to listening."""
        now = float(self._clock())
        with self._lock:
            if self._active is None:
                return None
            self._barge_in_count += 1
            updated = VoiceSession(
                voice_session_id=self._active.voice_session_id,
                session_id=self._active.session_id,
                generation=self._active.generation,
                agent_id=self._active.agent_id,
                teammate_id=self._active.teammate_id,
                duplex=self._active.duplex,
                state="listening",
                opened_by=self._active.opened_by,
                active_doors=self._active.active_doors,
                opened_at=self._active.opened_at,
                updated_at=now,
            )
            self._active = updated
            snap = updated
        self._emit(snap)
        return snap

    def validate_write_fence(self, *, session_id: str, generation: int) -> tuple[bool, str]:
        """Verify that a transcript write matches the active session_id and generation."""
        with self._lock:
            if self._active is None:
                return False, "no_active_voice_session"
            if self._active.session_id != session_id:
                return False, "session_id_mismatch"
            if int(generation) != int(self._active.generation):
                return False, "stale_generation"
            return True, "ok"

    def close(self, voice_session_id: str | None = None) -> bool:
        with self._lock:
            if self._active is None:
                return False
            if voice_session_id is not None and self._active.voice_session_id != voice_session_id:
                return False
            self._active = None
        self._emit(None)
        return True

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            if self._active is None:
                return {
                    "active": False,
                    "state": "off",
                    "barge_in_count": self._barge_in_count,
                    "session": None,
                }
            return {
                "active": True,
                "state": self._active.state,
                "barge_in_count": self._barge_in_count,
                "session": self._active.to_dict(),
            }


__all__ = ["VoiceSessionStateMachine"]
