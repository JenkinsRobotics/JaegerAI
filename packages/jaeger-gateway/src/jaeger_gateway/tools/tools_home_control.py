"""Home Control domain tool pack (HomeKit / HomeClaw lighting & desk lamp)."""

from __future__ import annotations

from typing import Any

from . import ToolRegFn


def register_home_control_tools(runtime: Any, reg: ToolRegFn) -> None:
    reg(
        "apple_home",
        (
            "Apple Home & Apple Shortcuts integration on macOS: inspect Apple Home / HomeClaw bridge status, "
            "list or run native Apple Shortcuts (scenes & home actions), trigger HomeClaw addon setup/connect, "
            "or run homeclaw-cli commands. When the HomeClaw MCP addon is enabled in Settings → Integrations, "
            "prefer the connected mcp:homeclaw:homekit_* tools for full deep room, device, scene, rename, "
            "and automation management."
        ),
        {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["status", "list_shortcuts", "run_shortcut", "setup", "cli"],
                },
                "name": {"type": "string", "description": "Shortcut name for run_shortcut."},
                "input_text": {"type": "string", "description": "Optional text input for run_shortcut."},
                "setup_action": {
                    "type": "string",
                    "enum": ["install", "launch", "connect", "disable"],
                    "description": "Action when action='setup'.",
                },
                "cli_args": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Arguments passed to homeclaw-cli when action='cli'.",
                },
                "approved": {
                    "type": "boolean",
                    "default": False,
                    "description": "Explicit owner approval required for locks, garage doors, alarms, or destructive removals.",
                },
            },
            "required": ["action"],
        },
        lambda args: runtime._apple_home_tool(args),
        read_only=False,
        source="jaeger-macos",
    )
    reg(
        "desk_light",
        "Inspect the automatic Droid indicator. It lights only during concurrent webcam and unmuted microphone capture.",
        {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["status"],
                    "description": "Read the most recent verified power state.",
                },
            },
            "required": ["action"],
        },
        lambda args: runtime._desk_light_tool(args),
        read_only=True,
        source="jaeger-macos",
    )
