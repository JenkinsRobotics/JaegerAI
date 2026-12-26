"""Bidirectional server->client interactive requests (approvals, clarifications)."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .base import JsonValue, Params, Result, WireEnum
from .registry import server_request


class ApprovalDecision(WireEnum):
    APPROVE = "approve"
    ALLOW_SESSION = "allow_session"
    ALLOW_ALWAYS = "allow_always"
    DENY = "deny"


class ApprovalRequestParams(Params):
    prompt_id: str
    session_id: str
    execution_generation: int
    tool_name: str
    summary: str
    command: str | None = None
    arguments: dict[str, JsonValue] = Field(default_factory=dict)
    choices: list[ApprovalDecision] = Field(
        default_factory=lambda: [
            ApprovalDecision.APPROVE,
            ApprovalDecision.ALLOW_SESSION,
            ApprovalDecision.ALLOW_ALWAYS,
            ApprovalDecision.DENY,
        ]
    )
    timeout_s: int = 300


class ApprovalRequestResult(Result):
    decision: ApprovalDecision
    note: str = ""


class ClarifyOption(Result):
    id: str
    label: str
    description: str = ""
    recommended: bool = False


class ClarifyRequestParams(Params):
    prompt_id: str
    session_id: str
    execution_generation: int
    question: str
    options: list[ClarifyOption] = Field(default_factory=list)
    multi_select: bool = False
    allow_freeform: bool = True
    timeout_s: int = 300


class ClarifyRequestResult(Result):
    selected_ids: list[str] = Field(default_factory=list)
    freeform_text: str = ""


class PendingPromptEntry(Result):
    """Replayable pending server->client prompt restored on reconnect."""

    kind: Literal["approval", "clarify"]
    prompt_id: str
    session_id: str
    execution_generation: int
    created_at: float
    approval: ApprovalRequestParams | None = None
    clarify: ClarifyRequestParams | None = None


server_request(
    "approval.request",
    params=ApprovalRequestParams,
    result=ApprovalRequestResult,
    doc="Ask an interactive client to approve or deny a gated tool action.",
)
server_request(
    "clarify.request",
    params=ClarifyRequestParams,
    result=ClarifyRequestResult,
    doc="Ask an interactive client a structured clarification question.",
)

__all__ = [
    "ApprovalDecision",
    "ApprovalRequestParams",
    "ApprovalRequestResult",
    "ClarifyOption",
    "ClarifyRequestParams",
    "ClarifyRequestResult",
    "PendingPromptEntry",
]
