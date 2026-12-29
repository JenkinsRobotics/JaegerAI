"""User-configurable lifecycle shell hooks (`PreToolUse`, `PostToolUse`, `UserPromptSubmit`, `Stop`, `SessionStart`).

Compatible with Claude Code / Hermes stdin/stdout JSON hook conventions:
- Config lives in ``~/.jaeger/hooks.json`` and/or ``<workspace>/.jaeger/hooks.json``.
- Event JSON is piped on stdin.
- On ``PreToolUse``: exit code ``2`` or stdout JSON ``{"decision": "block", "reason": "..."}``
  blocks the tool call cleanly and returns the hook's reason to the agent.
- Cross-platform (Windows PowerShell/cmd, macOS/Linux /bin/sh) with bounded timeouts.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from jaeger_contracts import ToolResult

from .turn import TurnContext
import logging

logger = logging.getLogger(__name__)

VALID_HOOK_EVENTS = frozenset({"PreToolUse", "PostToolUse", "UserPromptSubmit", "Stop", "SessionStart"})


@dataclass(frozen=True)
class ShellHookRule:
    event: str
    command: str
    matcher: str = ""  # Optional regex matched against tool_name
    timeout_s: float = 10.0
    fail_closed: bool = False

    def matches(self, tool_name: str = "") -> bool:
        if not self.matcher:
            return True
        try:
            return bool(re.search(self.matcher, tool_name or "", re.IGNORECASE))
        except re.error:
            return self.matcher.lower() in (tool_name or "").lower()


@dataclass(frozen=True)
class HookOutcome:
    blocked: bool = False
    reason: str = ""
    stdout: str = ""
    returncode: int = 0


def load_shell_hooks(*config_paths: Path) -> list[ShellHookRule]:
    """Load lifecycle shell hook rules from one or more JSON config files."""
    rules: list[ShellHookRule] = []
    for raw_p in config_paths:
        p = Path(raw_p)
        if not p.is_file():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            logger.debug("load_shell_hooks: suppressed %s: %s", type(exc).__name__, exc, exc_info=True)
            continue
        if not isinstance(data, Mapping):
            continue
        root = data.get("hooks") if isinstance(data.get("hooks"), Mapping) else data
        if not isinstance(root, Mapping):
            continue
        for event_name, entries in root.items():
            if event_name not in VALID_HOOK_EVENTS or not isinstance(entries, list):
                continue
            for entry in entries:
                if not isinstance(entry, Mapping):
                    continue
                cmd = str(entry.get("command") or "").strip()
                if not cmd:
                    continue
                try:
                    timeout_s = max(1.0, min(float(entry.get("timeout_s") or 10.0), 60.0))
                except (TypeError, ValueError):
                    timeout_s = 10.0
                rules.append(
                    ShellHookRule(
                        event=event_name,
                        command=cmd,
                        matcher=str(entry.get("matcher") or "").strip(),
                        timeout_s=timeout_s,
                        fail_closed=bool(entry.get("fail_closed", False)),
                    )
                )
    return rules


def run_shell_hook(
    rule: ShellHookRule,
    payload: Mapping[str, Any],
    *,
    cwd: Path | None = None,
) -> HookOutcome:
    """Execute one lifecycle shell hook with JSON payload on stdin."""
    if sys.platform == "win32":
        ps = shutil.which("pwsh") or shutil.which("powershell")
        argv = [ps, "-NoProfile", "-Command", rule.command] if ps else ["cmd", "/c", rule.command]
    else:
        argv = ["/bin/sh", "-c", rule.command]
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("PYTHONHOME", "__PYVENV_LAUNCHER__")
    }
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["JAEGER_HOOK_EVENT"] = rule.event
    try:
        proc = subprocess.run(
            argv,
            input=json.dumps(dict(payload), ensure_ascii=False, default=str),
            cwd=str(cwd) if cwd and cwd.is_dir() else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=rule.timeout_s,
            env=env,
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("run_shell_hook: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
        if rule.fail_closed:
            return HookOutcome(blocked=True, reason=f"Hook failed (fail_closed): {exc}", returncode=-1)
        return HookOutcome(blocked=False, reason=str(exc), returncode=-1)

    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()

    # Exit code 2 is the standard Claude Code / Hermes blocking signal
    if proc.returncode == 2:
        return HookOutcome(blocked=True, reason=err or out or "Blocked by hook (exit 2)", stdout=out, returncode=2)

    if out.startswith("{"):
        try:
            parsed = json.loads(out)
            if isinstance(parsed, dict):
                decision = str(parsed.get("decision") or "").strip().lower()
                if decision in ("block", "deny") or parsed.get("continue") is False:
                    reason = str(parsed.get("reason") or parsed.get("stopReason") or "Blocked by hook").strip()
                    return HookOutcome(blocked=True, reason=reason, stdout=out, returncode=proc.returncode)
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)

    if proc.returncode != 0 and rule.fail_closed:
        return HookOutcome(
            blocked=True,
            reason=err or out or f"Hook exited with code {proc.returncode}",
            stdout=out,
            returncode=proc.returncode,
        )
    return HookOutcome(blocked=False, stdout=out, returncode=proc.returncode)


class ShellHookMiddleware:
    """AgentLoop middleware running configured PreToolUse and PostToolUse shell hooks."""

    def __init__(
        self,
        rules: Sequence[ShellHookRule],
        *,
        workspace: Path | None = None,
    ) -> None:
        self._rules = list(rules)
        self._workspace = workspace

    def on_model_call(
        self,
        ctx: TurnContext,
        call_next: Callable[[TurnContext], Mapping[str, Any]],
    ) -> Mapping[str, Any]:
        return call_next(ctx)

    def fire_event(self, event: str, payload: Mapping[str, Any]) -> list[HookOutcome]:
        outcomes: list[HookOutcome] = []
        for rule in self._rules:
            if rule.event != event:
                continue
            if not rule.matches(str(payload.get("tool_name") or "")):
                continue
            outcomes.append(run_shell_hook(rule, {"event": event, **dict(payload)}, cwd=self._workspace))
        return outcomes

    def on_tool_call(
        self,
        ctx: TurnContext,
        tool_name: str,
        arguments: Mapping[str, Any],
        call_next: Callable[[str, Mapping[str, Any]], ToolResult],
    ) -> ToolResult:
        pre_payload = {
            "event": "PreToolUse",
            "session_id": ctx.session_id,
            "step": ctx.step,
            "tool_name": tool_name,
            "arguments": dict(arguments),
        }
        for rule in self._rules:
            if rule.event == "PreToolUse" and rule.matches(tool_name):
                res = run_shell_hook(rule, pre_payload, cwd=self._workspace)
                if res.blocked:
                    return ToolResult(
                        tool_name=tool_name,
                        ok=False,
                        error=f"[hook:PreToolUse] {res.reason}",
                        metadata={"blocked_by_hook": True},
                    )

        result = call_next(tool_name, arguments)

        post_payload = {
            "event": "PostToolUse",
            "session_id": ctx.session_id,
            "step": ctx.step,
            "tool_name": tool_name,
            "arguments": dict(arguments),
            "ok": result.ok,
            "output_preview": (result.output or "")[:1200],
            "error": result.error or "",
        }
        for rule in self._rules:
            if rule.event == "PostToolUse" and rule.matches(tool_name):
                run_shell_hook(rule, post_payload, cwd=self._workspace)

        return result


__all__ = [
    "HookOutcome",
    "ShellHookMiddleware",
    "ShellHookRule",
    "VALID_HOOK_EVENTS",
    "load_shell_hooks",
    "run_shell_hook",
]
