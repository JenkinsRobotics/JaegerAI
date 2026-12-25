"""Room-only evidence checks. A discussion settlement is not a work receipt."""
from __future__ import annotations

import re
from typing import Any


class RoomWork:
    def __init__(self, prompt: str, progress=None):
        self.progress = progress
        current = prompt.rsplit("[Current Turn]\n", 1)[-1].split("Rules for this Discussion:", 1)[0]
        current = current.split("[Attached Artifacts", 1)[0].strip()
        # Ignore the host roster, prior history and quoted assignments to other members.
        body = current.split("(oldest first):", 1)[-1].strip()
        directed = re.findall(r"(?im)^\s*(?:@[\w.-]+:\s*)?@jaeger[,: ]+([^\n]+)", body)
        if directed:
            body = directed[-1]
        elif body.startswith("@"):
            body = ""
        self.request = body or current
        self.tests = bool(re.search(
            r"(?i)\b(?:run|rerun|re-run|execute)\b[^.?!\n]{0,80}\b(?:tests?|suite|pytest|unittest)\b", body
        ))
        self.edit = bool(re.search(r"(?i)(?:^|[.;]\s+)(?:please )?(?:fix|implement|patch|edit|refactor|write)\b", body))
        if re.search(r"(?i)\b(?:stop|cancel|don't|do not|read.only|approval|status only|why|did you)\b|\?", body):
            self.edit = self.tests = False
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
        if self.edit and not receipt.get("edited_files"):
            return "no file edit was confirmed"
        if self.tests and not receipt.get("unit_tests_passed"):
            return "no passing test run was confirmed after the last change"
        if receipt.get("unverified_edits"):
            return "the changes have not been verified"
        return ""

    def may_continue(self, outcome):
        # Never replay a failed tool, privileged action, edit, shell command or exhausted turn.
        return (
            (self.edit or self.tests) and outcome.get("verdict") == "complete"
            and not outcome.get("error") and outcome.get("steps", 16) <= 12
            and not re.search(r"(?i)\b(?:approval|permission|denied|cancelled|unauthorized|unsafe)\b",
                              str(outcome.get("content")))
            and all(row.get("ok") and row.get("tool") in {"read_file", "search_files", "glob", "list_files"}
                    for row in outcome.get("tool_calls", []))
            and len(outcome.get("tool_calls", [])) <= 24
        )
