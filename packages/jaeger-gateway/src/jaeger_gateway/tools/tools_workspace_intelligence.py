"""Scoped Gateway agent tools for Phase 8D Workspace Intelligence.

Provides read-only inspection (`workspace_get_ui_context`) and validated UI
navigation commands (`workspace_focus_pane`, `workspace_open_file`) backed by
the Gateway-owned `WorkspaceContextService` and `SessionEventHub`.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from jaeger_tools.registry import _tool_session

from ..coordinator import ACTIVE_RUN_CONTEXT
from ..store import MAIN_CHAT_SESSION_ID
from ..workspace_intelligence import WORKSPACE_PANE_KINDS, ensure_workspace_intelligence
from . import ToolRegFn


def _resolve_session(args: Mapping[str, Any]) -> str:
    explicit = str(args.get("session_id") or "").strip()
    if explicit:
        return explicit
    bound = str(_tool_session.get("") or "").strip()
    if bound:
        return bound
    ctx = ACTIVE_RUN_CONTEXT.get() or {}
    ctx_sid = str(ctx.get("session_id") or "").strip()
    return ctx_sid or MAIN_CHAT_SESSION_ID


def register_workspace_intelligence_tools(runtime: Any, reg: ToolRegFn) -> None:
    """Register structured Nexus workspace context & navigation tools."""
    svc = ensure_workspace_intelligence(runtime)

    def _get_context(args: Mapping[str, Any]) -> dict[str, Any]:
        sid = _resolve_session(args)
        return {"ok": True, **svc.get_state(sid)}

    def _focus_pane(args: Mapping[str, Any]) -> dict[str, Any]:
        sid = _resolve_session(args)
        pane = str(args.get("pane") or "").strip().lower()
        receipt, event_payload = svc.dispatch_command(sid, kind="workspace.focusPane", payload={"pane": pane})
        hub = getattr(runtime, "hub", None)
        if hub is not None:
            hub.publish(sid, "workspace.command", event_payload)
        return {"ok": True, "receipt": receipt.to_dict(), "event": event_payload}

    def _open_file(args: Mapping[str, Any]) -> dict[str, Any]:
        sid = _resolve_session(args)
        path = str(args.get("path") or "").strip()
        line = args.get("line")
        pane = str(args.get("pane") or "editor").strip().lower()
        payload: dict[str, Any] = {"path": path, "pane": pane}
        if line is not None:
            payload["line"] = line
        kind = "workspace.selectDiffFile" if pane == "review" else "workspace.openFile"
        receipt, event_payload = svc.dispatch_command(sid, kind=kind, payload=payload)
        hub = getattr(runtime, "hub", None)
        if hub is not None:
            hub.publish(sid, "workspace.command", event_payload)
        return {"ok": True, "receipt": receipt.to_dict(), "event": event_payload}

    reg(
        "workspace_get_ui_context",
        "Inspect the user's current structured Nexus workspace state for this session: active pane, open editor file, cursor/selection, LSP diagnostics, terminal output tail, selected files, diff review file, and research/dashboard/documents context.",
        {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Optional session ID (defaults to current session)."},
            },
        },
        _get_context,
        read_only=True,
        source="jaeger-workspace-intelligence",
    )
    reg(
        "workspace_focus_pane",
        "Ask the connected Nexus workbench UI to focus a specific validated pane (editor, terminal, files, review, research, dashboard, documents, or worldview).",
        {
            "type": "object",
            "properties": {
                "pane": {"type": "string", "enum": list(WORKSPACE_PANE_KINDS)},
                "session_id": {"type": "string", "description": "Optional session ID (defaults to current session)."},
            },
            "required": ["pane"],
        },
        _focus_pane,
        read_only=False,
        source="jaeger-workspace-intelligence",
    )
    reg(
        "workspace_open_file",
        "Ask the connected Nexus workbench UI to open a workspace-relative file in the code editor (with optional 1-based line number) or in the diff review pane.",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Workspace-relative file path to open."},
                "line": {"type": "integer", "minimum": 1, "description": "Optional 1-based line number to reveal."},
                "pane": {"type": "string", "enum": ["editor", "review"], "default": "editor"},
                "session_id": {"type": "string", "description": "Optional session ID (defaults to current session)."},
            },
            "required": ["path"],
        },
        _open_file,
        read_only=False,
        source="jaeger-workspace-intelligence",
    )
