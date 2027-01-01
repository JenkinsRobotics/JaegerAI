"""Attribute a shell receipt to one direct test command, without executing it."""

from __future__ import annotations

import logging
import re
import shlex
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from jaeger_contracts import ToolResult
from jaeger_tools.process_evidence import process_input_sha256

logger = logging.getLogger(__name__)

_SHELL_TOOLS = frozenset({"shell", "run_shell", "terminal", "bash", "exec_command"})
_NO_TESTS = frozenset({
    "-h", "--help", "--version", "--collect-only", "--collectonly", "--co", "--dry-run", "--no-run",
    "--fixtures", "--fixtures-per-test", "--setup-plan", "--markers", "--list-reporters",
    "--list", "--listtests", "--list-tests", "--if-present", "--passwithnotests", "--showconfig",
})
_PYTHON = re.compile(r"python(?:3(?:\.\d+)?)?")
_SAME_DIRECTORY = re.compile(r"^cd[ \t]+\./?[ \t]*&&[ \t]*")
_MERGE_STDERR = re.compile(r"(?<!\\)[ \t]+2>&1\Z")
_SCRIPT = re.compile(r"(?:test(?:[._-].+)?|.+[._-](?:test|spec))\.(?:py|sh|[cm]?js)")
_NO_PYTEST = re.compile(
    r"\[stderr\]\n(?:/(?:[^/:\r\n]+/)*)?python(?:3(?:\.\d+)?)?: No module named pytest"
)
_UNITTEST_REPORT = re.compile(r"(?:^|\n)-{70}\nRan (\d{1,9}) tests? in \d+(?:\.\d+)?s\n\n([^\n]*)")
_UNITTEST_OK = re.compile(r"OK(?: \(skipped=(\d{1,9})\))?")


def python_suite_file(key: tuple[str, ...], module: str) -> tuple[str, str] | None:
    """Map only a single, unfiltered Python suite to its file in the command's cwd."""
    directory, interpreter, *args = key
    if interpreter not in {"python", "python3"} or args[:2] != ["-m", module]:
        return None
    targets = [arg for arg in args[2:] if arg not in {"-v", "-q", "--verbose", "--quiet"}]
    if len(targets) != 1:
        return None
    target = targets[0]
    if target.endswith(".py"):
        target = target.removeprefix("./")[:-3]
    elif module == "unittest":
        target = target.replace(".", "/")
    else:
        return None
    if not all(part.isidentifier() for part in target.split("/")):
        return None
    return directory, target + ".py"


def missing_pytest(result: ToolResult) -> bool:
    """Only Python's sole startup diagnostic qualifies, never an import or collection error."""
    return (
        not result.ok and not result.truncated and (result.metadata or {}).get("process_diagnostic") is True
        and bool(_NO_PYTEST.fullmatch((result.output or "").strip()))
    )


def unittest_ran(result: ToolResult, *, require_report: bool = True) -> bool:
    """A script can run several suites and exit zero even when one failed."""
    if not result.ok or result.truncated:
        return False
    text = (result.output or "").strip()
    end = None
    for report in _UNITTEST_REPORT.finditer(text):
        passed = _UNITTEST_OK.fullmatch(report[2])
        if not passed or int(report[1]) <= int(passed[1] or 0):
            return False
        end = report.end()
    return not require_report if end is None else end == len(text)


def test_output_confirmed(argv: tuple[str, ...], result: ToolResult) -> bool:
    """For a unittest run, require the runner's summary as well as a zero exit."""
    if argv[:2] == ("uv", "run"):
        argv = argv[2:]
    if not argv or not _PYTHON.fullmatch(Path(argv[0]).name):
        return True
    args = argv[1:]
    while args and args[0] in {"-B", "-u", "-I"}:
        args = args[1:]
    module = args[:2] == ("-m", "unittest")
    if module or (args and args[0].endswith(".py")):
        # Plain assertion scripts need no unittest footer. If they do print
        # a runner report, it is evidence even without '-m unittest'.
        return result.tool_name == "shell" and unittest_ran(result, require_report=module)
    return True


def shell_matches(args: Mapping[str, Any], workspace: Path | None, result: ToolResult) -> bool:
    """Do not credit a different approved command or working directory to this request."""
    if result.tool_name != "shell":
        return False
    if "process_input_sha256" not in (result.metadata or {}):
        # External shell tools may only report the runner result.
        return True
    if not workspace:
        return False
    try:
        cwd = workspace / Path(str(args.get("cwd") or ".")).expanduser()
        command = str(args.get("command") or args.get("cmd") or "")
        return result.metadata["process_input_sha256"] == process_input_sha256(cwd, command)
    except (ValueError, RuntimeError, OSError) as exc:
        logger.debug("Could not match shell receipt to workspace (%s)", type(exc).__name__)
        return False


def _project_cwd(raw: str, workspace: Path | None) -> bool:
    if raw in {"", ".", "./"}:
        return True
    if workspace is None:
        return False
    try:
        root = Path(workspace).resolve()
        directory = (root / Path(raw).expanduser()).resolve()
        return directory.is_relative_to(root) and directory.is_dir()
    except (OSError, RuntimeError, ValueError) as exc:
        logger.debug("Cannot attribute check to project (%s)", type(exc).__name__)
        return False


def _test_runner(argv: list[str]) -> bool:
    if argv[:2] == ["uv", "run"]:
        argv = argv[2:]
    if not argv or "-V" in argv or any(arg.lower().split("=", 1)[0] in _NO_TESTS for arg in argv):
        return False
    executable = Path(argv[0]).name
    args = argv[1:]
    if executable in {"pytest", "vitest", "tsc", "mypy", "ruff"}:
        return True
    if executable == "jaeger" and args[:1] == ["verify"]:
        return True
    if _PYTHON.fullmatch(executable):
        while args and args[0] in {"-B", "-u", "-I"}:
            args = args[1:]
        if args[:1] == ["-m"]:
            return len(args) > 1 and args[1] in {"pytest", "unittest", "mypy", "ruff"}
        if args and Path(args[0]).name in {"check_health.py", "verify_api_contracts.py"}:
            return True
    elif executable == "node" and args[:1] == ["--test"]:
        return True
    elif executable in {"npm", "pnpm", "yarn", "bun"}:
        return args[:1] == ["test"] or args[:2] in (["run", "test"], ["run", "typecheck"], ["run", "build"], ["run", "lint"])
    elif executable in {"cargo", "go", "swift", "dotnet", "mvn", "gradle", "gradlew"}:
        return args[:1] == ["test"]
    elif executable not in {"node", "sh", "bash"}:
        return False
    return bool(args and _SCRIPT.fullmatch(Path(args[0]).name))


def direct_test_command(name: str, args: Mapping[str, Any], workspace: Path | None) -> bool:
    return test_command_key(name, args, workspace) is not None


def test_command_key(
    name: str, args: Mapping[str, Any], workspace: Path | None,
) -> tuple[str, ...] | None:
    """Identify one test in its actual working directory from a shell receipt."""
    # The shell treats whitespace in a directory name literally.
    cwd = str(args.get("cwd") or "")
    if name not in _SHELL_TOOLS or not _project_cwd(cwd, workspace):
        return None
    command = str(args.get("command") or args.get("cmd") or "").strip()
    # A literal 'cd . &&' cannot change the test directory or hide a failed
    # test behind another command. A single trailing stderr merge preserves
    # the command's exit status. Keep rejecting pipelines and file redirects.
    command = _SAME_DIRECTORY.sub("", command, count=1)
    command = _MERGE_STDERR.sub("", command, count=1)
    # Jaeger already sets this in workspace_shell_env. Accept the exact redundant
    # assignment, never arbitrary environment overrides or a shell wrapper.
    command = re.sub(r"^PYTHONDONTWRITEBYTECODE=1[ \t]+", "", command, count=1)
    if not command or any(char in command for char in "\n\r;&|<>()`$"):
        return None
    try:
        argv = shlex.split(command)
        if not _test_runner(argv):
            return None
        return (str((workspace / Path(cwd).expanduser()).resolve()) if workspace else ".", *argv)
    except (OSError, RuntimeError, ValueError):
        logger.debug("Cannot attribute a malformed test command")
        return None
