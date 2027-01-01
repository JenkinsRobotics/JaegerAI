"""Canonical JSON-RPC client->server methods for `jaeger-gateway-v1`."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .base import JsonValue, Params, Result, WireEnum
from .events import ExecutionState
from .registry import canonical_method
from .server_requests import PendingPromptEntry

MAX_HELLO_SESSIONS = 256


class ClientSource(WireEnum):
    DESKTOP = "desktop"
    WEB = "web"
    TUI = "tui"
    CLI = "cli"
    MOBILE = "mobile"


class StoredMessageRecord(Result):
    id: int
    role: Literal["user", "assistant", "system", "tool"]
    content: str
    created_at: float
    request_id: str | None = None
    metadata: dict[str, JsonValue] = Field(default_factory=dict)


class EventRecord(Result):
    seq: int = Field(ge=1)
    event: str
    session_id: str
    authority_epoch: int = Field(ge=1)
    execution_generation: int = Field(ge=0)
    timestamp_ms: int
    payload: dict[str, JsonValue] = Field(default_factory=dict)


class QueuedSubmission(Result):
    input_id: str
    request_id: str
    text: str
    queued_at: float


class SessionHandle(Result):
    session_id: str
    agent_id: str | None = None
    instance_id: str
    authority_epoch: int
    revision: int
    execution_generation: int
    execution_state: ExecutionState
    title: str = ""
    model: str | None = None
    workspace: str | None = None
    archived: bool = False
    pinned: bool = False
    unread: bool = False
    created_at: float = 0.0
    updated_at: float = 0.0
    message_count: int | None = None


class SessionReplayWindow(Result):
    session_id: str
    authority_epoch: int
    latest_seq: int
    truncated: bool = False
    snapshot_required: bool = False
    events: list[EventRecord] = Field(default_factory=list)
    error: str | None = None


class ClientHelloParams(Params):
    client_id: str
    source: ClientSource = ClientSource.WEB
    supports_server_requests: bool = True
    authority_epoch: int | None = None
    watermarks: dict[str, int] = Field(default_factory=dict, max_length=MAX_HELLO_SESSIONS)


class ClientHelloResult(Result):
    instance_id: str
    authority_epoch: int
    server_requests_enabled: bool = True
    replays: list[SessionReplayWindow] = Field(default_factory=list)
    open_requests: list[PendingPromptEntry] = Field(default_factory=list)


class RuntimeDescribeParams(Params):
    pass


class SubsystemStatus(Result):
    name: str
    healthy: bool
    enabled: bool = True
    isolated: bool = False
    detail: str = ""


class ExtensionState(Result):
    id: str
    label: str
    description: str
    installed: bool
    enabled: bool
    default_enabled: Literal[False] = False
    healthy: bool | None = None
    routes: list[str] = Field(default_factory=list)
    tools: list[str] = Field(default_factory=list)
    detail: str = ""


class RuntimeDescribeResult(Result):
    protocol: Literal["jaeger-gateway-v1"] = "jaeger-gateway-v1"
    instance_id: str
    authority_epoch: int
    gateway_version: str
    default_model: str = ""
    methods: list[str] = Field(default_factory=list)
    subsystems: list[SubsystemStatus] = Field(default_factory=list)
    extensions: list[ExtensionState] = Field(default_factory=list)


class SessionCreateParams(Params):
    agent_id: str | None = Field(default=None, min_length=1, max_length=100)
    request_id: str | None = None
    source: ClientSource = ClientSource.WEB
    title: str | None = None
    workspace: str | None = None
    model: str | None = None
    session_id: str | None = None


class SessionResumeParams(Params):
    session_id: str
    after_seq: int = 0
    subscribe: bool = True
    include_messages: bool = True
    message_limit: int = 200


class SessionSnapshotResult(Result):
    handle: SessionHandle
    latest_seq: int
    messages: list[StoredMessageRecord] = Field(default_factory=list)
    queued: list[QueuedSubmission] = Field(default_factory=list)
    open_requests: list[PendingPromptEntry] = Field(default_factory=list)


class SessionListParams(Params):
    include_archived: bool = False
    limit: int = 100
    offset: int = Field(default=0, ge=0)
    search: str = Field(default="", max_length=200)


class SessionListResult(Result):
    sessions: list[SessionHandle] = Field(default_factory=list)
    next_offset: int | None = None


class SessionHistoryParams(Params):
    session_id: str
    order: Literal["latest", "oldest"] = "latest"
    limit: int = Field(default=200, ge=1, le=500)
    offset: int = Field(default=0, ge=0)
    before_id: int | None = Field(default=None, ge=1)
    around_id: int | None = Field(default=None, ge=1)


class SessionHistoryResult(Result):
    session_id: str
    messages: list[StoredMessageRecord]
    total: int
    offset: int
    has_older: bool
    has_newer: bool


class SessionDeleteParams(Params):
    session_id: str
    expected_revision: int
    expected_generation: int | None = None
    keep_pinned: bool = False


class SessionDeleteResult(Result):
    ok: bool
    deleted: str


class SessionMutateParams(Params):
    session_id: str
    expected_revision: int | None = None
    title: str | None = None
    model: str | None = None
    workspace: str | None = None
    archived: bool | None = None
    pinned: bool | None = None
    unread: bool | None = None
    expected_generation: int | None = None


class SessionEventsSinceParams(Params):
    session_id: str
    after_seq: int = 0
    authority_epoch: int | None = None
    limit: int = 500


class PromptAttachment(Params):
    name: str
    mime_type: str = "application/octet-stream"
    data_base64: str | None = None
    path: str | None = None


class PromptSubmitParams(Params):
    session_id: str
    input_id: str
    prompt: str
    attachments: list[PromptAttachment] = Field(default_factory=list)
    images: list[str] = Field(default_factory=list)
    model: str | None = None
    offline_only: bool = Field(default=False, strict=True)
    multitask_strategy: Literal["enqueue", "interrupt", "reject"] = "enqueue"


class PromptAdmissionResult(Result):
    admitted: bool
    session_id: str
    input_id: str
    request_id: str
    execution_generation: int
    queued: bool = False
    queue_position: int = 0
    replayed: bool = False
    refusal_reason: str | None = None


class PromptStopParams(Params):
    session_id: str
    execution_generation: int = Field(ge=1)


class PromptSteerParams(Params):
    session_id: str
    execution_generation: int | None = Field(default=None, ge=1)
    text: str


class PromptQueueReplaceParams(Params):
    session_id: str
    input_id: str
    text: str | None = None


class PromptControlResult(Result):
    ok: bool
    session_id: str
    execution_generation: int
    detail: str = ""


class RequestRespondParams(Params):
    prompt_id: str
    session_id: str
    execution_generation: int = Field(ge=1, strict=True)
    payload: dict[str, JsonValue] = Field(default_factory=dict)


class RequestRespondResult(Result):
    ok: bool
    prompt_id: str
    status: str


canonical_method("client.hello", params=ClientHelloParams, result=ClientHelloResult, doc="Single-round-trip reconnect handshake with multi-session replay and deduped open requests.")
canonical_method("runtime.describe", params=RuntimeDescribeParams, result=RuntimeDescribeResult, doc="Describe canonical gateway identity, methods, and subsystem health.")
canonical_method("session.create", params=SessionCreateParams, result=SessionSnapshotResult, doc="Create a canonical session and return its authoritative snapshot.")
canonical_method("session.resume", params=SessionResumeParams, result=SessionSnapshotResult, doc="Attach to an existing session and hydrate durable messages, queue, and open requests.")
canonical_method("session.history", params=SessionHistoryParams, result=SessionHistoryResult, doc="Read a bounded display transcript page without subscribing.")
canonical_method("session.delete", params=SessionDeleteParams, result=SessionDeleteResult, doc="Delete one idle session at the observed revision.")
canonical_method("session.list", params=SessionListParams, result=SessionListResult, doc="List sessions known to the gateway authority.")
canonical_method("session.mutate", params=SessionMutateParams, result=SessionHandle, doc="Update session metadata with optional optimistic revision fence.")
canonical_method("session.events.since", params=SessionEventsSinceParams, result=SessionReplayWindow, doc="Fetch monotonic session events strictly after a client sequence cursor.")
canonical_method("prompt.submit", params=PromptSubmitParams, result=PromptAdmissionResult, doc="Idempotently admit and persist a user turn before execution.")
canonical_method("prompt.stop", params=PromptStopParams, result=PromptControlResult, doc="Request generation-fenced interruption of an active turn.")
canonical_method("prompt.steer", params=PromptSteerParams, result=PromptControlResult, doc="Deliver a live steering correction to the active turn generation.")
canonical_method("prompt.queue_replace", params=PromptQueueReplaceParams, result=PromptControlResult, doc="Edit or remove a queued prompt admission by input_id.")
canonical_method("request.respond", params=RequestRespondParams, result=RequestRespondResult, doc="Answer an open server->client approval or clarification request.")

__all__ = [
    "ClientHelloParams",
    "ClientHelloResult",
    "ClientSource",
    "EventRecord",
    "MAX_HELLO_SESSIONS",
    "PromptAdmissionResult",
    "PromptAttachment",
    "PromptControlResult",
    "PromptQueueReplaceParams",
    "PromptSteerParams",
    "PromptStopParams",
    "PromptSubmitParams",
    "QueuedSubmission",
    "RequestRespondParams",
    "RequestRespondResult",
    "RuntimeDescribeParams",
    "RuntimeDescribeResult",
    "SessionCreateParams",
    "SessionEventsSinceParams",
    "SessionHandle",
    "SessionDeleteParams",
    "SessionDeleteResult",
    "SessionHistoryParams",
    "SessionHistoryResult",
    "SessionListParams",
    "SessionListResult",
    "SessionMutateParams",
    "SessionReplayWindow",
    "SessionResumeParams",
    "SessionSnapshotResult",
    "StoredMessageRecord",
    "SubsystemStatus",
]
