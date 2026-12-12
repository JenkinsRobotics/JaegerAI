"""Bind a delegated decision to its launching owner chat and live worker."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

from ..coordinator import ACTIVE_RUN_CONTEXT


def _identity(path: Path) -> tuple[int, int]:
    if not path.is_dir() or path.resolve(strict=True) != path.absolute():
        raise ValueError("Worker project is no longer available.")
    stat = path.stat()
    return stat.st_dev, stat.st_ino


class WorkerOrigin(NamedTuple):
    session_id: str
    generation: int
    created_at: float
    name: str
    project: tuple[int, int]
    checkout: tuple[int, int]

    def matches(self, rt: Any) -> bool:
        row = rt.store.get_session(self.session_id)
        if not row or row["created_at"] != self.created_at:
            return False
        try:
            return _identity(Path(row["workspace"] or rt.workspace)) == self.project
        except (ValueError, RuntimeError, OSError):
            logging.getLogger(__name__).debug(
                "Worker project is unavailable.", exc_info=True
            )
            return False


def owner_origin(
    rt: Any, session_id: str, project: Path, checkout: Path
) -> WorkerOrigin:
    """Only an active local owner may authorize routing through this conversation."""
    ctx = ACTIVE_RUN_CONTEXT.get() or {}
    row = rt.store.get_session(session_id)
    generation = int(ctx.get("generation") or 0)
    if (
        not row
        or ctx.get("owner_local") is not True
        or ctx.get("session_id") != session_id
        or rt.coordinator.active_generation(session_id) != generation
    ):
        # Keep an invalid binding. Never fall back to Main Chat for this worker.
        generation = 0
    return WorkerOrigin(
        session_id,
        generation,
        (row or {}).get("created_at", 0),
        " ".join(project.name.split())[:80],
        _identity(project),
        _identity(checkout),
    )


@dataclass(frozen=True)
class WorkerDecision:
    """Same abort interface as a turn mailbox, scoped to the actual delegate."""

    runtime: Any
    origin: WorkerOrigin
    agent_id: str
    role: str
    checkout: Path
    roster_bot: bool

    @property
    def label(self) -> str:
        project = self.origin.name
        if self.origin.checkout != self.origin.project:
            project += " / " + self.checkout.name.rsplit("-", 1)[-1]
        return f"[Worker @{self.role} · {self.agent_id} · {project}]"

    def has_abort(self) -> bool:
        rt = self.runtime
        agent = rt.subagents.get_agent(self.agent_id)
        if (
            self.origin.generation < 1
            or not agent
            or agent["status"] != "running"
            or rt.governor.snapshot().get("estop_active")
            or not self.origin.matches(rt)
        ):
            return True
        if self.roster_bot:
            bot = rt.bot_roster.get(self.role)
            if not bot or not bot.enabled:
                return True
        try:
            return _identity(self.checkout) != self.origin.checkout
        except (ValueError, RuntimeError, OSError):
            return True


def workers_in_chat(rt: Any, session_id: str | None) -> frozenset[str] | None:
    """The owner's global controls have no supervised chat. A chat can address only its own workers."""
    if not session_id:
        return None
    eligible = set()
    origins = {}
    for agent_id, meta in rt._subagent_meta.copy().items():
        origin = meta.get("owner_origin")
        if origin is None or origin.session_id != session_id:
            continue
        if origin not in origins:
            origins[origin] = origin.matches(rt)
        if origins[origin]:
            eligible.add(agent_id)
    return frozenset(eligible)
