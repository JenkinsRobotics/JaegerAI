"""Deterministic, runner-generated verification receipts for coding turns.

Separates `unit_tests_passed`, `health_checks_passed`, and `live_verified` from
model prose so Jaeger can never report an unexecuted or mocked test as live-verified.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .verification_commands import direct_test_command

_EDIT_TOOLS = frozenset({
    "write_file", "patch", "edit_file", "apply_patch", "notebook_edit", "append_file",
})
_SHELL_TOOLS = frozenset({"shell", "run_shell", "terminal", "bash", "exec_command"})
_HEALTH_RE = re.compile(
    r"\b(?:check_health\.py|ruff\s+check|mypy\b|flake8\b|eslint\b|jaeger\s+verify\b|check_layering)\b",
    re.IGNORECASE,
)
_TYPECHECK_RE = re.compile(
    r"\b(?:tsc\b|typecheck\b|vite\s+build\b|npm\s+run\s+build\b|pnpm\s+run\s+build\b|bun\s+run\s+build\b)",
    re.IGNORECASE,
)
_LIVE_PROBE_RE = re.compile(
    r"(?:/health\b|/api/status\b|jaeger\s+(?:update|doctor|status)\b|verify_api_contracts\.py|127\.0\.0\.1:\d+|localhost:\d+)",
    re.IGNORECASE,
)
_COMMIT_RE = re.compile(r"\b(?:commit|git_commit)\s*[=:]\s*([0-9a-f]{7,40})\b", re.IGNORECASE)


def classify_command_kind(tool_name: str, args: Mapping[str, Any], workspace: Path | None) -> str:
    """Classify a verification command strictly by its actual argv/text."""
    cmd = str(args.get("command") or args.get("cmd") or "").strip()
    if not cmd:
        return "other"
    if _LIVE_PROBE_RE.search(cmd):
        return "live_probe"
    if _HEALTH_RE.search(cmd):
        return "health"
    if _TYPECHECK_RE.search(cmd):
        return "typecheck"
    if direct_test_command(tool_name, args, workspace) or re.search(r"\b(?:pytest|vitest|unittest|cargo\s+test|go\s+test)\b", cmd):
        return "test"
    return "other"


@dataclass
class TurnVerificationReceipt:
    """Machine-generated audit trail for one AgentLoop turn."""

    workspace: Path | None = None
    edited_files: list[str] = field(default_factory=list)
    commands_run: list[dict[str, Any]] = field(default_factory=list)
    _edit_epoch: int = 0
    _last_test_pass_epoch: int = -1
    _last_health_pass_epoch: int = -1
    _last_typecheck_pass_epoch: int = -1
    _last_live_pass_epoch: int = -1
    _has_unresolved_test_failure: bool = False
    _live_commit: str | None = None

    def record_tool(
        self,
        tool_name: str,
        arguments: Mapping[str, Any] | None,
        *,
        ok: bool,
        returncode: int | None = None,
        output: str = "",
        unchanged: bool = False,
    ) -> None:
        name = (tool_name or "").strip().lower()
        args = dict(arguments or {})
        if name in _EDIT_TOOLS and ok and not unchanged:
            self._edit_epoch += 1
            raw_path = str(args.get("path") or args.get("file_path") or args.get("target") or "").strip() or "<patch>"
            if raw_path not in self.edited_files:
                self.edited_files.append(raw_path)
            return

        if name not in _SHELL_TOOLS:
            return
        cmd = str(args.get("command") or args.get("cmd") or "").strip()
        if not cmd:
            return
        kind = classify_command_kind(name, args, self.workspace)
        exit_code = returncode if isinstance(returncode, int) else (0 if ok else 1)
        passed = bool(ok and exit_code == 0)
        self.commands_run.append({
            "command": cmd[:240],
            "kind": kind,
            "exit_code": exit_code,
            "ok": passed,
            "edit_epoch": self._edit_epoch,
        })
        if kind == "test":
            if passed:
                self._last_test_pass_epoch = self._edit_epoch
                self._has_unresolved_test_failure = False
            else:
                self._has_unresolved_test_failure = True
        elif kind == "health" and passed:
            self._last_health_pass_epoch = self._edit_epoch
        elif kind == "typecheck" and passed:
            self._last_typecheck_pass_epoch = self._edit_epoch
        elif kind == "live_probe":
            self._last_live_pass_epoch = self._edit_epoch if passed and returncode == 0 else -1
            match = _COMMIT_RE.search(output or "")
            self._live_commit = match.group(1) if match and self.probe_command_succeeded else None

    @property
    def unit_tests_passed(self) -> bool:
        return (
            not self._has_unresolved_test_failure
            and self._last_test_pass_epoch >= self._edit_epoch
            and self._last_test_pass_epoch >= 0
        )

    @property
    def health_checks_passed(self) -> bool:
        return self._last_health_pass_epoch >= self._edit_epoch and self._last_health_pass_epoch >= 0

    @property
    def typecheck_passed(self) -> bool:
        return self._last_typecheck_pass_epoch >= self._edit_epoch and self._last_typecheck_pass_epoch >= 0

    @property
    def live_verified(self) -> bool:
        # Legacy field. Shell text is never an independent feature witness.
        # Only a separate, scoped acceptance runner may certify user outcomes.
        return False

    @property
    def probe_command_succeeded(self) -> bool:
        return self._last_live_pass_epoch >= self._edit_epoch and self._last_live_pass_epoch >= 0

    @property
    def unverified_edits(self) -> list[str]:
        if not self.edited_files:
            return []
        if self.unit_tests_passed or self.health_checks_passed or self.typecheck_passed:
            return []
        return list(self.edited_files)

    def to_dict(self) -> dict[str, Any]:
        return {
            "edited_files": list(self.edited_files),
            "commands_run": list(self.commands_run),
            "unit_tests_passed": self.unit_tests_passed,
            "health_checks_passed": self.health_checks_passed,
            "typecheck_passed": self.typecheck_passed,
            "live_verified": self.live_verified,
            "live_commit": None,
            "probe_command_succeeded": self.probe_command_succeeded,
            "probe_reported_commit": self._live_commit if self.probe_command_succeeded else None,
            "unverified_edits": self.unverified_edits,
        }


__all__ = ["TurnVerificationReceipt", "classify_command_kind"]
