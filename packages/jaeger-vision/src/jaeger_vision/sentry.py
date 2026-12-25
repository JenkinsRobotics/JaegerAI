"""Presence-driven stranger enrollment prompts and opt-in Sentry / away-mode alerts.

Clean-room pattern inspired by reachy-companion's stranger greeting & vigilante motion alerts,
integrated strictly with JaegerAI's privacy_off and E-Stop fail-closed invariants.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
import threading
import time
from typing import Any
import logging

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class StrangerPrompt:
    suggested_prompt: str
    consecutive_frames: int
    ts: float
    enroll_ready: bool = True


@dataclass(frozen=True)
class SentryAlert:
    reason: str
    summary: str
    people_count: int
    unknown_faces: int
    ts: float
    has_snapshot: bool = False


class PresenceSentry:
    """Tracks persistent unknown faces for polite enrollment and optional away-mode Sentry alerts."""

    def __init__(
        self,
        *,
        stranger_frames_threshold: int = 3,
        stranger_cooldown_s: float = 180.0,
        sentry_cooldown_s: float = 60.0,
        estop_check: Callable[[], bool] | None = None,
        privacy_off_check: Callable[[], bool] | None = None,
        on_stranger: Callable[[StrangerPrompt], None] | None = None,
        on_sentry_alert: Callable[[SentryAlert, bytes | None], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._lock = threading.Lock()
        self._stranger_frames_threshold = max(1, int(stranger_frames_threshold))
        self._stranger_cooldown_s = max(5.0, float(stranger_cooldown_s))
        self._sentry_cooldown_s = max(5.0, float(sentry_cooldown_s))
        self._estop_check = estop_check
        self._privacy_off_check = privacy_off_check
        self._on_stranger = on_stranger
        self._on_sentry_alert = on_sentry_alert
        self._clock = clock

        self._sentry_armed = False
        self._auto_enroll_enabled = True
        self._unknown_streak = 0
        self._last_stranger_prompt_at = -1e9
        self._last_sentry_alert_at = -1e9
        self.stranger_prompts_emitted = 0
        self.sentry_alerts_emitted = 0

    def set_sentry_armed(self, armed: bool) -> bool:
        with self._lock:
            self._sentry_armed = bool(armed)
            return self._sentry_armed

    def set_auto_enroll_enabled(self, enabled: bool) -> bool:
        with self._lock:
            self._auto_enroll_enabled = bool(enabled)
            return self._auto_enroll_enabled

    def evaluate(
        self,
        *,
        faces: Sequence[Mapping[str, Any]] = (),
        scene_changed: bool = False,
        summary: str = "",
        snapshot_jpeg: bytes | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        """Inspect one perception tick; returns any triggered StrangerPrompt and/or SentryAlert."""
        if (self._estop_check is not None and self._estop_check()) or (
            self._privacy_off_check is not None and self._privacy_off_check()
        ):
            with self._lock:
                self._unknown_streak = 0
            return {"ok": True, "suppressed": "safety_or_privacy", "stranger_prompt": None, "sentry_alert": None}

        ts = self._clock() if now is None else float(now)
        unknown_count = sum(1 for f in faces if not bool(f.get("recognized")) and not str(f.get("name") or "").strip())
        total_people = len(faces)
        stranger_prompt: StrangerPrompt | None = None
        sentry_alert: SentryAlert | None = None

        with self._lock:
            if unknown_count > 0:
                self._unknown_streak += 1
            else:
                self._unknown_streak = 0

            if (
                self._auto_enroll_enabled
                and not self._sentry_armed
                and self._unknown_streak >= self._stranger_frames_threshold
                and (ts - self._last_stranger_prompt_at) >= self._stranger_cooldown_s
            ):
                self._last_stranger_prompt_at = ts
                self.stranger_prompts_emitted += 1
                stranger_prompt = StrangerPrompt(
                    suggested_prompt="Hi there — I don't think we've met yet. What's your name?",
                    consecutive_frames=self._unknown_streak,
                    ts=ts,
                )

            if (
                self._sentry_armed
                and (scene_changed or total_people > 0)
                and (ts - self._last_sentry_alert_at) >= self._sentry_cooldown_s
            ):
                self._last_sentry_alert_at = ts
                self.sentry_alerts_emitted += 1
                reason = "person_detected" if total_people > 0 else "motion_scene_change"
                sentry_alert = SentryAlert(
                    reason=reason,
                    summary=summary or f"{reason} (people={total_people}, unknown={unknown_count})",
                    people_count=total_people,
                    unknown_faces=unknown_count,
                    ts=ts,
                    has_snapshot=bool(snapshot_jpeg),
                )

        if stranger_prompt is not None and self._on_stranger is not None:
            try:
                self._on_stranger(stranger_prompt)
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)
        if sentry_alert is not None and self._on_sentry_alert is not None:
            try:
                self._on_sentry_alert(sentry_alert, snapshot_jpeg)
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)

        return {
            "ok": True,
            "suppressed": None,
            "stranger_prompt": stranger_prompt,
            "sentry_alert": sentry_alert,
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "sentry_armed": self._sentry_armed,
                "auto_enroll_enabled": self._auto_enroll_enabled,
                "unknown_streak": self._unknown_streak,
                "stranger_prompts_emitted": self.stranger_prompts_emitted,
                "sentry_alerts_emitted": self.sentry_alerts_emitted,
            }


__all__ = ["PresenceSentry", "SentryAlert", "StrangerPrompt"]
