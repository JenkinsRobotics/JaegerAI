"""Observe a requested terminal exchange without capturing its inputs or output."""

from __future__ import annotations

import json
import re

from jaeger_contracts import ToolResult


class InteractiveEvidence:
    def __init__(self) -> None:
        self.pid = ""
        self.sent = False
        self.running = False
        self.complete = False

    @classmethod
    def parse(cls, request: str) -> InteractiveEvidence | None:
        # Only a bounded run with requested input and a final report. A listening
        # service or a human-controlled session may intentionally remain open.
        text = " ".join(request.lower().split())
        if not re.search(r"\brun\b.{0,90}\binteractively\b.{0,65}\b(answer|type|enter|send)\b", text):
            return None
        if not re.search(r"\b(output|printed|prints|result|results)\b", text):
            return None
        if re.search(r"\b(wait for me|leave it running|background|password|secret|token)\b", text):
            return None
        if re.search(r"\b(do not|don't|never|without)\s+(?:\w+\s+)?(answer|send|type|enter)\w*\b", text):
            return None
        return cls()

    def observe(self, tool: str, result: ToolResult) -> None:
        if self.complete:
            return
        if not result.ok or tool == "pty_stop":
            self.running = False
            return
        try:
            row = json.loads(result.output)
        except (TypeError, ValueError):
            self.running = False
            return
        pid = row.get("pty_id") if isinstance(row, dict) else None
        if not isinstance(pid, str) or not re.fullmatch(r"pty_[a-zA-Z0-9_-]{1,64}", pid):
            self.running = False
            return
        if tool == "pty_start":
            self.pid, self.sent = pid, False
        if pid != self.pid:
            return
        self.sent |= tool == "pty_send"
        self.running = row.get("running") is True
        self.complete = (self.sent and row.get("running") is False
                         and type(row.get("exit_code")) is int and row["exit_code"] == 0)

    def hint(self) -> str | None:
        if not self.running:
            return None
        return (
            f"The terminal {self.pid} is still running. Describing input in chat does not deliver it. "
            "Use pty_send only for a currently requested answer explicitly supplied by the user. "
            "Use pty_read to check for output or exit. Never resend an answer, restart the process or guess input. "
            "If you need anything else, stop and explain the blocker."
        )
