"""Room-only evidence checks. A discussion settlement is not a work receipt."""
from __future__ import annotations

import logging
import re
import shlex
from typing import Any

logger = logging.getLogger(__name__)


def _inspection(row: dict[str, Any]) -> bool:
    if not row.get("ok"):
        return False
    if row.get("tool") in {"read_file", "search_files", "glob", "list_files"}:
        return True
    if row.get("tool") != "shell":
        return False
    command = (row.get("arguments") or {}).get("command", "")
    # No shell syntax, script runners, remote commands or option-bearing utilities.
    return isinstance(command, str) and bool(re.fullmatch(
        r"(?:ps -p [0-9]+|pwd|ls(?: -[alh]+)?(?: [./\w-]+)?|(?:cat|tail|head) [./\w][./\w-]*)", command
    ))


def _ran_script(row: dict[str, Any]) -> bool:
    """Evidence of a command, NOT evidence of ongoing liveness or goal completion."""
    if not row.get("ok") or row.get("tool") != "shell":
        return False
    command = (row.get("arguments") or {}).get("command", "")
    if not isinstance(command, str) or re.search(r"[&|;<>`$\n]", command):
        return False
    try:
        parts = shlex.split(command)
    except ValueError:
        logger.debug("Ignoring unparseable shell command in room_work", exc_info=True)
        return False
    if parts and parts[0] == "nohup":
        parts.pop(0)
    if not parts or parts.pop(0).rsplit("/", 1)[-1] not in {"python", "python3", "bash", "sh", "node"}:
        return False
    while parts and parts[0] in {"-u", "-B"}:
        parts.pop(0)
    return bool(parts and not parts[0].startswith("-") and parts[0].endswith((".py", ".sh", ".js")))


class RoomWork:
    def __init__(self, prompt: str, progress=None):
        self.progress = progress
        current = prompt.rsplit("[Current Turn]\n", 1)[-1].split("Rules for this Discussion:", 1)[0]
        current = current.split("[Attached Artifacts", 1)[0].strip()
        # Ignore the host roster, prior history and quoted assignments to other members.
        body = current.split("(oldest first):", 1)[-1].strip()
        # Keep subsequent paragraphs and numbered tasks, not just the address line.
        directed = list(re.finditer(r"(?im)^[ \t]*(?:@[\w.-]+:[ \t]*)?@jaeger[,: ]+", body))
        if directed:
            body = body[directed[-1].end():]
            if re.search(r"(?im)^\s*(?:@[\w.-]+|User \(user\)):", body):
                body = ""  # Multiple speakers: do not infer a continuation.
        elif body.startswith("@"):
            body = ""
        self.request = body or current
        body = re.sub(r"(?m)^\s*(?:\d+[.)]|[-*])\s+", "", body).replace("**", "")
        self.start = bool(re.search(r"(?im)(?:^|[.;]\s+)(?:please )?(?:start|launch|resume)\b", body))
        self.tests = bool(re.search(
            r"(?i)\b(?:run|rerun|re-run|execute)\b[^.?!\n]{0,80}\b(?:tests?|suite|pytest|unittest)\b", body
        ))
        self.edit = bool(re.search(r"(?im)(?:^|[.;]\s+)(?:please )?(?:fix|implement|patch|edit|refactor|write)\b", body))
        if re.search(r"(?i)\b(?:stop|cancel|don't|do not|read.only|approval|status only|why|did you)\b|\?", body):
            self.start = self.edit = self.tests = False
        self.count = 0

    def publish(self, event_type, payload, **kwargs):
        if event_type == "tool.result":
            self.count += 1
            if self.progress:
                self.progress({"tool_count": self.count})

    def missing(self, outcome: dict[str, Any]) -> str:
        receipt = outcome.get("verification_receipt") or {}
        if outcome.get("verdict", "complete") != "complete" or outcome.get("error"):
            return "the execution loop did not finish successfully"
        if self.start and not any(_ran_script(row) for row in outcome.get("tool_calls", [])):
            return "no confirmed launch receipt; check existing workers before retrying"
        if self.edit and not receipt.get("edited_files"):
            return "no file edit was confirmed"
        if self.tests and not receipt.get("unit_tests_passed"):
            return "no passing test run was confirmed after the last change"
        if receipt.get("unverified_edits"):
            return "the changes have not been verified"
        return ""

    def may_continue(self, outcome):
        # Never replay a failed tool, privileged action, edit, ambiguous shell command or exhausted turn.
        return (
            (self.edit or self.tests or self.start) and outcome.get("verdict") == "complete"
            and not outcome.get("error") and outcome.get("steps", 16) <= 12
            and not re.search(r"(?i)\b(?:approval|permission|denied|cancelled|unauthorized|unsafe)\b",
                              str(outcome.get("content")))
            and all(_inspection(row) for row in outcome.get("tool_calls", []))
            and len(outcome.get("tool_calls", [])) <= 24
        )
