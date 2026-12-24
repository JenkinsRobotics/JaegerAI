"""Canonical tool identity and actor trust classification (zero jaeger_ai imports)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

TOOL_ALIASES: Mapping[str, str] = {
    # local shell
    "shell": "shell",
    "terminal": "shell",
    "run_shell": "shell",
    "exec": "shell",
    "exec_command": "shell",
    "bash": "shell",
    "sh": "shell",
    "zsh": "shell",
    "run_command": "shell",
    "shell_exec": "shell",
    "execute_command": "shell",
    "run_terminal_command": "shell",
    "pty_start": "shell",
    # remote shell
    "remote_terminal": "remote_shell",
    "remote_shell": "remote_shell",
    "remote_exec": "remote_shell",
    "ssh": "remote_shell",
    # arbitrary code execution
    "execute_code": "code_exec",
    "run_python": "code_exec",
    "run_in_venv": "code_exec",
    # git / files
    "git_push": "git_push",
    "push": "git_push",
    "write_file": "write_file",
    "edit_file": "write_file",
    "append_file": "write_file",
    "patch": "write_file",
    "apply_patch": "write_file",
    "delete_file": "delete_file",
    "read_file": "read_file",
    "view_file": "read_file",
    "list_dir": "read_file",
    "grep_search": "read_file",
    "find_by_name": "read_file",
    # desktop UI / screen control
    "computer_do": "computer_control",
    "computer_use": "computer_control",
    "computer_click": "computer_control",
    "computer_type_text": "computer_control",
    "computer_press_key": "computer_control",
    "computer_menu_select": "computer_control",
}

SHELL_TOOL_IDS = frozenset({"shell", "remote_shell"})
HARDWARE_TOOL_PREFIXES = (
    "droid_",
    "jp01_",
    "hardware_",
    "actuator_",
    "mobility_",
    "bust_",
    "safety_",
)
HARDWARE_TOOL_IDS = frozenset({
    "droid_act",
    "droid_wake",
    "droid_sleep",
    "droid_track",
    "droid_scan",
    "jp01_act",
    "hardware_act",
    "mobility_move",
    "mobility_cmd_vel",
    "bust_act",
})
MOTORIZED_HARDWARE_TOOL_IDS = frozenset({
    "jp01_act",
    "mobility_move",
    "mobility_cmd_vel",
    "bust_act",
    "hardware_act",
})
PRIVILEGED_TOOL_IDS = frozenset({
    "shell", "remote_shell", "code_exec", "deploy", "git_push", "computer_control",
    "pty_send", "pty_stop", "channel_send", "manage_scheduled_job",
    *HARDWARE_TOOL_IDS,
})
IDENTITY_TOOL_IDS = frozenset({"set_name", "update_soul", "adjust_trait"})
OWNER_MANAGEMENT_TOOL_IDS = frozenset({
    "settings_set",
    "jaeger_settings_inspect",
    "jaeger_settings_update",
    "session_manage",
    "session_organize",
})
MEMORY_WRITE_TOOL_IDS = frozenset({
    "remember", "forget", "memory", "remember_person",
    "memory_remember", "memory_forget", "memory_sync_markdown",
    "knowledge_record_claim", "knowledge_verify_claim",
    "human_needs_add_goal", "human_needs_propose_opportunity", "human_needs_record_outcome",
})
OWNER_ACTOR_PREFIXES = ("owner", "human")
UNTRUSTED_ACTOR_PREFIXES = ("guest", "untrusted", "external_agent", "helper", "mcp", "a2a", "peer", "remote")
KNOWN_TIERS = frozenset({"read_only", "write_local", "external_effect", "hardware", "privileged"})
KNOWN_ACTION_TYPES = frozenset({"tool_call"})


def canonical_tool_id(name: Any) -> str:
    """Normalize tool aliases and namespaced names (mcp__x__terminal -> shell)."""
    raw = str(name or "").strip().lower().replace("-", "_")
    if not raw:
        return ""
    if raw in TOOL_ALIASES:
        return TOOL_ALIASES[raw]
    for sep in ("__", ".", ":", "/"):
        if sep in raw:
            tail = raw.rsplit(sep, 1)[-1]
            if tail in TOOL_ALIASES:
                return TOOL_ALIASES[tail]
    return raw


def is_hardware_tool(name: Any, *, tier: str = "") -> bool:
    if str(tier or "").strip().lower() == "hardware":
        return True
    tool = canonical_tool_id(name)
    if not tool:
        return False
    return tool in HARDWARE_TOOL_IDS or any(tool.startswith(p) for p in HARDWARE_TOOL_PREFIXES)


def is_owner_actor(actor: str) -> bool:
    a = (actor or "").strip().lower()
    return any(a == p or a.startswith(p + ":") for p in OWNER_ACTOR_PREFIXES)


def is_untrusted_actor(actor: str) -> bool:
    a = (actor or "").strip().lower()
    return any(a == p or a.startswith(p + ":") for p in UNTRUSTED_ACTOR_PREFIXES)
