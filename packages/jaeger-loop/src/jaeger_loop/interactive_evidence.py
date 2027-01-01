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
        self._fresh = False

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
        self._fresh = tool in {"pty_start", "pty_send"}
        self.sent |= tool == "pty_send"
        self.running = row.get("running") is True
        self.complete = (self.sent and row.get("running") is False
                         and type(row.get("exit_code")) is int and row["exit_code"] == 0)

    def next_hint(self) -> str | None:
        """Prompt before the next generation, only after a new start or delivered input."""
        if not self._fresh:
            return None
        self._fresh = False
        return self.hint()

    def hint(self) -> str | None:
        if not self.running:
            return None
        return (
            f"Terminal {self.pid} is running. If the current prompt asks for a user-supplied answer, "
            f"call pty_send now with pty_id={self.pid} and data set to that answer only. "
            "Do not describe typing, resend prior input, restart or guess. "
            "If waiting for output use pty_read. If blocked ask the user."
        )
