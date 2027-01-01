"""Convergence controls for one agent turn."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from jaeger_contracts import ToolResult

from .inline_checks import inline_check
from .read_budget import ReadBudget
from .request_scope import requests_test_run
from .task_evidence import TaskEvidence
from .verification_commands import (
    missing_pytest,
    python_suite_file,
    shell_matches,
    test_command_key,
    test_output_confirmed,
    unittest_ran,
)

logger = logging.getLogger(__name__)

def _tool_call_signature(name: str, arguments: Mapping[str, Any] | None) -> str:
    """Hash tool name + canonical JSON arguments for repeating-cycle detection."""
    try:
        payload = json.dumps(dict(arguments or {}), sort_keys=True, default=str, separators=(",", ":"))
    except (TypeError, ValueError):
        payload = repr(arguments)
    digest = hashlib.sha1(f"{name}:{payload}".encode("utf-8", errors="replace")).hexdigest()[:12]
    return f"{name}:{digest}"


def _detect_call_cycle(sigs: list[str]) -> int:
    """Return repeating multi-call cycle period (2..4) when tail repeats without forward progress, else 0."""
    n = len(sigs)
    # Periods 2..4: 3 consecutive full cycles (e.g. A, B, A, B, A, B)
    for period in (2, 3, 4):
        need = period * 3
        if n >= need:
            tail = sigs[-need:]
            unit = tail[:period]
            if len(set(unit)) > 1 and tail == unit * 3:
                return period
    return 0


def _read_slice_key(args_map: Mapping[str, Any]) -> str:
    """Return a normalized line/offset slice tag so distinct file pages count as progress."""
    start, end = ReadBudget.extract_slice(args_map)
    if start is None and end is None:
        return ""
    return f"{start}:{end}"


_CODE_EDIT_TOOLS = frozenset({
    "write_file", "patch", "edit_file", "apply_patch", "notebook_edit", "append_file",
})
_VERIFY_TOOLS = frozenset({
    "terminal", "execute_code", "run_shell", "run_python", "bash", "shell", "exec_command", "browser_verify_local",
})
_UI_EXTENSIONS = frozenset({
    ".html", ".htm", ".css", ".scss", ".jsx", ".tsx", ".vue", ".svelte",
})
_SHELL_POLL_CMD_RE = re.compile(
    r"^\s*(?:(?:ls|ps|pgrep|pidof|cat|tail|head|stat|test|sleep|df|du|uptime|wc|grep|rg|find)\b|"
    r"ssh\s+\S+\s+['\"]?\s*(?:ls|ps|pgrep|pidof|cat|tail|head|stat|test|sleep|df|du|uptime|wc|grep)\b)",
    re.IGNORECASE,
)
_CODE_EXTENSIONS = frozenset({
    ".py", ".ts", ".tsx", ".js", ".jsx", ".rs", ".go", ".c", ".cpp", ".h", ".hpp", ".java", ".swift", ".rb",
})
_TEST_REQUEST = re.compile(
    r"\b(?:verify|run (?:the |these |its |your |all |unit |targeted )*(?:tests?|checks?|them)\b"
    r"|test (?:it|both|the (?:change|fix|result)))\b", re.IGNORECASE,
)
_SKIP_TESTS = re.compile(
    r"\b(?:(?:do not|don't|never) (?:run|test|verify)|(?:skip|without running) (?:the )?(?:tests?|checks?))\b",
    re.IGNORECASE,
)
_PASS_CLAIM = re.compile(
    r"\b(?:(?:tests?|checks?|suite) (?:all )?(?:pass(?:ed|es|ing)?|succeeded|green)|"
    r"(?:ran|passed) (?:the |all )?(?:tests?|checks?)|verified (?:with|using|by))\b", re.IGNORECASE,
)
_PRINT_PROBE = re.compile(r"^\s*(?:\S+/)?python(?:3(?:\.\d+)?)?\s+-c\s+.*\bprint\s*\(", re.DOTALL)


def _has_git_repo(workspace: Path | None) -> bool:
    if workspace is None:
        return True  # preserve legacy default when workspace is unspecified
    try:
        cur = workspace.expanduser().resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        logger.debug("Cannot inspect workspace (%s)", type(exc).__name__)
        return False
    for parent in (cur, *cur.parents):
        if (parent / ".git").exists():
            return True
    return False


class PostEditVerificationGuard:
    """Track direct test receipts after edits and offer a bounded verification reminder."""

    def __init__(self, *, max_nudges: int = 1, workspace: Path | None = None) -> None:
        self._max_nudges = max(0, int(max_nudges))
        self._workspace = workspace
        self.reset()

    def reset(self) -> None:
        self.mutated_files: list[str] = []
        self.needs_verification: bool = False
        self.last_test_failure: int | None = None
        self.inline_run: str | None = None
        self._failed_checks: dict[tuple[str, ...], int | None] = {}
        self._unstarted_python: set[tuple[str, ...]] = set()
        self._unstarted_pytest: set[tuple[str, ...]] = set()
        self.nudges_used: int = 0

    @property
    def has_unresolved_check(self) -> bool:
        return bool(self._failed_checks or self._unstarted_python or self._unstarted_pytest)

    def record_tool_result(
        self,
        tool_name: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        ok: bool = True,
        returncode: int | None = None,
        missing_python: bool = False,
        shell_receipt: ToolResult | None = None,
        allow_runner_change: bool = True,
    ) -> None:
        name = (tool_name or "").strip().lower()
        if self.mutated_files and (name in _VERIFY_TOOLS or name == "remote_exec"):
            args = arguments or {}
            command = str(args.get("command") or args.get("cmd") or "").strip()
            if name == "shell" and command in {"git diff", "git diff --stat", "git status", "git status --short"}:
                return
            key = test_command_key(name, args, self._workspace)
            status = returncode if type(returncode) is int else None
            self.inline_run = None
            if key and self._workspace and shell_receipt and not shell_matches(args, self._workspace, shell_receipt):
                key = None
            if not key and (check := inline_check(name, args, self._workspace, self.mutated_files, shell_receipt)):
                if ok and status == 0 and check.passed:
                    self._failed_checks.pop(check.key, None)
                    self.inline_run = check.label
                elif status:
                    self._failed_checks[check.key] = status
                self.last_test_failure = next(reversed(self._failed_checks.values()), None)
                self.needs_verification = not self.inline_run or self.has_unresolved_check
                return
            if key:
                directory, runner, *parameters = key
                if ok and status == 0 and shell_receipt and not test_output_confirmed(key[1:], shell_receipt):
                    # A skipped suite may exit successfully. Do not clear a prior failure.
                    self._failed_checks.setdefault(key, None)
                elif ok and status == 0:
                    self._failed_checks.pop(key, None)
                    self._unstarted_pytest.discard(key)
                    if runner in {"python", "python3"}:
                        self._unstarted_python.discard((directory, "python", *parameters))
                    if (
                        allow_runner_change and shell_receipt and (self._unstarted_python or self._unstarted_pytest)
                        and (target := python_suite_file(key, "unittest")) and unittest_ran(shell_receipt)
                    ):
                        # Only startup errors can be resolved by another runner.
                        # Genuine failures above still require the original command.
                        for pending in (self._unstarted_python, self._unstarted_pytest):
                            pending.difference_update({k for k in pending if python_suite_file(k, "pytest") == target})
                elif not ok and status == 127 and runner == "python" and missing_python:
                    # Shell lookup failed before the suite ran. The same suite may
                    # start under python3, but a real test failure remains binding.
                    self._unstarted_python.add(key)
                elif (
                    allow_runner_change and not ok and status == 1 and shell_receipt
                    and python_suite_file(key, "pytest") and missing_pytest(shell_receipt)
                ):
                    self._unstarted_pytest.add(key)
                else:
                    self._failed_checks[key] = status or None
                self.last_test_failure = next(reversed(self._failed_checks.values()), 1 if self._unstarted_pytest else None)
            self.needs_verification = not key or self.has_unresolved_check
            return
        if not ok or name not in _CODE_EDIT_TOOLS:
            return
        args = dict(arguments or {})
        raw_path = str(args.get("path") or args.get("file_path") or args.get("target") or "").strip()
        if name == "apply_patch" and not raw_path:
            # Multi-file patch always qualifies as a code edit
            self.inline_run = None
            self.needs_verification = True
            if "<patch>" not in self.mutated_files:
                self.mutated_files.append("<patch>")
            return
        lower = raw_path.lower()
        if any(lower.endswith(ext) for ext in _CODE_EXTENSIONS):
            self.inline_run = None
            self.needs_verification = True
            if raw_path not in self.mutated_files:
                self.mutated_files.append(raw_path)

    def maybe_nudge(self, *, has_verify_tool: bool = True) -> str | None:
        if not has_verify_tool or not self.needs_verification or self.nudges_used >= self._max_nudges:
            return None
        self.nudges_used += 1
        files = ", ".join(self.mutated_files[-5:]) or "code files"
        failure = (f"The previous test returned exit code {self.last_test_failure}. "
                   if self.last_test_failure is not None else "")
        if self._unstarted_python:
            failure += "The python executable was missing. If permitted, retry that same suite with python3. "
        inspect = "inspect `git diff` and " if _has_git_repo(self._workspace) else ""
        return (
            f"{failure}Changes to {files} lack a confirmed passing check. "
            f"If permitted, {inspect}run targeted tests directly, without pipes or chained commands. "
            "Respect the requested scope and any denied actions. Report what passed or remains unverified."
        )


_READ_TOOLS = frozenset({
    "read_file", "read_many_files", "search_files", "list_skill_dir", "glob", "repo_map",
    "search_offloaded_output", "list_tools", "describe_tool", "tool_search", "web_fetch",
})


class TaskConvergenceController:
    """Stage-aware behavioral budget & artifact convergence guard (localize -> edit -> verify -> report).

    Composes ``PostEditVerificationGuard`` with behavioral stall alarms:
      1. Read/search stall without any workspace edit or hypothesis test.
      2. Repeated edits (>=3) without running a targeted verification command.
      3. Consecutive shell/test failures (>=3) requiring strategy shift.
      4. Missing explicitly requested workspace output artifacts on candidate finish.
    """

    def __init__(
        self,
        prompt: str = "",
        *,
        max_read_stall: int = 8,
        max_untested_edits: int = 3,
        max_shell_failures: int = 3,
        max_finish_nudges: int = 2,
        workspace: Path | None = None,
        enable_self_critique: bool = True,
    ) -> None:
        self._max_read_stall = max(3, int(max_read_stall))
        self._max_untested_edits = max(2, int(max_untested_edits))
        self._max_shell_failures = max(2, int(max_shell_failures))
        self._max_finish_nudges = max(0, int(max_finish_nudges))
        self._workspace = workspace
        self._enable_self_critique = bool(enable_self_critique)
        self._verify_guard = PostEditVerificationGuard(max_nudges=1, workspace=workspace)
        self.reset(prompt)

    def reset(self, prompt: str = "") -> None:
        self._verify_guard.reset()
        self._skip_tests = bool(_SKIP_TESTS.search(prompt))
        self.test_run_requested = requests_test_run(prompt)
        self._inspect_run_pending = self.test_run_requested
        self._inspected_source = False
        self._check_requested = not self._skip_tests and bool(_TEST_REQUEST.search(prompt))
        self._individual_checks = bool(re.search(
            r"\b(?:one at a time|individually|separately|one by one|separate commands)\b", prompt, re.IGNORECASE,
        ))
        self._check_plan_given = False
        self._inline_hint_given = False
        self._print_probes = 0
        self._data_input = bool(re.search(r"\.(?:csv|tsv|jsonl?|ndjson|xlsx?|ya?ml)\b", prompt, re.IGNORECASE))
        self.evidence = TaskEvidence(prompt, self._workspace)
        self._allow_runner_change = not self.evidence.command and not re.search(r"\bpytest\b", prompt, re.IGNORECASE)
        self.expected_artifacts = self.evidence.names
        self.stage: str = "localize"
        self.read_calls_since_edit: int = 0
        self.repeated_read_calls: int = 0
        self.repeated_reads_after_alarm: int = 0
        self._seen_read_targets: set[tuple[str, str, str]] = set()
        self._recent_call_sigs: list[str] = []
        self._cycle_alarm_fired: bool = False
        self.cycle_repeats_after_alarm: int = 0
        self.edits_since_verify: int = 0
        self.shell_failures_in_row: int = 0
        self.finish_nudges_used: int = 0
        self.critic_nudges_used: int = 0
        self._mutated_ui_files: list[str] = []
        self._browser_verified: bool = False
        self._read_alarm_fired: bool = False
        self._edit_alarm_fired: bool = False
        self._shell_alarm_fired: bool = False
        self.poll_calls_in_row: int = 0
        self._last_poll: tuple[str, str] | None = None
        self._poll_alarm_fired: bool = False
        self.check_back_scheduled: bool = False
        self.calls_after_check_back: int = 0
        self.duplicate_check_back: bool = False

    @property
    def mutated_files(self) -> list[str]:
        return self._verify_guard.mutated_files

    @property
    def needs_verification(self) -> bool:
        return self._verify_guard.needs_verification

    @property
    def inline_run(self) -> str | None:
        if self.needs_verification or self.evidence.command:
            return None
        return self._verify_guard.inline_run

    def missing_test_result(self, answer: str) -> bool:
        """A passing requested command cannot clear another target's failure."""
        return self._verify_guard.has_unresolved_check or (
            self.needs_verification and not self.evidence.command
            and (self._check_requested or bool(_PASS_CLAIM.search(answer)))
        )

    @property
    def must_verify_now(self) -> bool:
        """Whether repeated untested edits require a verification-only next step."""
        return self._edit_alarm_fired and self.edits_since_verify >= self._max_untested_edits

    def _inspection_hint(
        self, name: str, arguments: Mapping[str, Any] | None, *, ok: bool, group_checks: bool,
    ) -> str | None:
        """Track explicit test requests and detect repeated manual probes."""
        if name in {"read_file", "read_many_files", "glob", "search_files", "repo_map"} and ok:
            self._inspected_source = True
        if name in _VERIFY_TOOLS or name.startswith("pty_") or name == "remote_exec":
            # Even a denied attempt is terminal for this reminder. Never replay it.
            self._inspect_run_pending = False
        # Consecutive prints of individual sample values do not establish a test result.
        # A change, new inspection, failed command or real test ends this streak.
        command = str((arguments or {}).get("command") or (arguments or {}).get("cmd") or "")
        if (
            group_checks and ok and not self._inline_hint_given and not self._verify_guard.has_unresolved_check
            and (name == "execute_code" or (name == "shell" and _PRINT_PROBE.match(command)))
            and "assert " in (command or str((arguments or {}).get("code") or ""))
        ):
            self._inline_hint_given = True
            return (
                "This inline run exited successfully, but I couldn't confirm its assertions against the edit. "
                "Avoid repeating it. Run an existing test directly if permitted. For a single Python file, "
                "import the edited module, assert a function result against an expected value and end with "
                "print('OK') as the only output. Otherwise report what remains unverified."
            )
        if group_checks and ok and name == "shell" and _PRINT_PROBE.match(command):
            self._print_probes += 1
            if self._print_probes == 3:
                return (
                    "Stop printing individual examples. Group the remaining cases into a single test "
                    "with assertions and run it directly if permitted. Otherwise report the verification gap."
                )
        else:
            self._print_probes = 0
        return None

    def record_tool_result(
        self,
        tool_name: str,
        arguments: Mapping[str, Any] | None = None,
        *,
        ok: bool = True,
        returncode: int | None = None,
        read_only: bool | None = None,
        unchanged: bool = False,
        verified_write: bool = False,
        has_edit_tool: bool = True,
        has_verify_tool: bool = True,
        verify_edits: bool = True,
        has_check_back: bool = False,
        missing_python: bool = False,
        shell_receipt: ToolResult | None = None,
        count_read_stall: bool = True,
    ) -> str | None:
        """Record one tool execution and return a strategy-shift hint if a stall alarm trips."""
        if unchanged:
            # Keep the call and authorization in the transcript, without
            # invalidating an earlier check or counting an additional edit.
            return None
        # The loop opts in explicitly. In ordinary chat a successful test is just
        # another tool result, so subsequent edits and follow-up steps stay available.
        if verify_edits:
            self._verify_guard.record_tool_result(
                tool_name, arguments, ok=ok, returncode=returncode, missing_python=missing_python,
                shell_receipt=shell_receipt, allow_runner_change=self._allow_runner_change,
            )
        name = (tool_name or "").strip().lower()
        group_checks = (
            verify_edits and self._check_requested and self.needs_verification
            and not self._individual_checks and has_verify_tool and not self.evidence.command
        )
        hint = self._inspection_hint(name, arguments, ok=ok, group_checks=group_checks)
        if hint:
            return hint
        if not ok or name not in _VERIFY_TOOLS | {"remote_exec"}:
            self._last_poll = None
            self.poll_calls_in_row = 0
            self._poll_alarm_fired = False
        if self.check_back_scheduled:
            self.calls_after_check_back += 1
            if name == "check_back":
                self.duplicate_check_back = True
                return (
                    "DUPLICATE CHECK-BACK: A check-back is already scheduled for this turn. "
                    "Stop calling tools and answer the user now."
                )

        if name == "check_back" and ok:
            self.check_back_scheduled = True
            self.poll_calls_in_row = 0
            return (
                "CHECK-BACK SCHEDULED: Stop polling and do NOT call check_back again in this turn. "
                "Summarize what is running and when you will check back, then reply to the user now."
            )

        if name in _CODE_EDIT_TOOLS and ok:
            raw_path = str((arguments or {}).get("path") or (arguments or {}).get("file_path") or "").strip()
            if raw_path and Path(raw_path).suffix.lower() in _UI_EXTENSIONS and raw_path not in self._mutated_ui_files:
                self._mutated_ui_files.append(raw_path)
            if raw_path and Path(raw_path).suffix.lower() in _UI_EXTENSIONS:
                self._browser_verified = False
            self.stage = "edit"
            self.read_calls_since_edit = 0
            self.repeated_read_calls = 0
            self.repeated_reads_after_alarm = 0
            self._seen_read_targets.clear()
            self._recent_call_sigs.clear()
            self._cycle_alarm_fired = False
            self.cycle_repeats_after_alarm = 0
            self.poll_calls_in_row = 0
            self._poll_alarm_fired = False
            if self.needs_verification:
                self.edits_since_verify += 1
            self.shell_failures_in_row = 0
            self._shell_alarm_fired = False
            if (
                has_verify_tool and not self._skip_tests
                and not self._edit_alarm_fired
                and self.edits_since_verify >= self._max_untested_edits
            ):
                self._edit_alarm_fired = True
                return (
                    f"STRATEGY SHIFT (edit -> verify): You made {self.edits_since_verify} code edits "
                    "without running a test/verification check. Pause editing, inspect `git diff`, "
                    "and run the narrowest targeted test now."
                )
            if group_checks and not self._check_plan_given:
                self._check_plan_given = True
                saved = (
                    "The requested source is already saved. Test it before rewriting it. "
                    if verified_write and self._workspace and self.evidence.names
                    and not self.missing_artifacts(self._workspace) else ""
                )
                data_check = (
                    "For supplied data, test the public function directly with records from the actual reader. "
                    "Check field types before any conversion in a caller. Verify outputs against the input. "
                    if self._data_input else ""
                )
                runner = (
                    "On macOS prefer python3 for Python unless the project specifies another runner. "
                    if sys.platform == "darwin" and any(f.endswith(".py") for f in self.mutated_files) else ""
                )
                return (
                    f"{saved}"
                    "Use existing tests for minimal fixes. Add tests only if needed and in scope. "
                    "Group normal and edge cases into one test run. "
                    "Check behavior against project or standard library conventions as well as your own examples. "
                    f"{data_check}{runner}Run the direct test command once. Avoid separate calls to print each input. "
                    "Respect file limits and denied actions."
                )
            return None

        if name in _VERIFY_TOOLS or name == "remote_exec":
            self.stage = "verify"
            self.edits_since_verify = 0
            self._edit_alarm_fired = False
            if name == "browser_verify_local" and ok:
                self._browser_verified = True
            if ok:
                args = dict(arguments or {})
                command = str(args.get("command") or args.get("code") or args.get("script") or "")
                is_poll_cmd = not self.mutated_files and bool(_SHELL_POLL_CMD_RE.search(command))
                self.shell_failures_in_row = 0
                self._shell_alarm_fired = False
                # Distinct inspections are not repeated status polls.
                # Rotating log/checkpoint sequence numbers must not evade the bound.
                signature = re.sub(r"\d+", "#", command.strip()) if is_poll_cmd else ""
                key = (name, signature) if is_poll_cmd else None
                if key != self._last_poll:
                    self.poll_calls_in_row = 0
                    self._poll_alarm_fired = False
                self._last_poll = key
                if is_poll_cmd:
                    self.poll_calls_in_row += 1
                    self.read_calls_since_edit += 1
                    if not self._poll_alarm_fired and self.poll_calls_in_row >= 3:
                        self._poll_alarm_fired = True
                        return (
                            f"STRATEGY SHIFT (polling loop): You ran {self.poll_calls_in_row} consecutive "
                            "repeated checks. Stop polling. Continue any independent authorized work now. "
                            + ("If only waiting remains, use `check_back` once if authorized."
                               if has_check_back else "If only waiting remains, report the blocker without promising a follow-up.")
                        )
                else:
                    self.poll_calls_in_row = 0
                    self._poll_alarm_fired = False
                    self.read_calls_since_edit = 0
                    self.repeated_read_calls = 0
                    self._seen_read_targets.clear()
                    self._read_alarm_fired = False
            else:
                self.shell_failures_in_row += 1
                if not self._shell_alarm_fired and self.shell_failures_in_row >= self._max_shell_failures:
                    self._shell_alarm_fired = True
                    return (
                        f"STRATEGY SHIFT (repeated failures): {self.shell_failures_in_row} consecutive "
                        "command failures. Re-read the exact traceback/error and inspect the failing "
                        "file directly instead of retrying similar commands."
                    )
            return None

        if read_only is True or (read_only is None and name in _READ_TOOLS):
            # Track repeating tool-call cycles (1..4 period) before blunt read-count checks.
            sig = _tool_call_signature(name, arguments)
            self._recent_call_sigs.append(sig)
            if len(self._recent_call_sigs) > 16:
                self._recent_call_sigs = self._recent_call_sigs[-16:]
            cycle_period = _detect_call_cycle(self._recent_call_sigs)
            if cycle_period > 0:
                if not self._cycle_alarm_fired:
                    self._cycle_alarm_fired = True
                    return (
                        f"STRATEGY SHIFT (repeating tool cycle, period={cycle_period}): "
                        "You are repeating the exact same read/search call sequence without forward progress. "
                        "Stop repeating these calls, change your approach, or synthesize your answer from the evidence already gathered."
                    )
                self.cycle_repeats_after_alarm += 1
            if count_read_stall:
                self.read_calls_since_edit += 1
                args_map = arguments if isinstance(arguments, Mapping) else {}
                target_key = str(
                    args_map.get("path")
                    or args_map.get("file_path")
                    or args_map.get("query")
                    or args_map.get("pattern")
                    or args_map.get("url")
                    or args_map.get("command")
                    or ""
                ).strip()
                read_sig = (name, target_key, _read_slice_key(args_map))
                if read_sig in self._seen_read_targets:
                    self.repeated_read_calls += 1
                    if self._read_alarm_fired:
                        self.repeated_reads_after_alarm += 1
                else:
                    self._seen_read_targets.add(read_sig)
            if (
                not self._read_alarm_fired
                and not self.mutated_files
                and self.read_calls_since_edit >= self._max_read_stall
            ):
                self._read_alarm_fired = True
                if has_edit_tool:
                    return (
                        f"STRATEGY SHIFT: You have made {self.read_calls_since_edit} read/search/fetch calls "
                        "without acting or answering. Either apply your targeted edit now or synthesize "
                        "what you already verified and answer the user directly."
                    )
                return (
                    f"STRATEGY SHIFT: You have made {self.read_calls_since_edit} read/search/fetch calls "
                    "in this turn. Stop exploring and synthesize a direct answer from the evidence already gathered."
                )
        elif ok:
            # A successful action is progress even when it is not a source-code edit.
            # Reset the exploration streak for personal-assistant and device tools.
            self.read_calls_since_edit = 0
            self.repeated_read_calls = 0
            self.repeated_reads_after_alarm = 0
            self._seen_read_targets.clear()
            self._recent_call_sigs.clear()
            self._cycle_alarm_fired = False
            self.cycle_repeats_after_alarm = 0
            self._read_alarm_fired = False
        return None

    def force_synthesis_reason(
        self,
        workspace: Path | str | None = None,
        *,
        allow_continue_after_verify: bool = False,
    ) -> str | None:
        """Stop after verified completion, scheduled check-back yield, or polling/exploration stall."""
        if self._print_probes >= 6:
            return "repeated individual print commands after a reminder, without a confirmed passing test"
        if self.duplicate_check_back or (self.check_back_scheduled and self.calls_after_check_back >= 2):
            return "a check_back is already scheduled for this turn; stop foreground polling and hand control back to the user"
        if self.poll_calls_in_row >= 5:
            return f"made {self.poll_calls_in_row} consecutive shell/remote polling calls without advancing or answering"
        if (
            not allow_continue_after_verify
            and self.mutated_files and not self.needs_verification and not self._individual_checks
            and not self.missing_artifacts(workspace)
            and not (self.evidence.command and self.evidence.assessment().get("error"))
        ):
            if self.inline_run:
                return (
                    "inline assertions passed on the edited module. Describe only the cases checked "
                    "and any remaining gaps. Do not claim a full suite ran"
                )
            return (
                "a successful targeted test command followed the last code edit. "
                "Report the specific check that passed and any remaining gaps"
            )
        if self._cycle_alarm_fired and self.cycle_repeats_after_alarm >= 1:
            return (
                "detected a repeating tool-call cycle without forward progress after the strategy-shift warning; "
                "synthesizing from evidence already gathered"
            )
        if allow_continue_after_verify:
            hard_distinct_limit = max(32, self._max_read_stall * 4)
            read_stalled = (
                self.repeated_read_calls >= self._max_read_stall
                or self.read_calls_since_edit >= hard_distinct_limit
            )
        else:
            # Catch unproductive repetition after warning early while respecting the 2x read-stall ceiling.
            hard_distinct_limit = self._max_read_stall * 2
            read_stalled = (
                self.repeated_reads_after_alarm >= 2
                or self.read_calls_since_edit >= hard_distinct_limit
            )
        if self._read_alarm_fired and read_stalled:
            return (
                f"made {self.read_calls_since_edit} consecutive read-only calls ({self.repeated_read_calls} repeated) "
                "without taking an action or answering after the convergence warning"
            )
        return None

    def missing_artifacts(self, workspace: Path | str | None) -> list[str]:
        return self.evidence.missing(workspace)

    def maybe_finish_nudge(
        self,
        *,
        workspace: Path | str | None = None,
        has_verify_tool: bool = True,
        has_edit_tool: bool = True,
        verify_edits: bool = True,
        has_browser_verify: bool = False,
        has_shell: bool = True,
    ) -> str | None:
        """Check missing requested artifacts, unverified code edits, and multi-file self-critique."""
        if self.finish_nudges_used >= self._max_finish_nudges:
            return None
        repair = self.evidence.repair_hint(workspace, has_edit_tool, has_verify_tool)
        if repair:
            self.finish_nudges_used += 1
            return repair
        if (
            self._inspect_run_pending and self._inspected_source and not self.mutated_files
            and has_verify_tool and has_shell and not self.evidence.command
        ):
            self._inspect_run_pending = False
            self.finish_nudges_used += 1
            return (
                "The user requested a test run. Reading the source did not execute it. "
                "If permitted, use shell to run the relevant tests directly and report the result. "
                "Preserve the requested scope. If blocked, explain why without claiming a run."
            )
        # The user's exact check (which may be a custom script) has its own stricter receipt.
        verify_nudge = self._verify_guard.maybe_nudge(
            has_verify_tool=has_verify_tool and verify_edits and not self.evidence.command and not self._skip_tests,
        )
        if verify_nudge:
            self.finish_nudges_used += 1
            return verify_nudge
        critique = self._maybe_self_critique_nudge(
            verify_edits=verify_edits,
            has_verify_tool=has_verify_tool,
            has_browser_verify=has_browser_verify,
        )
        if critique:
            self.critic_nudges_used += 1
            self.finish_nudges_used += 1
            return critique
        self.stage = "report"
        return None

    def _maybe_self_critique_nudge(
        self,
        *,
        verify_edits: bool,
        has_verify_tool: bool,
        has_browser_verify: bool,
    ) -> str | None:
        """Bounded 1-shot pre-finish critique for multi-file builds or unverified UI edits."""
        if not self._enable_self_critique or self.critic_nudges_used > 0 or self._skip_tests or not verify_edits:
            return None
        needs_ui_check = bool(self._mutated_ui_files) and has_browser_verify and not self._browser_verified
        multi_file_build = len(self.mutated_files) >= 2 and has_verify_tool
        if not needs_ui_check and not multi_file_build:
            return None
        if needs_ui_check:
            ui_list = ", ".join(self._mutated_ui_files[:4])
            return (
                f"PRE-FINISH CRITIQUE (UI): You edited UI files ({ui_list}) without running "
                "`browser_verify_local`. Run `browser_verify_local` on the local URL or HTML file now to confirm "
                "zero console/page errors and zero desktop/mobile horizontal overflow, then review your diff "
                "against every user requirement before reporting completion."
            )
        files = ", ".join(self.mutated_files[:5])
        return (
            f"PRE-FINISH CRITIQUE: Before concluding this multi-file change ({files}), review your edits "
            "against every requirement and edge case in the user's prompt. If any gap, dead code, or untested "
            "edge case remains, fix and verify it now; otherwise report the concise verified result."
        )
