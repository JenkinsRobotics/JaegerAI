"""One admitted turn awaiting a per-session execution slot."""

import time
from collections.abc import Callable, Mapping
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import Any

from jaeger_loop.primitives import TurnMailbox


@dataclass
class QueuedRun:
    session_id: str
    request_id: str
    prompt: str
    future: Future[Mapping[str, Any]]
    enqueued_at: float = field(default_factory=time.time)
    start_guard: Callable[[], bool] | None = None
    owner_schedule_proposal_allowed: bool = False
    owner_authenticated: bool = False
    images: list[str] = field(default_factory=list)   # base64 JPEG/PNG for the vision model
    image_attachments: list[dict[str, Any]] = field(default_factory=list)  # persisted upload metadata
    character_id: str | None = None
    agent_id: str | None = None
    embodiment: str | None = None
    client_controls: dict[str, Any] = field(default_factory=dict)
    voice_mode: bool = False
    system_wake: bool = False
    mailbox: TurnMailbox | None = None
