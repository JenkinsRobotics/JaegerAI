"""jaeger-macos — Pure macOS OS adapter library (no product routes or permissions)."""

from .appleevents import appleevents_lock, escape_applescript, run_applescript
from .calendar import (
    LIST_CALENDARS_SCRIPT,
    create_calendar_event,
    list_calendars,
    list_upcoming_events,
)
from .computer_guard import (
    DEFAULT_DENY_APPS,
    DEFAULT_DENY_TITLE_TOKENS,
    ComputerUseAuditRecord,
    ComputerUseDecision,
    check_app_automation_allowed,
)
from .dispatch import dispatch_apple_tool
from .home import (
    HOMECLAW_APP_STORE_URL,
    HOMECLAW_HTTP_MCP_URL,
    HOMECLAW_MAS_ID,
    find_homeclaw_app,
    find_homeclaw_cli,
    find_homeclaw_mcp_script,
    home_bridge_status,
    install_or_open_homeclaw,
    is_homeclaw_running,
    launch_homeclaw,
    list_shortcuts,
    probe_homeclaw_http_mcp,
    run_homeclaw_cli,
    run_shortcut,
)
from .imessage import SEND_IMESSAGE_SCRIPT, decode_attributed_body, send_imessage
from .mail import ALIAS_GROUPS, MAIL_RESOLVER_AS, alias_candidates, resolve_mailbox_call
from .notes import (
    LIST_FOLDERS_SCRIPT,
    create_note,
    list_note_folders,
    read_note,
    search_notes,
)
from .reminders import (
    LIST_REMINDER_LISTS_SCRIPT,
    complete_reminder,
    create_reminder,
    list_reminder_lists,
    list_reminders,
)
from .tcc import (
    probe_tcc_status,
    request_automation_permission,
    request_device_permission,
    request_tcc_permissions,
)

__all__ = [
    "appleevents_lock",
    "escape_applescript",
    "run_applescript",
    "ALIAS_GROUPS",
    "MAIL_RESOLVER_AS",
    "alias_candidates",
    "resolve_mailbox_call",
    "LIST_CALENDARS_SCRIPT",
    "list_calendars",
    "list_upcoming_events",
    "create_calendar_event",
    "LIST_REMINDER_LISTS_SCRIPT",
    "list_reminder_lists",
    "list_reminders",
    "create_reminder",
    "complete_reminder",
    "LIST_FOLDERS_SCRIPT",
    "list_note_folders",
    "search_notes",
    "read_note",
    "create_note",
    "DEFAULT_DENY_APPS",
    "DEFAULT_DENY_TITLE_TOKENS",
    "ComputerUseAuditRecord",
    "ComputerUseDecision",
    "check_app_automation_allowed",
    "dispatch_apple_tool",
    "HOMECLAW_APP_STORE_URL",
    "HOMECLAW_HTTP_MCP_URL",
    "HOMECLAW_MAS_ID",
    "find_homeclaw_app",
    "find_homeclaw_cli",
    "find_homeclaw_mcp_script",
    "home_bridge_status",
    "install_or_open_homeclaw",
    "is_homeclaw_running",
    "launch_homeclaw",
    "list_shortcuts",
    "probe_homeclaw_http_mcp",
    "run_homeclaw_cli",
    "run_shortcut",
    "SEND_IMESSAGE_SCRIPT",
    "decode_attributed_body",
    "send_imessage",
    "probe_tcc_status",
    "request_automation_permission",
    "request_device_permission",
    "request_tcc_permissions",
]
