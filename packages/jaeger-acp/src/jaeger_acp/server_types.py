"""ACP v1 JSON-RPC 2.0 constants, error types, and schema-conformant payload builders."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

ACP_PROTOCOL_VERSION = 1

# Standard JSON-RPC 2.0 and ACP v1 error codes
PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
REQUEST_CANCELLED = -32800
AUTH_REQUIRED = -32000
RESOURCE_NOT_FOUND = -32002

VALID_STOP_REASONS = frozenset({
    "end_turn",
    "max_tokens",
    "max_turn_requests",
    "refusal",
    "cancelled",
})

VALID_TOOL_KINDS = frozenset({
    "read",
    "edit",
    "delete",
    "move",
    "search",
    "execute",
    "think",
    "fetch",
    "switch_mode",
    "other",
})

VALID_TOOL_STATUSES = frozenset({
    "pending",
    "in_progress",
    "completed",
    "failed",
})

VALID_PERMISSION_KINDS = frozenset({
    "allow_once",
    "allow_always",
    "reject_once",
    "reject_always",
})

VALID_PLAN_PRIORITIES = frozenset({"high", "medium", "low"})
VALID_PLAN_STATUSES = frozenset({"pending", "in_progress", "completed"})

DEFAULT_SESSION_MODES: tuple[dict[str, str], ...] = (
    {
        "id": "ask",
        "name": "Ask",
        "description": "Request permission before modifying files or running commands.",
    },
    {
        "id": "code",
        "name": "Code",
        "description": "Full Jaeger coding agent with workspace edits, diffs, and tool execution.",
    },
    {
        "id": "plan",
        "name": "Plan",
        "description": "Read-only planning and architecture analysis without workspace writes.",
    },
)

DEFAULT_AVAILABLE_COMMANDS: tuple[dict[str, Any], ...] = (
    {
        "name": "plan",
        "description": "Switch the session to read-only planning mode.",
    },
    {
        "name": "code",
        "description": "Switch the session to coding mode.",
    },
    {
        "name": "ask",
        "description": "Switch the session to ask-before-write mode.",
    },
    {
        "name": "status",
        "description": "Report current Jaeger ACP session and gateway status.",
    },
)


class JsonRpcError(Exception):
    """Structured JSON-RPC 2.0 error carrying code, message, and optional data."""

    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = int(code)
        self.message = str(message)
        self.data = data

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.data is not None:
            payload["data"] = self.data
        return payload


@dataclass(frozen=True)
class PermissionDecision:
    """Resolved outcome of a client session/request_permission call."""

    allowed: bool
    cancelled: bool = False
    option_id: str | None = None
    kind: str | None = None


def text_content(text: str) -> dict[str, Any]:
    return {"type": "text", "text": text}


def user_message_chunk(text: str) -> dict[str, Any]:
    return {"sessionUpdate": "user_message_chunk", "content": text_content(text)}


def agent_message_chunk(text: str) -> dict[str, Any]:
    return {"sessionUpdate": "agent_message_chunk", "content": text_content(text)}


def agent_thought_chunk(text: str) -> dict[str, Any]:
    return {"sessionUpdate": "agent_thought_chunk", "content": text_content(text)}


def text_tool_content(text: str) -> dict[str, Any]:
    return {"type": "content", "content": text_content(text)}


def diff_tool_content(
    path: str,
    new_text: str,
    old_text: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "type": "diff",
        "path": path,
        "newText": new_text,
    }
    if old_text is not None:
        payload["oldText"] = old_text
    return payload


def tool_location(path: str, line: int | None = None) -> dict[str, Any]:
    loc: dict[str, Any] = {"path": path}
    if line is not None:
        loc["line"] = int(line)
    return loc


def tool_call_event(
    tool_call_id: str,
    title: str,
    *,
    kind: str = "other",
    status: str = "pending",
    locations: Sequence[Mapping[str, Any]] | None = None,
    content: Sequence[Mapping[str, Any]] | None = None,
    raw_input: Any = None,
) -> dict[str, Any]:
    resolved_kind = kind if kind in VALID_TOOL_KINDS else "other"
    resolved_status = status if status in VALID_TOOL_STATUSES else "pending"
    event: dict[str, Any] = {
        "sessionUpdate": "tool_call",
        "toolCallId": tool_call_id,
        "title": title,
        "kind": resolved_kind,
        "status": resolved_status,
    }
    if locations:
        event["locations"] = [dict(loc) for loc in locations]
    if content:
        event["content"] = [dict(item) for item in content]
    if raw_input is not None:
        event["rawInput"] = raw_input
    return event


def tool_call_update_event(
    tool_call_id: str,
    *,
    status: str | None = None,
    title: str | None = None,
    kind: str | None = None,
    locations: Sequence[Mapping[str, Any]] | None = None,
    content: Sequence[Mapping[str, Any]] | None = None,
    raw_output: Any = None,
) -> dict[str, Any]:
    event: dict[str, Any] = {
        "sessionUpdate": "tool_call_update",
        "toolCallId": tool_call_id,
    }
    if status is not None and status in VALID_TOOL_STATUSES:
        event["status"] = status
    if title is not None:
        event["title"] = title
    if kind is not None and kind in VALID_TOOL_KINDS:
        event["kind"] = kind
    if locations is not None:
        event["locations"] = [dict(loc) for loc in locations]
    if content is not None:
        event["content"] = [dict(item) for item in content]
    if raw_output is not None:
        event["rawOutput"] = raw_output
    return event


def plan_event(entries: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    normalized: list[dict[str, str]] = []
    for entry in entries:
        priority = str(entry.get("priority", "medium"))
        if priority not in VALID_PLAN_PRIORITIES:
            priority = "medium"
        status = str(entry.get("status", "pending"))
        if status not in VALID_PLAN_STATUSES:
            status = "pending"
        normalized.append({
            "content": str(entry.get("content", "")),
            "priority": priority,
            "status": status,
        })
    return {"sessionUpdate": "plan", "entries": normalized}


def available_commands_event(
    commands: Sequence[Mapping[str, Any]] = DEFAULT_AVAILABLE_COMMANDS,
) -> dict[str, Any]:
    return {
        "sessionUpdate": "available_commands_update",
        "availableCommands": [dict(cmd) for cmd in commands],
    }


def current_mode_event(mode_id: str) -> dict[str, Any]:
    return {"sessionUpdate": "current_mode_update", "currentModeId": mode_id}


def default_permission_options() -> list[dict[str, str]]:
    return [
        {"optionId": "allow_once", "name": "Allow once", "kind": "allow_once"},
        {"optionId": "allow_always", "name": "Always allow", "kind": "allow_always"},
        {"optionId": "reject_once", "name": "Reject", "kind": "reject_once"},
        {"optionId": "reject_always", "name": "Always reject", "kind": "reject_always"},
    ]


def extract_prompt_text(prompt_blocks: Sequence[Mapping[str, Any]]) -> str:
    """Flatten ACP ContentBlock[] into prompt text, preserving embedded resource context."""
    parts: list[str] = []
    for block in prompt_blocks:
        btype = block.get("type")
        if btype == "text":
            text = block.get("text")
            if isinstance(text, str):
                parts.append(text)
        elif btype == "resource":
            resource = block.get("resource")
            if isinstance(resource, Mapping):
                uri = resource.get("uri", "")
                res_text = resource.get("text")
                if isinstance(res_text, str):
                    header = f"[Resource: {uri}]\n" if uri else ""
                    parts.append(f"{header}{res_text}")
        elif btype == "resource_link":
            uri = block.get("uri")
            name = block.get("name") or uri
            if isinstance(uri, str):
                parts.append(f"[Resource link: {name} ({uri})]")
    return "\n".join(parts).strip()
