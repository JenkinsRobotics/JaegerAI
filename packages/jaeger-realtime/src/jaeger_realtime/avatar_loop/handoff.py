"""Dispatcher task handoff and work.* event mapping for the Avatar Home fast loop.

Real tasks are submitted to the Gateway runs/dispatcher pipeline while the avatar
keeps talking locally. Dispatcher work.* events drive AvatarLoopState and emit
avatar.handoff events.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

AvatarLoopState = Literal["off", "listening", "thinking", "speaking", "working"]
SubmitRunFn = Callable[[str, str, dict[str, Any]], dict[str, Any]]
EventSinkFn = Callable[[str, dict[str, Any]], None]


@dataclass(frozen=True, slots=True)
class HandoffSubmission:
    """Receipt returned when a real task is handed off to the Gateway dispatcher."""

    run_id: str
    session_id: str
    status: str = "started"
    assignment_id: str | None = None
    prompt: str = ""

    def to_handoff_event(self, *, detail: str = "") -> dict[str, Any]:
        return {
            "event_type": "avatar.handoff",
            "run_id": self.run_id,
            "assignment_id": self.assignment_id,
            "status": self.status,
            "detail": detail,
        }


class AvatarHandoffTracker:
    """Submits tasks to Gateway runs/dispatcher and maps work.* events onto AvatarLoopState."""

    def __init__(
        self,
        *,
        submit_run_fn: SubmitRunFn | None = None,
        on_event: EventSinkFn | None = None,
    ) -> None:
        self._submit_run_fn = submit_run_fn
        self._on_event = on_event
        self._lock = threading.RLock()
        self._active_runs: dict[str, dict[str, Any]] = {}
        self._last_receipt: dict[str, Any] | None = None

    @property
    def active_run_ids(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(sorted(self._active_runs))

    @property
    def has_active_work(self) -> bool:
        with self._lock:
            return bool(self._active_runs)

    @property
    def last_receipt(self) -> dict[str, Any] | None:
        with self._lock:
            return dict(self._last_receipt) if self._last_receipt is not None else None

    def _emit(self, event_type: str, payload: dict[str, Any]) -> None:
        if self._on_event is not None:
            self._on_event(event_type, payload)

    def submit_task(
        self,
        *,
        session_id: str,
        prompt: str,
        metadata: dict[str, Any] | None = None,
    ) -> HandoffSubmission:
        """Hand off a real task to Gateway runs/dispatcher without blocking local speech."""
        if self._submit_run_fn is None:
            raise RuntimeError("avatar_handoff_submit_fn_not_configured")
        meta = {"source": "avatar_home", **(metadata or {})}
        resp = self._submit_run_fn(session_id, prompt, meta)
        run_id = str(resp.get("run_id") or resp.get("id") or "").strip()
        if not run_id:
            raise RuntimeError("avatar_handoff_missing_run_id")
        assignment_id = str(resp.get("assignment_id") or "").strip() or None
        status = str(resp.get("status") or "started").strip()
        sub = HandoffSubmission(
            run_id=run_id,
            session_id=session_id,
            status=status,
            assignment_id=assignment_id,
            prompt=prompt,
        )
        with self._lock:
            self._active_runs[run_id] = {
                "run_id": run_id,
                "assignment_id": assignment_id,
                "status": status,
                "session_id": session_id,
            }
        self._emit("avatar.handoff", sub.to_handoff_event(detail="submitted"))
        return sub

    def handle_work_event(
        self,
        event_type: str,
        payload: dict[str, Any],
        *,
        base_state: AvatarLoopState = "listening",
    ) -> tuple[AvatarLoopState, dict[str, Any] | None]:
        """Map dispatcher work.* events onto AvatarLoopState and avatar.handoff payload."""
        run_id = str(payload.get("run_id") or payload.get("id") or "").strip()
        assignment_id = str(payload.get("assignment_id") or "").strip() or None

        with self._lock:
            if event_type in ("work.run.started", "work.run.updated"):
                status = str(payload.get("status") or ("working" if event_type == "work.run.started" else "updated"))
                if run_id:
                    self._active_runs[run_id] = {
                        "run_id": run_id,
                        "assignment_id": assignment_id or self._active_runs.get(run_id, {}).get("assignment_id"),
                        "status": status,
                    }
                handoff = {
                    "event_type": "avatar.handoff",
                    "run_id": run_id,
                    "assignment_id": assignment_id,
                    "status": status,
                    "detail": str(payload.get("detail") or event_type),
                }
                next_state: AvatarLoopState = "speaking" if base_state == "speaking" else "working"
            elif event_type in (
                "work.tool.started",
                "work.tool.progress",
                "work.tool.finished",
                "work.step.changed",
            ):
                tool_or_step = str(payload.get("tool") or payload.get("step") or payload.get("title") or event_type)
                handoff = {
                    "event_type": "avatar.handoff",
                    "run_id": run_id,
                    "assignment_id": assignment_id,
                    "status": "progress",
                    "detail": f"{event_type}:{tool_or_step}",
                }
                next_state = "speaking" if base_state == "speaking" else ("working" if self._active_runs or run_id else base_state)
            elif event_type == "work.receipt.recorded":
                self._last_receipt = dict(payload)
                handoff = {
                    "event_type": "avatar.handoff",
                    "run_id": run_id,
                    "assignment_id": assignment_id,
                    "status": "evidence",
                    "detail": str(payload.get("summary") or payload.get("receipt_id") or "receipt_recorded"),
                }
                next_state = "speaking" if base_state == "speaking" else ("working" if self._active_runs else base_state)
            elif event_type == "work.run.finished":
                if run_id:
                    self._active_runs.pop(run_id, None)
                final_status = str(payload.get("status") or "completed")
                handoff = {
                    "event_type": "avatar.handoff",
                    "run_id": run_id,
                    "assignment_id": assignment_id,
                    "status": final_status,
                    "detail": str(payload.get("summary") or "run_finished"),
                }
                if base_state == "speaking":
                    next_state = "speaking"
                elif self._active_runs:
                    next_state = "working"
                else:
                    next_state = base_state if base_state != "working" else "listening"
            else:
                return (
                    "working" if (self._active_runs and base_state not in ("speaking", "thinking", "off")) else base_state,
                    None,
                )

        self._emit("avatar.handoff", handoff)
        return next_state, handoff


__all__ = [
    "AvatarHandoffTracker",
    "AvatarLoopState",
    "EventSinkFn",
    "HandoffSubmission",
    "SubmitRunFn",
]
