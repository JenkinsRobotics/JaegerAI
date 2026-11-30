"""Validated dispatch for native macOS PIM operations."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def dispatch_apple_tool(family: str, args: Mapping[str, Any]) -> dict[str, Any]:
    """Run one bounded Apple-app operation inside the signed Mac app process."""
    family = (family or "").strip().lower()
    action = str(args.get("action") or "").strip().lower()

    if family == "calendar":
        from .calendar import (
            create_calendar_event,
            list_calendars,
            list_upcoming_events,
        )

        if action == "list_calendars":
            return list_calendars()
        if action == "list_events":
            return list_upcoming_events(
                days=int(args.get("days") or 7),
                calendar_name=str(args["calendar_name"]) if args.get("calendar_name") else None,
                limit=int(args.get("limit") or 30),
            )
        if action == "create_event":
            return create_calendar_event(
                summary=str(args.get("summary") or ""),
                start_iso=str(args.get("start_iso") or ""),
                end_iso=str(args["end_iso"]) if args.get("end_iso") else None,
                duration_minutes=int(args.get("duration_minutes") or 60),
                calendar_name=str(args["calendar_name"]) if args.get("calendar_name") else None,
                location=str(args.get("location") or ""),
                notes=str(args.get("notes") or ""),
            )

    if family == "reminders":
        from .reminders import (
            complete_reminder,
            create_reminder,
            list_reminder_lists,
            list_reminders,
        )

        if action == "list_lists":
            return list_reminder_lists()
        if action == "list":
            return list_reminders(
                list_name=str(args["list_name"]) if args.get("list_name") else None,
                include_completed=bool(args.get("include_completed", False)),
                limit=int(args.get("limit") or 40),
            )
        if action == "create":
            return create_reminder(
                title=str(args.get("title") or ""),
                list_name=str(args["list_name"]) if args.get("list_name") else None,
                due_iso=str(args["due_iso"]) if args.get("due_iso") else None,
                notes=str(args.get("notes") or ""),
            )
        if action == "complete":
            return complete_reminder(
                title=str(args.get("title") or ""),
                list_name=str(args["list_name"]) if args.get("list_name") else None,
            )

    if family == "notes":
        from .notes import create_note, list_note_folders, read_note, search_notes

        if action == "index_page":
            from .notes import notes_page
            return notes_page(str(args.get("folder_name") or ""), "", int(args.get("offset") or 0),
                              max(1, min(25, int(args.get("limit") or 10))), content=True)
        if action == "list_folders":
            return list_note_folders()
        if action == "search":
            return search_notes(
                query=str(args.get("query") or ""),
                folder_name=str(args["folder_name"]) if args.get("folder_name") else None,
                limit=int(args.get("limit") or 20),
            )
        if action == "read":
            return read_note(
                title=str(args.get("title") or ""),
                folder_name=str(args["folder_name"]) if args.get("folder_name") else None,
            )
        if action == "create":
            return create_note(
                title=str(args.get("title") or ""),
                body=str(args.get("body") or ""),
                folder_name=str(args.get("folder_name") or "Notes"),
            )

    if family == "permissions" and action == "request_automation":
        from .tcc import request_automation_permission

        return request_automation_permission(str(args.get("bundle_id") or ""))
    if family == "permissions" and action == "request_device":
        from .tcc import request_device_permission

        return request_device_permission(str(args.get("kind") or ""))

    raise ValueError(f"unsupported apple_{family} action: {action!r}")


__all__ = ["dispatch_apple_tool"]
