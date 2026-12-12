"""Use the ordinary project PTY tools with a dedicated lifetime on restricted turns."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from jaeger_contracts import ToolResult
from jaeger_tools import PtySessionManager, ToolRegistry, ToolSpec


def register_offline_terminal(
    rt: Any,
    registry: ToolRegistry,
    workspace: Path,
    session_id: str,
    scope: str,
    sandbox: Any,
) -> None:
    """Never share these processes with the desktop terminal or a subsequent turn."""
    if (
        not session_id
        or scope not in ("offline", "loopback")
        or not getattr(sandbox, "workspace_only", False)
    ):
        return
    if scope == "offline" and getattr(sandbox, "allow_loopback", False):
        return
    if not all(
        rt.tools.get_spec("pty_" + name) for name in ("start", "read", "send", "stop")
    ):
        return
    manager = PtySessionManager(workspace, sandbox=sandbox)
    registry.offline_terminal = manager
    register_project_terminal(registry, manager)


def close_offline_terminal(registry: ToolRegistry) -> None:
    manager = getattr(registry, "offline_terminal", None)
    if manager is not None:
        manager.shutdown()
        registry.offline_terminal = None


def register_project_terminal(scoped: ToolRegistry, pty: PtySessionManager) -> None:
    def _pty_spec(
        name: str,
        description: str,
        schema: Mapping[str, Any],
        handler: Any,
        *,
        read_only: bool = False,
    ) -> None:
        def _wrapped(args: Mapping[str, Any]) -> ToolResult:
            try:
                return ToolResult(
                    name,
                    True,
                    output=json.dumps(handler(args), ensure_ascii=False, indent=2),
                )
            except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
                return ToolResult(name, False, error=str(exc))

        scoped.register(
            ToolSpec(
                name=name,
                description=description,
                schema=schema,
                handler=_wrapped,
                read_only=read_only,
                tier="read_only" if read_only else "write_local",
                source="jaeger-tools",
            )
        )

    _pty_spec(
        "pty_start",
        "Start an interactive PTY command or local background server inside the workspace.",
        {
            "type": "object",
            "properties": {
                "command": {"type": "string"},
                "cwd": {"type": "string"},
                "initial_wait_s": {"type": "number", "default": 0.25},
            },
            "required": ["command"],
        },
        lambda args: pty.start(
            str(args["command"]),
            cwd=args.get("cwd"),
            initial_wait_s=float(args.get("initial_wait_s") or 0.25),
        ),
    )
    _pty_spec(
        "pty_send",
        "Send stdin input to a live interactive PTY session and read new output.",
        {
            "type": "object",
            "properties": {
                "pty_id": {"type": "string"},
                "data": {"type": "string"},
                "enter": {"type": "boolean", "default": True},
                "wait_s": {"type": "number", "default": 0.25},
            },
            "required": ["pty_id", "data"],
        },
        lambda args: pty.send(
            str(args["pty_id"]),
            str(args["data"]),
            enter=bool(args.get("enter", True)),
            wait_s=float(args.get("wait_s") or 0.25),
        ),
    )
    _pty_spec(
        "pty_read",
        "Read unread output and status from a live PTY session. Read-only.",
        {
            "type": "object",
            "properties": {
                "pty_id": {"type": "string"},
                "wait_s": {"type": "number", "default": 0.1},
            },
            "required": ["pty_id"],
        },
        lambda args: pty.read(
            str(args["pty_id"]), wait_s=float(args.get("wait_s") or 0.1)
        ),
        read_only=True,
    )
    _pty_spec(
        "pty_stop",
        "Stop a PTY session cleanly and return final output and exit code.",
        {
            "type": "object",
            "properties": {"pty_id": {"type": "string"}},
            "required": ["pty_id"],
        },
        lambda args: pty.stop(str(args["pty_id"])),
    )
