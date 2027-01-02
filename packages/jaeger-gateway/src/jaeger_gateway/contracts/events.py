"""Canonical monotonic generation-fenced gateway events (`jaeger-gateway-v1`)."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .base import JsonValue, Payload, WireEnum
from .registry import gateway_event
from .server_requests import PendingPromptEntry


class ExecutionState(WireEnum):
    IDLE = "idle"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    RECOVERING = "recovering"
    ERROR = "error"


class GatewayReadyPayload(Payload):
    protocol: Literal["jaeger-gateway-v1"] = "jaeger-gateway-v1"
    instance_id: str
    authority_epoch: int
    gateway_version: str
    capabilities: list[str] = Field(default_factory=list)


class MessageDeltaPayload(Payload):
    session_id: str
    request_id: str
    execution_generation: int
    delta: str
    channel: Literal["answer", "reasoning"] = "answer"


class AvatarActionPayload(Payload):
    session_id: str
    emotion: str | None = None
    gesture: str | None = None
    move: str | None = None


class BrowserOpenPayload(Payload):
    session_id: str
    url: str
    action_id: str
    request_id: str


class MessageCompletePayload(Payload):
    retryable: bool | None = None
    model_receipt: dict[str, JsonValue] | None = None
    session_id: str
    request_id: str
    execution_generation: int
    message_id: int | None = None
    content: str
    verdict: str = "complete"
    error: str | None = None


class ScheduledResultPayload(Payload):
    session_id: str = Field(min_length=1)
    job_id: str = Field(min_length=1)
    message_id: int = Field(ge=1)
    content: str = Field(min_length=1)
    created_at: float


class ToolStartPayload(Payload):
    session_id: str
    request_id: str
    execution_generation: int
    call_id: str
    tool_name: str
    step: int = 0
    summary: str = ""
    arguments: dict[str, JsonValue] = Field(default_factory=dict)
    sender_id: str | None = None
    sender_name: str | None = None


class ToolDeltaPayload(Payload):
    session_id: str
    request_id: str = ""
    execution_generation: int = 0
    call_id: str = ""
    tool_name: str = ""
    step: int = 0
    delta: str = ""


class ToolProgressPayload(Payload):
    session_id: str
    request_id: str
    execution_generation: int
    call_id: str
    message: str = ""
    fraction: float | None = None
    subagent_id: str | None = None


class ToolCompletePayload(Payload):
    session_id: str
    request_id: str
    execution_generation: int
    call_id: str
    tool_name: str
    step: int = 0
    ok: bool = True
    output_preview: str = ""
    error: str | None = None
    duration_ms: int = 0
    sender_id: str | None = None
    sender_name: str | None = None


class RunSteeredPayload(Payload):
    session_id: str
    request_id: str = ""
    execution_generation: int = 0
    prompt: str
    message_id: int | None = None
    receipt_id: str | None = None
    created_at: float


class TurnStatePayload(Payload):
    session_id: str
    request_id: str | None = None
    execution_generation: int
    state: ExecutionState
    phase: str = ""
    queued_count: int = 0


class TurnRecoveryWaitPayload(Payload):
    session_id: str
    request_id: str
    execution_generation: int
    cycle: int
    total_cycles: int
    wait_seconds: float
    reason: str
    notice: str


class RequestOpenPayload(Payload):
    prompt: PendingPromptEntry


class RequestCancelPayload(Payload):
    session_id: str
    prompt_id: str
    execution_generation: int
    reason: str = "cancelled"


class SessionUpdatedPayload(Payload):
    session_id: str
    revision: int
    title: str | None = None
    model: str | None = None
    archived: bool | None = None
    pinned: bool | None = None
    unread: bool | None = None
    workspace: str | None = None
    execution_state: ExecutionState | None = None


class WorldviewEventSelectedPayload(Payload):
    session_id: str
    request_id: str | None = None
    event_id: str | None = None
    event: dict[str, JsonValue] | None = None
    camera: dict[str, JsonValue] | None = None


class WorldviewCommandPayload(Payload):
    session_id: str
    request_id: str | None = None
    command_id: str
    command: str
    event_id: str | None = None
    event: dict[str, JsonValue] | None = None
    camera: dict[str, JsonValue] | None = None
    layer_id: str | None = None
    visible: bool | None = None


class SettingsUpdatedPayload(Payload):
    session_id: str | None = None
    revision_id: str
    changed_keys: list[str] = Field(default_factory=list)
    actor: str = "agent_tool"


class TodoStepItem(Payload):
    id: str = ""
    title: str
    status: Literal["pending", "in_progress", "done", "skipped", "failed"] = "pending"


class TodoUpdatedPayload(Payload):
    session_id: str
    request_id: str = ""
    execution_generation: int = 0
    steps: list[TodoStepItem] = Field(default_factory=list)


class SessionModeChangedPayload(Payload):
    session_id: str
    mode: str
    override: bool = False
    global_mode: str = "agent"


class GroupTypingPayload(Payload):
    session_id: str
    request_id: str = ""
    execution_generation: int = 0
    mode: str = "natural"
    typing_agents: list[dict[str, JsonValue]] = Field(default_factory=list)


class GroupSpeakerCompletedPayload(Payload):
    session_id: str
    request_id: str = ""
    execution_generation: int = 0
    sender_id: str
    sender_name: str = ""
    sender_role: str = ""
    model_id: str = ""
    hop_count: int = 1
    consensus: bool = False
    content: str


class GroupReactionPayload(Payload):
    session_id: str
    request_id: str = ""
    execution_generation: int = 0
    group_id: str = ""
    message_id: str
    actor_id: str = ""
    reactions: list[dict[str, JsonValue]] = Field(default_factory=list)


class GroupSettingsUpdatedPayload(Payload):
    session_id: str
    request_id: str = ""
    execution_generation: int = 0
    group_id: str = ""
    settings: dict[str, JsonValue] = Field(default_factory=dict)


gateway_event("gateway.ready", payload=GatewayReadyPayload, doc="Initial handshake announcement upon WebSocket upgrade.")
gateway_event("message.delta", payload=MessageDeltaPayload, doc="Prefix-stable incremental assistant text or reasoning chunk.")
gateway_event("avatar.action", payload=AvatarActionPayload, doc="Direct the current session's on-screen avatar.")
gateway_event("browser.open", payload=BrowserOpenPayload, doc="Request a session-bound browser view. No navigation or grant is implied.")
gateway_event("message.complete", payload=MessageCompletePayload, doc="Terminal assistant turn payload sealing the streamed message.")
gateway_event("scheduled.result", payload=ScheduledResultPayload, doc="A routine result was committed to the originating chat.")
gateway_event("tool.delta", payload=ToolDeltaPayload, doc="Incremental streamed tool-call argument delta prior to execution.")
gateway_event("tool.start", payload=ToolStartPayload, doc="Notification that an agent tool invocation has started.")
gateway_event("tool.progress", payload=ToolProgressPayload, doc="Incremental progress update emitted by an in-flight tool call.")
gateway_event("tool.complete", payload=ToolCompletePayload, doc="Notification that an agent tool invocation has finished.")
gateway_event("run.steered", payload=RunSteeredPayload, doc="A live steering instruction was applied to an active turn.")
gateway_event("turn.state", payload=TurnStatePayload, doc="Authoritative session execution state transition.")
gateway_event("turn.recovery_wait", payload=TurnRecoveryWaitPayload, doc="Visible transient provider backoff countdown.")
gateway_event("request.open", payload=RequestOpenPayload, doc="A new interactive approval or clarification prompt is open.")
gateway_event("request.cancel", payload=RequestCancelPayload, doc="An open interactive prompt was resolved, timed out, or cancelled.")
gateway_event("session.updated", payload=SessionUpdatedPayload, doc="Session metadata or revision changed on the authority.")
gateway_event("worldview.eventSelected", payload=WorldviewEventSelectedPayload, doc="Worldview geographic event selection changed for a session.")
gateway_event("worldview.command", payload=WorldviewCommandPayload, doc="Gateway-validated Worldview UI command (focusEvent or setLayerVisibility).")
gateway_event("settings.updated", payload=SettingsUpdatedPayload, doc="Configuration or UI preferences changed via conversation or Settings UI.")
gateway_event("todo.updated", payload=TodoUpdatedPayload, doc="Live ordered step checklist update from update_steps.")
gateway_event("session.mode_changed", payload=SessionModeChangedPayload, doc="Per-session execution mode changed (agent, plan, or chat).")
gateway_event("group.typing", payload=GroupTypingPayload, doc="Individual or simultaneous multi-agent typing state in a group chat.")
gateway_event("group.speaker_completed", payload=GroupSpeakerCompletedPayload, doc="Attributed completion from one agent inside a multi-agent group chat turn.")
gateway_event("group.reaction", payload=GroupReactionPayload, doc="Message reaction update inside a group chat room.")
gateway_event("group.settings_updated", payload=GroupSettingsUpdatedPayload, doc="Group room conversation settings updated via drawer or conversational directive.")

__all__ = [
    "ExecutionState",
    "GatewayReadyPayload",
    "GroupReactionPayload",
    "GroupSettingsUpdatedPayload",
    "GroupSpeakerCompletedPayload",
    "GroupTypingPayload",
    "MessageCompletePayload",
    "MessageDeltaPayload",
    "RequestCancelPayload",
    "RequestOpenPayload",
    "RunSteeredPayload",
    "ScheduledResultPayload",
    "SessionModeChangedPayload",
    "SessionUpdatedPayload",
    "SettingsUpdatedPayload",
    "TodoStepItem",
    "TodoUpdatedPayload",
    "ToolCompletePayload",
    "ToolDeltaPayload",
    "ToolProgressPayload",
    "ToolStartPayload",
    "TurnRecoveryWaitPayload",
    "TurnStatePayload",
    "WorldviewCommandPayload",
    "WorldviewEventSelectedPayload",
]
