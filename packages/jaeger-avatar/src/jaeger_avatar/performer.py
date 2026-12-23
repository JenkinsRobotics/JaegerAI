"""Fail-closed Virtual Performer controller, signal provenance & JaegerAvatar safety gate.

Provides three operating modes for JaegerAI's virtual host / VTuber workflows:
- ``human_pilot``: Owner drives avatar; AI speech output is suppressed.
- ``ai_pilot``: Approval-gated AI assistant schedules speech and expression cues.
- ``co_pilot``: Shared performance with instant human override latch.

Safety invariants:
1. ``override()`` atomically increments ``generation``, latches ``muted = True``,
   clears queued cues, pending proposals, and active expression tracks.
2. Resuming AI performance requires explicit ``human_confirmed=True``.
3. Any proposal or playback command carrying a stale generation is rejected
   with ``StaleGenerationError`` (HTTP 409).
4. In batched control updates (e.g. ``JaegerAvatar`` control-link), ``stop``
   ALWAYS wins over a co-arriving ``speak`` command.
5. Every motion/tracking channel explicitly declares its ``SignalSource``
   (``measured`` | ``inferred`` | ``animated``) and numeric confidence so
   webcam estimation is never presented as full-body measured mocap.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any, Literal

logger = logging.getLogger(__name__)

PerformerMode = Literal["human_pilot", "ai_pilot", "co_pilot"]
SignalSource = Literal["measured", "inferred", "animated"]
TrackingChannel = Literal["face", "eyes", "head", "hands", "body", "voice"]

VALID_MODES: frozenset[str] = frozenset({"human_pilot", "ai_pilot", "co_pilot"})
VALID_SIGNAL_SOURCES: frozenset[str] = frozenset({"measured", "inferred", "animated"})
VALID_TRACKING_CHANNELS: frozenset[str] = frozenset({"face", "eyes", "head", "hands", "body", "voice"})
MAX_CUE_TEXT = 9000


class StaleGenerationError(RuntimeError):
    """Raised when a speech proposal or control command references an invalidated generation."""

    def __init__(self, expected: int, actual: int, message: str = "") -> None:
        self.expected_generation = expected
        self.actual_generation = actual
        super().__init__(
            message or f"Stale performer generation {actual}; current generation is {expected}"
        )


def _clean_text(value: Any, limit: int = MAX_CUE_TEXT) -> str:
    if not isinstance(value, str):
        raise TypeError(f"expected nonempty text <= {limit} characters")
    cleaned = re.sub(r"[\x00-\x1f\x7f]+", " ", value).strip()
    if not 0 < len(cleaned) <= limit:
        raise ValueError(f"expected nonempty text <= {limit} characters")
    return cleaned


@dataclass(frozen=True, slots=True)
class SignalProvenance:
    """Truthful provenance & confidence tag for a single tracking/animation channel."""

    channel: TrackingChannel
    source: SignalSource
    confidence: float
    device: str = ""
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class VirtualPerformer:
    """Thread-safe, generation-fenced performer controller for Human/AI/Co-Pilot avatars."""

    def __init__(
        self,
        *,
        mode: PerformerMode = "co_pilot",
        session_id: str = "default",
    ) -> None:
        if mode not in VALID_MODES:
            raise ValueError(f"unsupported performer mode: {mode}")
        self._lock = threading.RLock()
        self.mode: PerformerMode = mode
        self.session_id: str = str(session_id or "default")
        self.generation: int = 0
        self.muted: bool = False
        self._next_cue_id: int = 0
        self._next_proposal_id: int = 0
        self._queue: list[dict[str, Any]] = []
        self._proposals: dict[int, dict[str, Any]] = {}
        self._active_expression_track: dict[str, Any] | None = None
        self._signals: dict[str, SignalProvenance] = {
            "face": SignalProvenance("face", "animated", 1.0, "idle_rig", time.time()),
            "eyes": SignalProvenance("eyes", "animated", 1.0, "idle_rig", time.time()),
            "head": SignalProvenance("head", "animated", 1.0, "idle_rig", time.time()),
            "hands": SignalProvenance("hands", "animated", 0.0, "none", time.time()),
            "body": SignalProvenance("body", "animated", 0.0, "none", time.time()),
            "voice": SignalProvenance("voice", "animated", 0.0, "none", time.time()),
        }

    def state(self) -> dict[str, Any]:
        with self._lock:
            return {
                "mode": self.mode,
                "session_id": self.session_id,
                "generation": self.generation,
                "muted": self.muted,
                "human_control": self.muted or self.mode == "human_pilot",
                "queued_count": len(self._queue),
                "pending_proposals": len(self._proposals),
                "has_active_expression_track": self._active_expression_track is not None,
                "tracking_signals": {k: v.to_dict() for k, v in self._signals.items()},
            }

    def set_mode(self, mode: str) -> dict[str, Any]:
        clean = str(mode or "").strip().lower()
        if clean not in VALID_MODES:
            raise ValueError(f"mode must be one of {sorted(VALID_MODES)}")
        with self._lock:
            self.mode = clean  # type: ignore[assignment]
            if self.mode == "human_pilot":
                # Switching to human_pilot immediately clears AI speech queue & advances generation.
                self.generation += 1
                self._queue.clear()
                self._proposals.clear()
                self._active_expression_track = None
            return self.state()

    def update_tracking_signal(
        self,
        channel: str,
        *,
        source: str,
        confidence: float,
        device: str = "",
    ) -> dict[str, Any]:
        ch = str(channel or "").strip().lower()
        src = str(source or "").strip().lower()
        if ch not in VALID_TRACKING_CHANNELS:
            raise ValueError(f"channel must be one of {sorted(VALID_TRACKING_CHANNELS)}")
        if src not in VALID_SIGNAL_SOURCES:
            raise ValueError(f"source must be one of {sorted(VALID_SIGNAL_SOURCES)}")
        conf = max(0.0, min(1.0, float(confidence)))
        with self._lock:
            sig = SignalProvenance(
                channel=ch,  # type: ignore[arg-type]
                source=src,  # type: ignore[arg-type]
                confidence=round(conf, 4),
                device=str(device or "")[:80],
                updated_at=time.time(),
            )
            self._signals[ch] = sig
            return sig.to_dict()

    def override(self, *, reason: str = "human_override") -> dict[str, Any]:
        """Instant fail-closed human override: advance generation, latch mute, flush all AI state."""
        with self._lock:
            self.generation += 1
            self.muted = True
            cleared_queue = len(self._queue)
            cleared_proposals = len(self._proposals)
            self._queue.clear()
            self._proposals.clear()
            self._active_expression_track = None
            return {
                "type": "stop",
                "generation": self.generation,
                "muted": True,
                "clear_audio": True,
                "clear_expression_track": True,
                "human_control": True,
                "cleared_queue": cleared_queue,
                "cleared_proposals": cleared_proposals,
                "reason": str(reason or "human_override")[:80],
            }

    def resume(self, *, human_confirmed: bool = False) -> dict[str, Any]:
        """Release human-override mute latch ONLY with explicit human confirmation."""
        if human_confirmed is not True:
            raise PermissionError("resume requires human_confirmed=True")
        with self._lock:
            self.muted = False
            return {
                "type": "ready",
                "generation": self.generation,
                "muted": False,
                "mode": self.mode,
            }

    def bind_session(self, session_id: str) -> dict[str, Any]:
        """Bind a new session ID; unexpected session changes fail closed by latching mute."""
        new_sid = str(session_id or "").strip()
        if not new_sid:
            raise ValueError("session_id must be nonempty")
        with self._lock:
            if new_sid != self.session_id:
                self.session_id = new_sid
                self.generation += 1
                self.muted = True
                self._queue.clear()
                self._proposals.clear()
                self._active_expression_track = None
            return self.state()

    def propose_speech(
        self,
        text: str,
        *,
        started_generation: int,
        expression: str = "neutral",
        gesture: str = "none",
        source: str = "ai_proposal",
    ) -> dict[str, Any]:
        """Stage an AI-generated speech proposal gated on generation and explicit approval."""
        cleaned = _clean_text(text)
        with self._lock:
            if int(started_generation) != self.generation:
                raise StaleGenerationError(self.generation, int(started_generation))
            if self.muted or self.mode == "human_pilot":
                return {
                    "type": "muted",
                    "generation": self.generation,
                    "human_control": True,
                }
            self._next_proposal_id += 1
            pid = self._next_proposal_id
            proposal = {
                "type": "proposal",
                "proposal_id": pid,
                "generation": self.generation,
                "text": cleaned,
                "expression": str(expression or "neutral")[:40],
                "gesture": str(gesture or "none")[:40],
                "source": str(source or "ai_proposal")[:40],
                "requires_approval": True,
                "created_at": time.time(),
            }
            self._proposals[pid] = proposal
            return dict(proposal)

    def approve_proposal(
        self,
        proposal_id: int,
        *,
        expected_generation: int | None = None,
    ) -> dict[str, Any]:
        """Approve a staged AI proposal and move it onto the live playback queue."""
        with self._lock:
            if expected_generation is not None and int(expected_generation) != self.generation:
                raise StaleGenerationError(self.generation, int(expected_generation))
            if self.muted or self.mode == "human_pilot":
                return {"type": "muted", "generation": self.generation, "human_control": True}
            proposal = self._proposals.pop(int(proposal_id), None)
            if proposal is None:
                raise KeyError(f"proposal {proposal_id} not found or invalidated")
            if int(proposal["generation"]) != self.generation:
                raise StaleGenerationError(self.generation, int(proposal["generation"]))
            return self.enqueue_speech(
                proposal["text"],
                expected_generation=self.generation,
                expression=proposal["expression"],
                gesture=proposal["gesture"],
                approved=True,
            )

    def enqueue_speech(
        self,
        text: str,
        *,
        expected_generation: int | None = None,
        expression: str = "neutral",
        gesture: str = "none",
        approved: bool = True,
    ) -> dict[str, Any]:
        """Queue an approved speech cue if unmuted and matching the active generation."""
        if approved is not True:
            raise PermissionError("enqueue_speech requires approved=True; use propose_speech for unapproved AI output")
        cleaned = _clean_text(text)
        with self._lock:
            if expected_generation is not None and int(expected_generation) != self.generation:
                raise StaleGenerationError(self.generation, int(expected_generation))
            if self.muted or self.mode == "human_pilot":
                return {"type": "muted", "generation": self.generation, "human_control": True}
            self._next_cue_id += 1
            item = {
                "type": "speak",
                "id": self._next_cue_id,
                "generation": self.generation,
                "text": cleaned,
                "expression": str(expression or "neutral")[:40],
                "gesture": str(gesture or "none")[:40],
            }
            self._queue.append(item)
            return {"type": "queued", "id": item["id"], "generation": self.generation}

    def next_cue(self) -> dict[str, Any]:
        """Pop the next approved cue, or return muted/idle."""
        with self._lock:
            if self.muted or self.mode == "human_pilot":
                return {"type": "muted", "generation": self.generation}
            if not self._queue:
                return {"type": "idle", "generation": self.generation}
            return dict(self._queue.pop(0))

    def attach_expression_track(self, track: Mapping[str, Any]) -> dict[str, Any]:
        """Bind a generation-tagged expression track; rejects stale generations or muted state."""
        gen = int(track.get("generation", -1))
        with self._lock:
            if gen != self.generation:
                raise StaleGenerationError(self.generation, gen)
            if self.muted or self.mode == "human_pilot":
                return {"type": "muted", "generation": self.generation}
            self._active_expression_track = dict(track)
            return {
                "type": "expression_attached",
                "generation": self.generation,
                "cue_id": track.get("cue_id"),
                "frame_count": len(track.get("frames") or []),
            }

    def plan_episode(self, title: str, script: str) -> dict[str, Any]:
        """Split owner-supplied script into ordered scene cues tagged with current generation."""
        clean_title = _clean_text(title, limit=80)
        clean_script = _clean_text(script)
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", clean_script) if s.strip()]
        with self._lock:
            scenes = [
                {
                    "index": idx,
                    "narration": sentence,
                    "expression": "neutral",
                    "gesture": "none",
                    "source": "provided_script",
                }
                for idx, sentence in enumerate(sentences)
            ]
            return {
                "type": "episode_plan",
                "title": clean_title,
                "scenes": scenes,
                "requires_approval": True,
                "generation": self.generation,
            }

    def apply_batch(self, commands: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """Process a batch of control commands atomically; ``stop``/``override`` ALWAYS wins."""
        with self._lock:
            has_stop = any(
                str(cmd.get("op") or cmd.get("type") or "").strip().lower() in {"stop", "override"}
                for cmd in commands
                if isinstance(cmd, Mapping)
            )
            if has_stop:
                stop_res = self.override(reason="batch_stop_wins")
                return {
                    "stop_won": True,
                    "discarded_count": max(0, len(commands) - 1),
                    "result": stop_res,
                }
            results: list[dict[str, Any]] = []
            for cmd in commands:
                if not isinstance(cmd, Mapping):
                    continue
                op = str(cmd.get("op") or cmd.get("type") or "").strip().lower()
                if op == "speak":
                    results.append(
                        self.enqueue_speech(
                            str(cmd.get("text") or ""),
                            expected_generation=cmd.get("generation"),
                            expression=str(cmd.get("expression") or "neutral"),
                            gesture=str(cmd.get("gesture") or "none"),
                            approved=bool(cmd.get("approved", True)),
                        )
                    )
                elif op == "resume":
                    results.append(self.resume(human_confirmed=bool(cmd.get("human_confirmed"))))
            return {"stop_won": False, "results": results, "generation": self.generation}


class SafeAvatarGate:
    """Safety gate wrapping ``AvatarLink`` so sibling JaegerAvatar honors the override latch.

    Directly resolves the ``JaegerAvatar`` control-link race where a ``stop`` and
    ``speak`` arriving in the same update would resume playback.
    """

    def __init__(self, link: Any, performer: VirtualPerformer) -> None:
        self.link = link
        self.performer = performer

    def _best_effort_link_stop(self) -> None:
        if self.link is None:
            return
        try:
            self.link.stop()
        except (OSError, RuntimeError, ValueError) as exc:
            logger.debug("SafeAvatarGate link.stop() failed: %s", exc)

    def stop(self, *, reason: str = "human_override") -> dict[str, Any]:
        res = self.performer.override(reason=reason)
        self._best_effort_link_stop()
        return res

    def resume(self, *, human_confirmed: bool = False) -> dict[str, Any]:
        return self.performer.resume(human_confirmed=human_confirmed)

    def send_command(
        self,
        op: str,
        value: Any = None,
        *,
        expected_generation: int | None = None,
        session_id: str | None = None,
        ttl_ms: int = 5000,
    ) -> dict[str, Any]:
        clean_op = str(op or "").strip().lower()
        if clean_op in {"stop", "override"}:
            return self.stop(reason="gate_stop")
        if session_id is not None and str(session_id) != self.performer.session_id:
            self.performer.bind_session(str(session_id))
            self._best_effort_link_stop()
            return {
                "accepted": False,
                "reason": "session_changed_muted",
                "generation": self.performer.generation,
                "muted": True,
            }
        if expected_generation is not None and int(expected_generation) != self.performer.generation:
            raise StaleGenerationError(self.performer.generation, int(expected_generation))
        if self.performer.muted or self.performer.mode == "human_pilot":
            return {
                "accepted": False,
                "reason": "human_override_muted",
                "generation": self.performer.generation,
                "muted": True,
            }
        forwarded = None
        if self.link is not None:
            forwarded = self.link.command(clean_op, value, ttl_ms=ttl_ms)
        return {
            "accepted": True,
            "op": clean_op,
            "generation": self.performer.generation,
            "forwarded": forwarded,
        }

    def apply_state_update(self, commands: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """Apply a batched JaegerAvatar state update where any stop/override cancels all speech."""
        outcome = self.performer.apply_batch(commands)
        if outcome["stop_won"]:
            self._best_effort_link_stop()
        return outcome


__all__ = [
    "MAX_CUE_TEXT",
    "VALID_MODES",
    "VALID_SIGNAL_SOURCES",
    "VALID_TRACKING_CHANNELS",
    "PerformerMode",
    "SafeAvatarGate",
    "SignalProvenance",
    "SignalSource",
    "StaleGenerationError",
    "TrackingChannel",
    "VirtualPerformer",
]
