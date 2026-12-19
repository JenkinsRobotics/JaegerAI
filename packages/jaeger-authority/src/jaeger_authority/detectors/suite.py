# Adapted from Hermes Agent (NousResearch/hermes-agent, MIT): approval/detection/
# See THIRD_PARTY_NOTICES.md and licenses/Hermes-Agent-MIT.txt.
"""Composable, replaceable shell-evasion detector suite for jaeger-authority."""

from __future__ import annotations

import re

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Literal, Mapping, Protocol, Sequence, runtime_checkable

from .fetch_exec import DownloadThenRunMatcher
from .patterns import (
    _PipeRemoteToShellMatcher,
    _SHELL_NAMES_RE,
    detect_dangerous_command,
    detect_hardline_command,
    hardline_scan_incomplete,
)
from .remote_vcs import detect_remote_writes
from .self_repo_guard import detect_self_repo_git_mutation
from .sudo_stdin import check_sudo_stdin_guard
from .variation_selectors import _HIDDEN_VARIATION_SELECTOR_RE

Severity = Literal["deny", "require_approval"]


@dataclass(frozen=True)
class DetectorFinding:
    """Normalized finding returned by any ShellDetector."""

    detector: str
    severity: Severity
    reason: str
    pattern_key: str = ""


@runtime_checkable
class ShellDetector(Protocol):
    """Protocol for pluggable, replaceable shell command detectors."""

    @property
    def name(self) -> str: ...

    def detect(
        self,
        command: str,
        *,
        context: Mapping[str, Any] | None = None,
    ) -> DetectorFinding | None: ...


class VariationSelectorDetector:
    """Detect hidden Unicode variation selectors (VS1-VS16 / VS17-VS256) used to smuggle text."""

    name = "variation_selectors"

    def detect(
        self,
        command: str,
        *,
        context: Mapping[str, Any] | None = None,
    ) -> DetectorFinding | None:
        if command and _HIDDEN_VARIATION_SELECTOR_RE.search(command):
            return DetectorFinding(
                detector=self.name,
                severity="deny",
                reason="Hidden Unicode variation selector smuggling detected in shell command.",
                pattern_key="variation_selectors",
            )
        return None


class SudoStdinDetector:
    """Block sudo -S / sudo --stdin password guessing when no sudo password is configured."""

    name = "sudo_stdin"

    def __init__(
        self,
        *,
        sudo_password_configured: Callable[[], bool] | None = None,
    ) -> None:
        self._sudo_password_configured = sudo_password_configured

    def detect(
        self,
        command: str,
        *,
        context: Mapping[str, Any] | None = None,
    ) -> DetectorFinding | None:
        if not command:
            return None
        blocked, desc = check_sudo_stdin_guard(
            command,
            sudo_password_configured=self._sudo_password_configured,
        )
        if blocked:
            return DetectorFinding(
                detector=self.name,
                severity="deny",
                reason=desc or "sudo password guessing via stdin (sudo -S/--stdin)",
                pattern_key="sudo_stdin",
            )
        return None


class FetchExecDetector:
    """Detect same-command download-then-execute chains (curl/wget to file then run)."""

    name = "fetch_exec"

    def __init__(self, *, shell_names_re: str = _SHELL_NAMES_RE) -> None:
        self._matcher = DownloadThenRunMatcher(shell_names_re)

    def detect(
        self,
        command: str,
        *,
        context: Mapping[str, Any] | None = None,
    ) -> DetectorFinding | None:
        if not command:
            return None
        match = self._matcher.search(command)
        if match is not None:
            return DetectorFinding(
                detector=self.name,
                severity="deny",
                reason="Same-command download-then-execute chain detected (curl/wget -> execute).",
                pattern_key="fetch_exec",
            )
        return None




class PipeLauncherDetector:
    """Detect remote-fetch piped into a shell through launcher wrappers (sudo/env/timeout/nohup)."""

    name = "pipe_launchers"

    def __init__(self) -> None:
        self._matcher = _PipeRemoteToShellMatcher()

    def detect(
        self,
        command: str,
        *,
        context: Mapping[str, Any] | None = None,
    ) -> DetectorFinding | None:
        if not command:
            return None
        if self._matcher.search(command) is not None:
            return DetectorFinding(
                detector=self.name,
                severity="deny",
                reason="Remote script piped into shell via launcher wrapper detected.",
                pattern_key="pipe_launchers",
            )
        return None


class HardlineShellDetector:
    """Run the full Hermes hardline shell-evasion detector suite.

    Covers wrapper peeling (env -S, xargs, sudo, nohup, timeout), ANSI-C quoting,
    pipe-to-shell launchers, heredoc carriers, shell obfuscation, destructive hardlines,
    and parser-budget exhaustion (fail-closed).
    """

    name = "hardline_shell"

    def detect(
        self,
        command: str,
        *,
        context: Mapping[str, Any] | None = None,
    ) -> DetectorFinding | None:
        if not command:
            return None
        is_hardline, desc = detect_hardline_command(command)
        if is_hardline:
            return DetectorFinding(
                detector=self.name,
                severity="deny",
                reason=desc or "Hardline shell safety/evasion rule triggered.",
                pattern_key="hardline_shell",
            )
        if hardline_scan_incomplete(command):
            return DetectorFinding(
                detector=self.name,
                severity="deny",
                reason="Shell command exceeded parser budget or nesting depth (fail-closed).",
                pattern_key="parser_budget",
            )
        return None


class SelfRepoGuardDetector:
    """Detect Git operations that would rewrite the live source checkout."""

    name = "self_repo_guard"

    def __init__(self, *, source_root: Path | str | None = None) -> None:
        self._source_root = Path(source_root) if source_root is not None else None

    def detect(
        self,
        command: str,
        *,
        context: Mapping[str, Any] | None = None,
    ) -> DetectorFinding | None:
        if not command:
            return None
        ctx = context or {}
        root = ctx.get("self_repo_root", self._source_root)
        cwd = ctx.get("cwd") or ctx.get("workspace")
        if root is None:
            return None
        blocked, msg = detect_self_repo_git_mutation(
            command,
            str(cwd) if cwd is not None else None,
            source_root=Path(root),
        )
        if blocked:
            return DetectorFinding(
                detector=self.name,
                severity="require_approval",
                reason=msg or "Git mutation targeting live source checkout requires approval.",
                pattern_key="self_repo_guard",
            )
        return None


class RemoteVcsDetector:
    """Detect remote repository writes (git push, gh pr/issue/release mutations)."""

    name = "remote_vcs"

    def detect(
        self,
        command: str,
        *,
        context: Mapping[str, Any] | None = None,
    ) -> DetectorFinding | None:
        if not command:
            return None
        matches = detect_remote_writes(command)
        if matches:
            first = matches[0]
            key = first[0] if isinstance(first, tuple) and len(first) >= 1 else "remote_vcs"
            desc = first[1] if isinstance(first, tuple) and len(first) >= 2 else str(first)
            return DetectorFinding(
                detector=self.name,
                severity="require_approval",
                reason=desc or "Remote VCS write requires explicit approval.",
                pattern_key=str(key),
            )
        return None


class DangerousPatternDetector:
    """Full Hermes dangerous-command pattern matcher (require_approval tier)."""

    name = "dangerous_patterns"

    _PY_INLINE_RE = re.compile(r"(?:^|[|;&\s])(?:[^\s|;&]*/)?python(?:3(?:\.\d+)?)?(?:\s+-[a-zA-Z]+)*\s+-c\b", re.IGNORECASE)
    _PY_DANGEROUS_CALL_RE = re.compile(
        r"\b(?:os\.(?:system|popen|exec\w*|spawn\w*|remove|unlink|rmdir|chmod|chown)"
        r"|subprocess|shutil\.rmtree|ctypes|socket|urllib|requests|httpx|exec\s*\(|eval\s*\(|compile\s*\(|__import__|open\s*\()",
        re.IGNORECASE,
    )
    _SAFE_TMP_RM_RE = re.compile(r"^\s*rm\s+-[a-zA-Z]*[rf][a-zA-Z]*\s+/tmp/[A-Za-z0-9][A-Za-z0-9._-]*/?\s*$")

    def detect(
        self,
        command: str,
        *,
        context: Mapping[str, Any] | None = None,
    ) -> DetectorFinding | None:
        if not command:
            return None
        is_dangerous, key, desc = detect_dangerous_command(command)
        if is_dangerous:
            if (
                desc == "script execution via -e/-c flag"
                and self._PY_INLINE_RE.search(command)
                and not self._PY_DANGEROUS_CALL_RE.search(command)
            ):
                return None
            if desc == 'delete in root path' and self._SAFE_TMP_RM_RE.match(command):
                return None
            return DetectorFinding(
                detector=self.name,
                severity="require_approval",
                reason=desc or "Dangerous shell command detected.",
                pattern_key=key or "dangerous_patterns",
            )
        return None


class ShellDetectorSuite:
    """Composable, immutable-style registry of replaceable ShellDetector instances."""

    def __init__(self, detectors: Sequence[ShellDetector]) -> None:
        self._detectors: tuple[ShellDetector, ...] = tuple(detectors)

    @property
    def detectors(self) -> tuple[ShellDetector, ...]:
        return self._detectors

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(d.name for d in self._detectors)

    def with_detector(self, detector: ShellDetector) -> ShellDetectorSuite:
        """Return a new suite with detector appended (or replacing one with the same name)."""
        kept = [d for d in self._detectors if d.name != detector.name]
        kept.append(detector)
        return ShellDetectorSuite(kept)

    def without_detector(self, name: str) -> ShellDetectorSuite:
        """Return a new suite excluding any detector named name."""
        return ShellDetectorSuite([d for d in self._detectors if d.name != name])

    def scan(
        self,
        command: str,
        *,
        context: Mapping[str, Any] | None = None,
    ) -> list[DetectorFinding]:
        """Run every detector and return all findings in registration order."""
        findings: list[DetectorFinding] = []
        for det in self._detectors:
            hit = det.detect(command, context=context)
            if hit is not None:
                findings.append(hit)
        return findings

    def first_hit(
        self,
        command: str,
        *,
        context: Mapping[str, Any] | None = None,
        severity: Severity | None = None,
    ) -> DetectorFinding | None:
        """Return the first matching finding (optionally filtered by severity)."""
        for det in self._detectors:
            hit = det.detect(command, context=context)
            if hit is not None and (severity is None or hit.severity == severity):
                return hit
        return None


def default_evasion_suite(
    *,
    sudo_password_configured: Callable[[], bool] | None = None,
    self_repo_root: Path | str | None = None,
) -> ShellDetectorSuite:
    """Default high-signal shell-evasion suite wired into DestructiveAndEvasionInspector."""
    return ShellDetectorSuite(
        (
            VariationSelectorDetector(),
            SudoStdinDetector(sudo_password_configured=sudo_password_configured),
            FetchExecDetector(),
            PipeLauncherDetector(),
            HardlineShellDetector(),
            SelfRepoGuardDetector(source_root=self_repo_root),
            DangerousPatternDetector(),
        )
    )


__all__ = [
    "DangerousPatternDetector",
    "DetectorFinding",
    "FetchExecDetector",
    "HardlineShellDetector",
    "PipeLauncherDetector",
    "RemoteVcsDetector",
    "SelfRepoGuardDetector",
    "Severity",
    "ShellDetector",
    "ShellDetectorSuite",
    "SudoStdinDetector",
    "VariationSelectorDetector",
    "default_evasion_suite",
]
