"""Verify an explicitly requested exact curl transfer without replaying it."""

from __future__ import annotations

import logging
import re
import shlex
from dataclasses import dataclass

from jaeger_contracts import ToolResult

logger = logging.getLogger(__name__)

_SAVE = re.compile(
    r"(?:^|[.!;]\s+|\band\s+)(?:then\s+)?(?:please\s+)?(?:save|write|store)\s+"
    r"(?:exactly what you (?:fetch(?:ed)?|download(?:ed)?)|(?:the )?(?:exact|raw) (?:response|body|bytes)"
    r"|(?:the )?(?:response|body|bytes) (?:verbatim|exactly|unchanged))\s+"
    r"(?:to|as|into)\s+[`'\"]?(?:\./)?([a-z0-9_/-]+(?:\.[a-z0-9_-]+)+)[`'\"]?"
    r"(?=$|[.,;!](?:\s|$))",
    re.IGNORECASE,
)
_URL = re.compile(r"https?://[^\s<>`'\"]+", re.IGNORECASE)
_FLAGS = {"--fail", "--silent", "--show-error", "--location", "--no-progress-meter"}


@dataclass
class ExactDownload:
    url: str
    path: str
    expected: tuple[int, str] | None = None

    @classmethod
    def parse(cls, prompt: str) -> ExactDownload | None:
        if re.match(
            r"(?:how|why|explain|describe|show me|do not|don't)\b",
            prompt,
            re.IGNORECASE,
        ):
            return None
        if not re.search(r"\bcurl\b", prompt, re.IGNORECASE) or not re.search(
            r"\b(?:fetch|download|get)\b", prompt, re.IGNORECASE
        ):
            return None
        saves = _SAVE.findall(prompt)
        urls = _URL.findall(prompt)
        if len(saves) != 1 or len(urls) != 1 or "@" in urls[0]:
            return None
        return cls(urls[0].rstrip(".,;!"), saves[0])

    def hint(self) -> str:
        return (
            f"For the requested exact download use curl -fsS --output {self.path} with the supplied URL. "
            "Run that fetch as one standalone command. Do checks separately. Direct output preserves trailing newlines. "
            "Do not copy a terminal preview or use shell command substitution."
        )

    def capture_mode(self, args, root) -> str:
        """Recognize only a single literal fetch at the project root."""
        if args.get("cwd") not in (None, "", ".", "./", str(root), f"{root}/"):
            return ""
        command = str(args.get("command") or args.get("cmd") or "")
        if any(char in command for char in "\n\r`$|;<"):
            return ""
        try:
            # Keep a quoted & in the literal URL. Shell operators such as
            # & and && become separate words rejected by the allowlist below.
            lexer = shlex.shlex(command, posix=True, punctuation_chars="&")
            lexer.whitespace_split = True
            lexer.commenters = ""
            argv = list(lexer)
        except ValueError:
            logger.debug("Cannot verify a malformed download command")
            return ""
        if not argv or argv.pop(0) not in {"curl", "/usr/bin/curl"}:
            return ""
        target = None
        seen = False
        it = iter(argv)
        for word in it:
            if word == self.url and not seen:
                seen = True
            elif word in {"-o", "--output", ">"} and target is None:
                target = next(it, "")
            elif word not in _FLAGS and not re.fullmatch(r"-[fsSL]+", word):
                return ""
        if not seen:
            return ""
        if target is None:
            return "stdout"
        return "file" if target in (self.path, f"./{self.path}") else ""

    def observe(self, mode: str, result: ToolResult, receipt: dict | None) -> None:
        meta = result.metadata or {}
        if not result.ok or result.tool_name != "shell" or meta.get("returncode") != 0:
            return
        if mode == "file" and receipt:
            self.expected = (receipt["size_bytes"], receipt["sha256"])
        elif mode == "stdout" and meta.get("stdout_size") and meta.get("stdout_sha256"):
            self.expected = (meta["stdout_size"], meta["stdout_sha256"])

    def matches(self, receipt: dict) -> bool:
        return self.expected == (receipt["size_bytes"], receipt["sha256"])
