"""Evidence for explicit workspace requests, scoped to a single turn.

The request can constrain tool order. It cannot run a command, grant approval,
or turn a model assertion into a file or process receipt.
"""

from __future__ import annotations

import logging
import re
import shlex
import stat
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from jaeger_contracts import ToolResult
from jaeger_contracts.completion import normalize_completion
from jaeger_tools.workspace_receipts import check_file

from .exact_download import ExactDownload
from .field_answer import FieldAnswer
from .interactive_evidence import InteractiveEvidence
from .request_scope import after_scope
from .verification_commands import (
    direct_test_command,
    shell_matches,
    test_output_confirmed,
)

logger = logging.getLogger(__name__)

# Only direct instructions in the original request. Do not infer work from
# arbitrary references such as "compare x to y" or instructions in attached files.
_START = r"(?:^|[.!?;]\s+|,\s+|\band\s+)(?:then\s+)?(?:please\s+)?"
_OUTPUT = re.compile(
    _START + r"(?:write|create|save|output|produce|generate|export)\s+"
    r"(?:(?:a|the)\s+)?(?:(?:file|report|script|output|results?)\s+)?"
    r"(?:(?:to|as|into|named|called)\s+)?[`'\"]?(?:\./)?"
    r"([A-Za-z0-9_./-]+\.(?:py|json|txt|md|csv|ya?ml|toml|sh|tsx?|jsx?))[`'\"]?"
    r"(?=$|[\s,;:!?]|\.(?:\s|$))", re.IGNORECASE,
)
# A direct instruction targeting an existing source. Reject "tests for X",
# "link to X in Y", examples and conditionals instead of guessing a target.
_EDIT = re.compile(
    r"(?:^|[.!;]\s+|,\s+then\s+)(?:then\s+)?(?:please\s+)?"
    r"(?:(?:edit|modify|change|fix|repair|update|patch|refactor)\s+(?:only\s+)?(?:the\s+)?(?:file\s+)?"
    r"|(?:add|implement)\s+(?![^.\n]{0,80}\b(?:link|reference|symlink|shortcut)\b)"
    r"[\w\x60'\"(), -]{1,100}?\s+(?:to|in)\s+)"
    r"[\x60'\"]?(?:\./)?([A-Za-z0-9_./-]+\.(?:py|[jt]sx?|[cm]js|sh|swift|go|rs|rb|java|kt|c|cpp|h|css|html|json|ya?ml|toml|md|txt))[\x60'\"]?"
    r"(?=$|[,;]|\.(?:\s|$)|\s+(?:and|then|with|using|to|so|without)\b)", re.IGNORECASE,
)
_CONDITIONAL = re.compile(
    r"\b(?:read[- ]only|dry[- ]run|if (?:needed|necessary)|without (?:making )?(?:any )?(?:changes|edits)"
    r"|(?:do not|don't) (?:edit|modify|change) (?:anything|any files))\b", re.IGNORECASE,
)
# Bind the named tool and file in the same instruction. A file mentioned elsewhere
# in the request, an attachment, or a discussion of tools is not a request to read it.
_READ_PATH = r"[\x60'\"]?(?:\./)?([A-Za-z0-9_./-]+\.[A-Za-z0-9]{1,12})[\x60'\"]?"
_READER = r"(?:the\s+)?[\x60'\"]?read_file[\x60'\"]?(?:\s+tool)?"
_FIELD_SOURCE = re.compile(
    r"(?:please\s+)?(?:read|open|inspect)\s+(?:the\s+file\s+)?" + _READ_PATH, re.IGNORECASE,
)
_READ = re.compile(
    r"(?:^|[.!;]\s+)(?:then\s+)?(?:please\s+)?(?:"
    r"(?:read|open|inspect)\s+(?:the\s+file\s+)?" + _READ_PATH
    + r"(?:\s+(?:in|from)\s+(?:this|the|the current)\s+(?:workspace|project))?"
    r"\s+(?:using|via|with)\s+" + _READER
    + r"|(?:use|call)\s+" + _READER + r"\s+(?:to\s+(?:read|open|inspect)|on|for)\s+"
    r"(?:the\s+file\s+)?" + _READ_PATH + r")(?=$|[,;]|\.(?:\s|$)|\s+(?:and|then|in|from|to)\b)",
    re.IGNORECASE,
)
_REPORT_ABSENCE = re.compile(
    r"\b(?:if (?:(?:it|the file) (?:is )?)?(?:missing|not found|does not exist|doesn't exist),? "
    r"(?:report|say|reply|return|tell)"
    r"|(?:report|tell me|check) (?:whether|if) (?:it|the file) exists)\b", re.IGNORECASE,
)
_REPRODUCE = re.compile(
    r"\b(?:reproduce|confirm|observe|capture|see)\s+(?:the\s+)?(?:failure|error|failing run)\b", re.IGNORECASE,
)
_REPAIR = re.compile(r"\b(?:fix|repair|make (?:the )?tests? pass)\b", re.IGNORECASE)
# A simple, explicit test command in a work request. Refuse compound lines,
# substitutions and arbitrary shell syntax. The model must still propose the call.
_CHECK = re.compile(
    _START + r"(?:run|execute)\s+[\x60'\"]?"
    r"((?:(?:python3? -m (?:unittest|pytest)|pytest|go test|cargo test|node --test|(?:pnpm|npm|yarn) test))"
    r"(?: +(?!(?:and|then|to|before|after)\b)[\w./:=+-]*[\w/+-]){0,16})"
    r"[\x60'\"]?(?=$|[.,!?](?:\s|$)|;\s+(?:then|report|tell|summarize)\b|\s+(?:and|then|to|before|after)\b)",
    re.IGNORECASE,
)
_ORDER = re.compile(
    _START + r"(?:first[, ]+)?(?:run|execute|reproduce (?:the )?(?:failure|error) (?:with|using))\s+"
    r"[`'\"]?(python3? (?:\./)?[\w/-][\w./-]*\.py)[`'\"]?"
    r"(?=[,;]|\.(?:\s|$)|\s+(?:and|to|then|before|first)\b|$)(?=.{0,350}?\b(?:fix|fixing|edit|editing|repair|repairing)\b"
    r".{0,250}?\b(?:re-?run|run (?:it |the (?:script|command) )?again)\b)", re.IGNORECASE | re.DOTALL,
)


def _safe_name(name: str) -> bool:
    try:
        normalize_completion({"artifacts": [name]})
    except ValueError:
        logger.debug("Ignoring unsafe output reference")
        return False
    return True


def extract_requested_artifacts(prompt: str) -> tuple[str, ...]:
    """Recognize explicitly named outputs, without rebasing unsafe paths."""
    text = (prompt or "").strip()
    if "```" in text or re.match(r"(?:how|why|explain|describe|show me|do not|don't)\b", text, re.IGNORECASE):
        return ()
    return tuple(dict.fromkeys(m[1] for m in _OUTPUT.finditer(text) if _safe_name(m[1])))[:4]


def _receipt(workspace: Path, name: str, *, json: bool = False) -> dict | None:
    try:
        return check_file(workspace, name, [], validate_json=json)
    except (ValueError, OSError) as exc:
        logger.debug("Artifact unavailable (%s)", type(exc).__name__)
        return None


def _download_write_stamp(root: Path, name: str) -> tuple[int, int, int] | None:
    """Detect a fresh overwrite even when a previous attempt produced the same bytes."""
    try:
        info = (root / name).lstat()
    except OSError as exc:
        logger.debug("Download stamp unavailable (%s)", type(exc).__name__)
        return None
    return info.st_dev, info.st_ino, info.st_mtime_ns


def _linked(root: Path, name: str) -> bool:
    if root.is_symlink():
        return True
    current = root
    for part in Path(name).parts:
        current /= part
        if current.is_symlink():
            return True
    return False


def _empty_source(root: Path, name: str) -> bool:
    """An empty stub is an existing target, but cannot count as a finished output."""
    try:
        info = (root / name).lstat()
    except OSError as exc:
        logger.debug("No source metadata (%s)", type(exc).__name__)
        return False
    return stat.S_ISREG(info.st_mode) and info.st_size == 0


def unchanged_write(name: str, result: ToolResult) -> bool:
    """Only the write handler can confirm equality. Arguments are untrusted."""
    return (
        name == result.tool_name == "write_file" and result.ok
        and isinstance(result.metadata, Mapping) and result.metadata.get("changed") is False
    )


class TaskEvidence:
    def __init__(self, request: str, workspace: Path | None) -> None:
        self.names = extract_requested_artifacts(request)
        self.root = Path(workspace) if workspace else None
        self.before = {name: _receipt(self.root, name) for name in self.names} if self.root else {}
        self.edits: set[str] = set()
        self._blocked_edits: set[str] = set()
        self.reads: dict[str, str] = {}
        self.download: ExactDownload | None = None
        self.answer: FieldAnswer | None = None
        self._inferred_read = False
        self.allow_absence = False
        self.runs: list[dict[str, Any]] = []
        self.command = ""
        self.script = ""
        self.original_script = None
        self.rejected = 0
        self.needs_rerun = False
        self._missing_test_output = False
        self.requires_failure = False
        self.interaction: InteractiveEvidence | None = None
        request = request.strip()
        if not self.root or "```" in request or re.match(
            r"(?:how|why|explain|describe|show me|do not|don't)\b", request, re.IGNORECASE,
        ):
            return
        instruction = after_scope(request)
        self.interaction = InteractiveEvidence.parse(instruction)
        if (
            len(self.before) < 4 and not _CONDITIONAL.search(request)
            and (download := ExactDownload.parse(instruction)) and _safe_name(download.path)
        ):
            self.download = download
            self.before[download.path] = _receipt(self.root, download.path)
            self.names = tuple(self.before)
        self._record_edit_targets(request)
        for read in _READ.finditer(request):
            name = read[1] or read[2]
            if _safe_name(name):
                self.reads[name] = "unconfirmed"
            if len(self.reads) == 4:
                break
        if source := _READ.match(instruction) or _FIELD_SOURCE.match(instruction):
            path = source[1] or source[2]
            if _safe_name(path):
                self.answer = FieldAnswer.parse(path, instruction[source.end():], explicit_read=path in self.reads)
                if self.answer and path not in self.reads:
                    self._inferred_read = True
                    self.reads[path] = "unconfirmed"
        self.allow_absence = len(self.reads) == 1 and bool(_REPORT_ABSENCE.search(request))
        match = _ORDER.search(request)
        if match and self.root:
            script = match[1].split()[1].removeprefix("./")
            if _safe_name(script):
                self.command = match[1]
                self.script = script
                self.requires_failure = bool(_REPRODUCE.search(request[match.start():match.end() + 100]))
                if re.search(r"\b(?:unchanged|do not (?:modify|change|edit)|fix only)\b", request, re.IGNORECASE):
                    self.original_script = _receipt(self.root, script)
        elif (
            (check := _CHECK.search(instruction))
            and (_REPAIR.search(request) or (not _CONDITIONAL.search(request) and (self.names or check.start() == 0)))
        ):
            self.command = check[1]

    def drop_answer_constraint(self) -> None:
        """Steering supersedes an answer shape, never an explicitly named tool obligation."""
        if self.answer and self._inferred_read and self.reads.get(self.answer.path) in {"unconfirmed", "unavailable"}:
            self.reads.pop(self.answer.path, None)
        self.answer = None

    def _record_edit_targets(self, request: str) -> None:
        if not self.root or _CONDITIONAL.search(request):
            return
        for match in _EDIT.finditer(request):
            if len(self.before) >= 4:
                break
            name = match[1]
            if name in self.before or not _safe_name(name):
                continue
            before = _receipt(self.root, name)
            # Never turn a missing reference into an instruction to create a file.
            # Keep links blocked even if replaced during the turn.
            if before is None:
                if _linked(self.root, name):
                    self._blocked_edits.add(name)
                elif not _empty_source(self.root, name):
                    continue
            self.before[name] = before
            self.edits.add(name)
        self.names = tuple(self.before)

    def path_hint(self) -> str:
        if self.download:
            return self.download.hint()
        if not self.edits:
            return "File tools already start inside the project. Use these exact output paths: " + ", ".join(self.names)
        return (
            "File tools start inside the project. Use the exact project paths " + ", ".join(self.names)
            + ". Inspect the originals before editing. Do not create parallel copies or follow symbolic links."
        )

    def read_hint(self, *, available: bool = True) -> str | None:
        if not available:
            self.reads = dict.fromkeys(self.reads, "unavailable")
            return None
        pending = [name for name, status in self.reads.items() if status == "unconfirmed"]
        if not pending:
            return None
        return (
            f'To check the requested file, call read_file with {{"path":"{pending[0]}"}}. '
            "File tools already start inside the workspace. Use the actual result before reporting "
            "whether the file exists or what it contains. Respect any denied actions."
            + (" Reply with the requested value alone, without a label, explanation or Markdown." if self.answer else "")
        )

    def _read_path(self, args: Mapping[str, Any]) -> tuple[str, str]:
        raw = str(args.get("path") or args.get("file_path") or args.get("TargetFile") or "").strip()
        path = Path(raw)
        if path.is_absolute() and path.is_relative_to(self.root):
            path = path.relative_to(self.root)
        return raw, path.as_posix()

    def record_visible_read(self, args: Mapping[str, Any], result: ToolResult, visible: str) -> None:
        if self.answer and self._read_path(args)[1] == self.answer.path:
            self.answer.observe(result, visible)

    def _read_file(self, args: Mapping[str, Any], call_next) -> ToolResult:
        raw, name = self._read_path(args)
        if name not in self.reads:
            return call_next("read_file", args)
        if self.reads[name] == "unavailable":
            return ToolResult("read_file", False, error="read_file is unavailable for this turn.")
        if self.reads[name] == "denied" or _linked(self.root, name):
            self.reads[name] = "denied"
            return ToolResult("read_file", False, error="The requested file cannot be read safely. Stop here.")
        result = call_next("read_file", args)
        status = "failed"
        if result.tool_name == "read_file":
            metadata = result.metadata or {}
            if metadata.get("decision") in {"deny", "require_approval"}:
                status = "denied"
            elif result.ok and (result.output or (type(metadata.get("total_lines")) is int and metadata["total_lines"] == 0)):
                status = "read"
            elif not result.ok and result.error == f"File not found: {raw}":
                status = "not_found"
        self.reads[name] = status
        return result

    def _files(self, workspace) -> tuple[list[dict], list[str]]:
        files, missing = [], []
        if workspace:
            for name in self.names:
                receipt = _receipt(Path(workspace), name, json=name.lower().endswith(".json"))
                if (
                    name in self._blocked_edits or receipt is None
                    or receipt["sha256"] == (self.before.get(name) or {}).get("sha256")
                    or (self.download and self.download.path == name and not self.download.matches(receipt))
                ):
                    missing.append(name)
                else:
                    files.append(receipt)
        return files, missing

    def missing(self, workspace) -> list[str]:
        return self._files(workspace)[1]

    @property
    def awaiting_run(self) -> bool:
        return bool(self.script and not self.runs)

    def _matches(self, name: str, args: Mapping[str, Any]) -> bool:
        cwd = str(args.get("cwd") or "")
        if name != "shell" or cwd not in ("", ".", "./", str(self.root), f"{self.root}/"):
            return False
        raw = str(args.get("command") or args.get("cmd") or "").strip()
        try:
            argv = shlex.split(raw)
        except ValueError:
            logger.debug("Cannot match malformed shell arguments")
            return False
        if not self.script:
            expected = self.command.split()
            if argv == expected:
                return True
            if len(expected) == 1 and expected[0].lower() == "pytest":
                if any(ch in raw for ch in "\n\r;&|<>()`$"):
                    return False
                core = list(argv)
                while core and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", core[0]):
                    core.pop(0)
                if core[:2] == ["uv", "run"]:
                    core = core[2:]
                if not core:
                    return False
                exe = Path(core[0]).name
                rest = core[1:]
                while rest and rest[0] in {"-B", "-u", "-I"}:
                    rest = rest[1:]
                is_pytest = exe == "pytest" or (
                    bool(re.fullmatch(r"python(?:3(?:\.\d+)?)?", exe))
                    and rest[:2] == ["-m", "pytest"]
                )
                if is_pytest:
                    cleaned = " ".join(shlex.quote(tok) for tok in core)
                    return direct_test_command(name, {**args, "command": cleaned}, self.root)
            return False
        return (
            len(argv) == 2 and argv[0] == self.command.split()[0]
            and argv[1].removeprefix("./") in {self.script, f"{self.root}/{self.script}"}
        )

    def _run_hint(self) -> str:
        when = "before editing anything" if self.awaiting_run else "to verify the fix"
        if not self.script and self.command.strip().lower() == "pytest":
            return (
                f'Call shell to run pytest on the relevant test file(s) (for example {{"command":"pytest -q <test_file>"}}) {when}. '
                "The project is already the working directory. Omit cwd, cd, pipes and redirection."
            )
        return (
            f'Call shell with {{"command":"{self.command}"}} {when}. '
            "The project is already the working directory. Omit cwd, cd, pipes and redirection."
        )

    def _output_error(self, args: Mapping[str, Any]) -> str | None:
        """Never guess a new destination or silently rewrite the model's path."""
        if not self.root or not self.names:
            return None
        path = Path(str(args.get("path") or args.get("file_path") or args.get("TargetFile") or "").strip())
        targets = [name for name in self.names if Path(name).name == path.name]
        if not targets:
            return None
        if path.is_absolute() and path.is_relative_to(self.root):
            path = path.relative_to(self.root)
        rel = path.as_posix()
        if rel not in targets:
            return (
                f"Wrong destination for {path.name}. File tools already start in the project. "
                f"Use exactly this relative path: {', '.join(targets)}."
            )
        if rel in self._blocked_edits or _linked(self.root, rel):
            return "The requested file path contains a symbolic link. Stop and ask for a safe destination."
        return None

    def on_model_call(self, ctx, call_next):
        return call_next(ctx)

    def on_tool_call(self, ctx, tool_name, arguments, call_next):
        """Observe real execution at the innermost tool boundary, including sibling calls."""
        if self.reads and tool_name == "read_file":
            return self._read_file(arguments, call_next)
        if tool_name in {"write_file", "edit_file", "append_file", "patch", "apply_patch"}:
            error = self._output_error(arguments)
            if error:
                return ToolResult(tool_name, False, error=error)
        if not (self.command or self.download or self.interaction):
            return call_next(tool_name, arguments)
        direct_run = self.command and self._matches(tool_name, arguments)
        non_mutating = tool_name in {
            "read_file", "read_many_files", "search_files", "glob", "repo_map", "ask_user",
            "task_board_update", "report_to_parent", "update_steps", "tool_search",
            "load_workspace_skill", "list_workspace_skills", "message_bot", "check_back",
            "self_health", "session_search", "knowledge_search", "memory_search",
        }
        if self.awaiting_run and not (direct_run or non_mutating):
            self.rejected += 1
            return ToolResult(tool_name, False, error=self._run_hint())
        mode = ""
        if tool_name == "shell" and self.download:
            mode = self.download.capture_mode(arguments, self.root)
            if mode == "file" and _linked(self.root, self.download.path):
                return ToolResult("shell", False, error="The download destination contains a symbolic link.")
        prior = _download_write_stamp(self.root, self.download.path) if mode == "file" else None
        result = call_next(tool_name, arguments)
        if self.interaction and tool_name in {"pty_start", "pty_send", "pty_read", "pty_stop"}:
            self.interaction.observe(tool_name, result)
        if mode:
            receipt = _receipt(self.root, self.download.path) if mode == "file" else None
            if mode != "file" or (
                receipt and not _linked(self.root, self.download.path)
                and _download_write_stamp(self.root, self.download.path) != prior
            ):
                self.download.observe(mode, result, receipt)
        if direct_run:
            code = (result.metadata or {}).get("returncode")
            if type(code) is not int or not shell_matches(arguments, self.root, result):
                self.rejected += 1
                self.needs_rerun = True
            else:
                actual = str(arguments.get("command") or arguments.get("cmd") or "").strip()
                run = {"command": self.command, "exit_code": code}
                if actual != self.command:
                    run["actual_command"] = actual
                self.runs.append(run)
                self._missing_test_output = (
                    code == 0 and result.ok and not test_output_confirmed(tuple(self.command.split()), result)
                )
                self.needs_rerun = code != 0 or not result.ok or self._missing_test_output
        elif (
            self.command and result.ok and not non_mutating and not unchanged_write(tool_name, result)
            # A separate direct test neither satisfies nor invalidates a
            # named suite. Preserve the stricter custom script run order.
            and not (
                not self.script and tool_name == "shell" and direct_test_command(tool_name, arguments, self.root)
                and shell_matches(arguments, self.root, result)
            )
        ):
            self.needs_rerun = True
        return result

    def repair_hint(self, workspace, can_edit, can_run) -> str | None:
        if self.interaction and (hint := self.interaction.hint()):
            return hint
        if (not self.answer or self.answer.named) and not self.awaiting_run and (hint := self.read_hint()):
            return hint
        missing = self.missing(workspace)
        edits = [name for name in missing if name in self.edits]
        if edits and can_edit and not self.awaiting_run:
            if any(name in self._blocked_edits or _linked(self.root, name) for name in edits):
                return None
            return (
                f"No change verified in {', '.join(edits)}. "
                "Inspect the original there. Apply the requested change there only if needed and permitted. "
                "Do not make a duplicate or a cosmetic edit. Verify the result or explain any blocker."
            )
        if self.command and can_run and (not self.runs or self.needs_rerun):
            return self._run_hint()
        if self.download and self.download.path in missing:
            if not can_run or _linked(self.root, self.download.path):
                return None
            return "The saved bytes are unverified. " + self.download.hint()
        if missing and can_edit:
            return (
                f"Requested output missing, invalid or unchanged: {', '.join(missing)}. "
                "Use a file tool to save the requested result at that exact workspace path and verify it. "
                "Respect the user's current instructions and any denied actions."
            )
        return None

    def assessment(self) -> dict[str, Any]:
        if not self.root or not (self.names or self.command or self.reads or self.interaction):
            return {}
        files, missing = self._files(self.root)
        issues = []
        if self.interaction and not self.interaction.complete:
            issues.append("terminal input and successful exit were not both confirmed for the same process")
        for name, status in self.reads.items():
            if status == "not_found" and not self.allow_absence:
                issues.append(f"read_file reported that {name} was not found")
            elif status == "unconfirmed":
                issues.append(f"No read_file result confirmed the contents or existence of {name}")
            elif status not in {"read", "not_found"}:
                issues.append(f"No confirmed read_file result for {name} ({status})")
        if edits := [name for name in missing if name in self.edits]:
            issues.append(f"The requested change to {', '.join(edits)} remains unverified")
        if self.download and self.download.path in missing:
            issues.append(f"could not confirm an exact byte match for {self.download.path}")
            missing.remove(self.download.path)
        if outputs := [name for name in missing if name not in self.edits]:
            issues.append(f"missing, invalid or unchanged output ({', '.join(outputs)})")
        if self.requires_failure and self.runs and self.runs[0]["exit_code"] == 0:
            issues.append(f"the first run of {self.command} did not reproduce the requested failure")
        if self._missing_test_output:
            issues.append(f"{self.command} exited successfully but no non-skipped test was confirmed")
        elif self.command and (not self.runs or self.needs_rerun):
            issues.append(f"no confirmed successful run of {self.command} after the last change")
        if self.original_script and _receipt(self.root, self.script) != self.original_script:
            issues.append(f"the original check changed ({self.script})")
        evidence = {"artifacts": files, "runs": self.runs, "issues": issues}
        if self.reads:
            evidence["reads"] = [{"path": name, "status": status} for name, status in self.reads.items()]
        if issues:
            error = "I couldn't verify this task. " + ". ".join(issues) + "."
            return {"verification": evidence, "verdict": "incomplete", "ok": False, "error": error, "content": error}
        return {"verification": evidence}
