"""Apple PIM domain tool pack (macOS Apps, Calendar, Reminders, Notes)."""

from __future__ import annotations

import logging
import sys
from typing import Any

from . import ToolRegFn

logger = logging.getLogger(__name__)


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
    _register_apple_mail_tools(runtime, reg)
    _register_apple_media_pim_tools(runtime, reg)


def _register_apple_mail_tools(runtime: Any, reg: ToolRegFn) -> None:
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

        svc = getattr(runtime, "mail_steward", None)
        ready = svc.readiness() if svc is not None else None
        if svc is not None and ready is not None and ready.get("scan_ready"):
            planned = svc.plan_messages(
                account=str(args.get("account") or "").strip(),
                mailbox=str(args.get("mailbox") or "INBOX").strip() or "INBOX",
                include_content=bool(args.get("include_content", True)),
                limit=int(args.get("limit") or 25),
            )
            planned["readback"] = "mail_steward.plan_messages"
            return planned
        account = str(args.get("account") or "").strip()
        mailbox = str(args.get("mailbox") or "INBOX").strip() or "INBOX"
        if args.get("stored_only") and getattr(runtime, "apple_mail_poller", None) is not None:
            props = runtime.apple_mail_poller.list_proposals(limit=int(args.get("limit") or 50))
            return {"ok": True, "proposal_only": True, "count": len(props), "proposals": props, "readback": "apple_mail_poller"}
        try:
            msgs = list_recent_mail(
                account=account,
                mailbox=mailbox,
                limit=int(args.get("limit") or 25),
                unread_only=bool(args.get("unread_only", False)),
                include_body=bool(args.get("include_body", True)),
            )
        except Exception as exc:
            logger.debug("Mail Steward inbox fetch failed: %s", type(exc).__name__, exc_info=True)
            reasons = list((ready or {}).get("blocking_reasons") or [])
            return {
                "ok": False,
                "unavailable": True,
                "proposal_only": True,
                "count": None,
                "proposals": None,
                "reason": "mail_reader_unavailable",
                "error": f"{type(exc).__name__}",
                "blocking_reasons": reasons,
                "readback": "mail_reader.list_recent_mail",
            }
        props = plan_mail_triage(msgs)
        return {
            "ok": True,
            "proposal_only": True,
            "count": len(props),
            "proposals": [p.to_dict() for p in props],
            "readback": "mail_reader.list_recent_mail",
        }

    def _rfc_or_closed(raw_id: str) -> tuple[str | None, dict[str, Any] | None]:
        from jaeger_macos.mail_steward.protection import normalize_message_id

        mid = str(raw_id or "").strip()
        rfc = normalize_message_id(mid)
        if rfc is None:
            return None, {
                "ok": False,
                "reason": "numeric_id_rfc_mapping_unavailable",
                "migration": "use mail_move/mail_tag with account + rfc_message_id",
                "message_id": mid,
            }
        return rfc, None

    def _move_mail_tool(args: dict[str, Any]) -> dict[str, Any]:
        dest = str(args.get("destination_mailbox") or "").strip()
        dest_leaf = dest.replace("\\", "/").split("/")[-1].strip().lower()
        forbidden = {"trash", "deleted", "deleted messages", "deleted items", "bin"}
        if dest.lower() in forbidden or dest_leaf in forbidden:
            return {"ok": False, "error": "Deleting mail is forbidden; move_mail never moves messages to Trash/Deleted."}
        if not bool(args.get("approved", False)):
            return {
                "ok": False,
                "requires_approval": True,
                "message_id": str(args.get("message_id") or ""),
                "destination_mailbox": dest,
                "error": "Explicit approval (approved=True) is required before moving mail.",
            }
        rfc, err = _rfc_or_closed(str(args.get("message_id") or ""))
        if err is not None:
            return err
        svc = getattr(runtime, "mail_steward", None)
        if svc is None:
            return {"ok": False, "reason": "mail_steward_unavailable", "migration": "mail_move"}
        account = str(args.get("account") or "").strip()
        if not account:
            return {"ok": False, "reason": "account_required", "migration": "mail_move"}
        return dict(
            svc.execute_command(
                "move",
                provider_or_account=account,
                rfc_message_id=rfc,
                source=str(args.get("source_mailbox") or "INBOX").strip() or "INBOX",
                destination=dest,
            )
        )

    def _mark_mail_tool(args: dict[str, Any]) -> dict[str, Any]:
        if not bool(args.get("approved", False)):
            return {
                "ok": False,
                "requires_approval": True,
                "message_id": str(args.get("message_id") or ""),
                "error": "Explicit approval (approved=True) is required before marking mail.",
            }
        rfc, err = _rfc_or_closed(str(args.get("message_id") or ""))
        if err is not None:
            return err
        if args.get("read") is not None and args.get("flagged") is None:
            return {
                "ok": False,
                "reason": "mark_read_not_in_steward",
                "migration": "use mail_tag for flag; mark-read is not a Steward write",
            }
        svc = getattr(runtime, "mail_steward", None)
        if svc is None:
            return {"ok": False, "reason": "mail_steward_unavailable", "migration": "mail_tag"}
        account = str(args.get("account") or "").strip()
        if not account:
            return {"ok": False, "reason": "account_required", "migration": "mail_tag"}
        flagged = args.get("flagged")
        if flagged is None:
            return {"ok": False, "reason": "flagged_required_for_steward_mark", "migration": "mail_tag"}
        return dict(
            svc.execute_command(
                "tag",
                provider_or_account=account,
                rfc_message_id=rfc,
                source=str(args.get("mailbox") or "INBOX").strip() or "INBOX",
                tag="flagged" if bool(flagged) else "unflagged",
            )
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


def _load_media_pim() -> Any | None:
    """Lazy/guarded loader for `jaeger_macos.media_pim` (optional on non-macOS hosts)."""
    try:
        from jaeger_macos import media_pim

        return media_pim
    except ImportError:
        logger.debug("Optional jaeger_macos.media_pim module is unavailable.")
        return None


def _media_pim_guard(runtime: Any, feature: str) -> tuple[Any | None, dict[str, Any] | None]:
    if getattr(runtime, "portable_core", False):
        return None, {
            "ok": False,
            "unavailable": True,
            "error": "portable_core_disabled",
            "hint": f"{feature} is disabled when portable_core is enabled.",
        }
    if sys.platform != "darwin":
        return None, {
            "ok": False,
            "unavailable": True,
            "error": "macos_required",
            "hint": f"{feature} requires macOS (Darwin).",
        }
    mod = _load_media_pim()
    if mod is None:
        return None, {
            "ok": False,
            "unavailable": True,
            "error": "media_pim_unavailable",
            "hint": "Install jaeger-macos to enable native Apple Contacts, Photos, Music, and Find My tools.",
        }
    return mod, None


def _register_apple_media_pim_tools(runtime: Any, reg: ToolRegFn) -> None:
    """Wire native macOS Contacts, Photos, Music, and Find My handlers via guarded imports."""

    def _contacts_tool(args: dict[str, Any]) -> dict[str, Any]:
        mod, err = _media_pim_guard(runtime, "Apple Contacts")
        if err is not None:
            return err
        return dict(
            mod.search_contacts(
                str(args.get("query") or ""),
                limit=int(args.get("limit") or 10),
            )
        )

    def _photos_tool(args: dict[str, Any]) -> dict[str, Any]:
        mod, err = _media_pim_guard(runtime, "Apple Photos")
        if err is not None:
            return err
        action = str(args.get("action") or "recent").strip().lower()
        limit = int(args.get("limit") or (25 if action == "list_albums" else 10))
        if action == "list_albums":
            return dict(mod.list_photo_albums(limit=limit))
        if action == "recent":
            return dict(mod.recent_photos(limit=limit))
        if action == "export":
            return dict(
                mod.export_photo(
                    filename=str(args.get("filename") or ""),
                    index_from_latest=int(args.get("index_from_latest") or 1),
                )
            )
        return {"ok": False, "error": f"unsupported_photos_action:{action}", "hint": "Use 'list_albums', 'recent', or 'export'."}

    def _music_tool(args: dict[str, Any]) -> dict[str, Any]:
        mod, err = _media_pim_guard(runtime, "Apple Music")
        if err is not None:
            return err
        action = str(args.get("action") or "now_playing").strip().lower()
        if action == "now_playing":
            return dict(mod.music_now_playing())
        return dict(mod.music_control(action))

    def _find_my_tool(args: dict[str, Any]) -> dict[str, Any]:
        mod, err = _media_pim_guard(runtime, "Find My Shortcut")
        if err is not None:
            return err
        shortcut_name = str(args.get("shortcut_name") or "Find My Location").strip() or "Find My Location"
        return dict(mod.check_find_my_shortcut(shortcut_name))

    reg(
        "apple_contacts",
        "Read-only native Apple Contacts search by name, email, or phone fragment (macOS only).",
        {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1},
                "limit": {"type": "integer", "default": 10, "minimum": 1, "maximum": 30},
            },
            "required": ["query"],
        },
        _contacts_tool,
        read_only=True,
        source="jaeger-macos",
    )
    reg(
        "apple_photos",
        "Read-only native Apple Photos inspection: list albums (`list_albums`), latest metadata (`recent`), or export a photo to a local path for vision inspection (`export`).",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list_albums", "recent", "export"], "default": "recent"},
                "limit": {"type": "integer", "default": 10, "minimum": 1, "maximum": 50},
                "filename": {"type": "string", "description": "Optional filename to export when action is 'export'."},
                "index_from_latest": {"type": "integer", "default": 1, "minimum": 1, "maximum": 100, "description": "1 = most recent photo when action is 'export' and filename is omitted."},
            },
            "required": ["action"],
        },
        _photos_tool,
        read_only=True,
        source="jaeger-macos",
    )
    reg(
        "apple_music",
        "Native Apple Music playback state (`now_playing`) and transport control (`play`, `pause`, `playpause`, `next`, `previous`).",
        {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["now_playing", "play", "pause", "playpause", "toggle", "next", "previous"],
                    "default": "now_playing",
                },
            },
            "required": ["action"],
        },
        _music_tool,
        read_only=False,
        source="jaeger-macos",
    )
    reg(
        "apple_find_my",
        "Run an owner-configured macOS Shortcut for Find My / location checks without private Apple APIs.",
        {
            "type": "object",
            "properties": {
                "shortcut_name": {"type": "string", "default": "Find My Location"},
            },
        },
        _find_my_tool,
        read_only=True,
        source="jaeger-macos",
    )
