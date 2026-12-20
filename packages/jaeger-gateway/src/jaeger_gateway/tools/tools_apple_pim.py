"""Apple PIM domain tool pack (macOS Apps, Calendar, Reminders, Notes)."""

from __future__ import annotations

import sys
from typing import Any

from . import ToolRegFn


def register_apple_pim_tools(runtime: Any, reg: ToolRegFn) -> None:
    if sys.platform == "darwin" and not runtime.portable_core:
        from jaeger_macos.apps import apple_apps

        reg(
            "apple_apps",
            "List installed Apple apps and whether they ship a scripting dictionary. Supply a bundle_id for the commands declared in its local dictionary.",
            {"type": "object", "properties": {"bundle_id": {"type": "string"}}},
            lambda args: apple_apps(str(args.get("bundle_id") or "")),
            read_only=True,
            source="jaeger-macos",
        )
    reg(
        "apple_calendar",
        "Native macOS Calendar.app integration: list calendars, list upcoming events, or create an event.",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list_calendars", "list_events", "create_event"]},
                "days": {"type": "integer", "default": 7, "minimum": 1, "maximum": 90},
                "calendar_name": {"type": "string"},
                "summary": {"type": "string"},
                "start_iso": {"type": "string"},
                "end_iso": {"type": "string"},
                "duration_minutes": {"type": "integer", "default": 60},
                "location": {"type": "string"},
                "notes": {"type": "string"},
            },
            "required": ["action"],
        },
        lambda args: runtime._apple_calendar_tool(args),
        read_only=False,
        source="jaeger-macos",
    )
    reg(
        "apple_reminders",
        "Native macOS Reminders.app integration: list reminder lists, list open reminders, create, or complete a reminder.",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list_lists", "list", "create", "complete"]},
                "list_name": {"type": "string"},
                "title": {"type": "string"},
                "due_iso": {"type": "string"},
                "notes": {"type": "string"},
                "include_completed": {"type": "boolean", "default": False},
            },
            "required": ["action"],
        },
        lambda args: runtime._apple_reminders_tool(args),
        read_only=False,
        source="jaeger-macos",
    )
    reg(
        "apple_notes",
        "Native macOS Notes.app integration: list folders, search notes, read a note, or create a note.",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list_folders", "search", "read", "create"]},
                "query": {"type": "string"},
                "folder_name": {"type": "string"},
                "title": {"type": "string"},
                "body": {"type": "string"},
                "limit": {"type": "integer", "default": 20},
            },
            "required": ["action"],
        },
        lambda args: runtime._apple_notes_tool(args),
        read_only=False,
        source="jaeger-macos",
    )

    def _read_mail_tool(args: dict[str, Any]) -> dict[str, Any]:
        from jaeger_macos.mail_reader import list_recent_mail, read_mail_body

        mid = str(args.get("message_id") or "").strip()
        account = str(args.get("account") or "").strip()
        mailbox = str(args.get("mailbox") or "INBOX").strip() or "INBOX"
        if mid:
            return read_mail_body(
                mid,
                account=account,
                mailbox=mailbox,
                max_chars=int(args.get("max_chars") or 12000),
            )
        msgs = list_recent_mail(
            account=account,
            mailbox=mailbox,
            limit=int(args.get("limit") or 20),
            unread_only=bool(args.get("unread_only", False)),
            include_body=bool(args.get("include_body", False)),
        )
        return {"ok": True, "count": len(msgs), "messages": [m.to_dict() for m in msgs]}

    def _plan_mail_triage_tool(args: dict[str, Any]) -> dict[str, Any]:
        from jaeger_macos.mail_reader import list_recent_mail, plan_mail_triage

        account = str(args.get("account") or "").strip()
        mailbox = str(args.get("mailbox") or "INBOX").strip() or "INBOX"
        if args.get("stored_only") and getattr(runtime, "apple_mail_poller", None) is not None:
            props = runtime.apple_mail_poller.list_proposals(limit=int(args.get("limit") or 50))
            return {"ok": True, "proposal_only": True, "count": len(props), "proposals": props}
        msgs = list_recent_mail(
            account=account,
            mailbox=mailbox,
            limit=int(args.get("limit") or 25),
            unread_only=bool(args.get("unread_only", False)),
            include_body=bool(args.get("include_body", True)),
        )
        props = plan_mail_triage(msgs)
        return {
            "ok": True,
            "proposal_only": True,
            "count": len(props),
            "proposals": [p.to_dict() for p in props],
        }

    def _move_mail_tool(args: dict[str, Any]) -> dict[str, Any]:
        from jaeger_macos.mail_reader import move_mail_message

        return move_mail_message(
            str(args.get("message_id") or ""),
            destination_mailbox=str(args.get("destination_mailbox") or ""),
            account=str(args.get("account") or ""),
            source_mailbox=str(args.get("source_mailbox") or "INBOX"),
            approved=bool(args.get("approved", False)),
        )

    def _mark_mail_tool(args: dict[str, Any]) -> dict[str, Any]:
        from jaeger_macos.mail_reader import mark_mail_message

        return mark_mail_message(
            str(args.get("message_id") or ""),
            account=str(args.get("account") or ""),
            mailbox=str(args.get("mailbox") or "INBOX"),
            read=args.get("read") if "read" in args else None,
            flagged=args.get("flagged") if "flagged" in args else None,
            approved=bool(args.get("approved", False)),
        )

    reg(
        "read_mail",
        "Strictly read-only Apple Mail reader: fetch a message body by message_id or list recent messages.",
        {
            "type": "object",
            "properties": {
                "message_id": {"type": "string"},
                "account": {"type": "string"},
                "mailbox": {"type": "string", "default": "INBOX"},
                "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 100},
                "unread_only": {"type": "boolean", "default": False},
                "include_body": {"type": "boolean", "default": False},
                "max_chars": {"type": "integer", "default": 12000},
            },
        },
        _read_mail_tool,
        read_only=True,
        source="jaeger-macos",
    )
    reg(
        "plan_mail_triage",
        "Proposal-only Apple Mail triage planner: categorizes messages and returns review-only proposals without moving or deleting mail.",
        {
            "type": "object",
            "properties": {
                "account": {"type": "string"},
                "mailbox": {"type": "string", "default": "INBOX"},
                "limit": {"type": "integer", "default": 25, "minimum": 1, "maximum": 100},
                "unread_only": {"type": "boolean", "default": False},
                "include_body": {"type": "boolean", "default": True},
                "stored_only": {"type": "boolean", "default": False},
            },
        },
        _plan_mail_triage_tool,
        read_only=True,
        source="jaeger-macos",
    )
    reg(
        "move_mail",
        "Approval-gated Apple Mail move tool (requires approved=True; never deletes or moves to Trash).",
        {
            "type": "object",
            "properties": {
                "message_id": {"type": "string"},
                "destination_mailbox": {"type": "string"},
                "account": {"type": "string"},
                "source_mailbox": {"type": "string", "default": "INBOX"},
                "approved": {"type": "boolean", "default": False},
            },
            "required": ["message_id", "destination_mailbox"],
        },
        _move_mail_tool,
        read_only=False,
        source="jaeger-macos",
    )
    reg(
        "mark_mail",
        "Approval-gated Apple Mail mark tool to set read or flagged status (requires approved=True; never deletes).",
        {
            "type": "object",
            "properties": {
                "message_id": {"type": "string"},
                "account": {"type": "string"},
                "mailbox": {"type": "string", "default": "INBOX"},
                "read": {"type": "boolean"},
                "flagged": {"type": "boolean"},
                "approved": {"type": "boolean", "default": False},
            },
            "required": ["message_id"],
        },
        _mark_mail_tool,
        read_only=False,
        source="jaeger-macos",
    )
