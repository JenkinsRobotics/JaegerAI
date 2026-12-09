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
