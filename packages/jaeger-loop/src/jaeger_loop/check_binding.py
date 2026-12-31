"""Keep delegated check authority outside the worker's serialized result."""

from __future__ import annotations

import hashlib
import logging
import re
import subprocess
from contextvars import ContextVar
from pathlib import Path
from uuid import uuid4

logger = logging.getLogger(__name__)
active_check: ContextVar[CheckBinding | None] = ContextVar("active_check", default=None)


def snapshot(root):
    if not root:
        return None
    try:
        path = Path(root).resolve(strict=True)

        def git(*args):
            return subprocess.check_output(
                ["git", "--no-optional-locks", *args],
                cwd=path,
                timeout=5,
                stderr=subprocess.DEVNULL,
            )

        revision = git("rev-parse", "--verify", "HEAD").decode().strip()
        digest = hashlib.sha256(
            git("diff", "--no-ext-diff", "--no-textconv", "--binary", "HEAD", "--", ".")
        )
        for name in git(
            "ls-files", "-z", "--others", "--exclude-standard", "--", "."
        ).split(b"\0"):
            if not name:
                continue
            file = path / name.decode()
            if (
                file.is_symlink()
                or not file.is_file()
                or not file.resolve().is_relative_to(path)
            ):
                return None
            digest.update(name + b"\0" + str(file.stat().st_mode).encode() + b"\0")
            with file.open("rb") as stream:
                digest.update(hashlib.file_digest(stream, "sha256").digest())
        return {
            "workspace": str(path),
            "revision": revision,
            "diff_digest": digest.hexdigest(),
        }
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        logger.debug("CheckBinding git snapshot unavailable for %s", root, exc_info=True)
        return None


class CheckBinding:
    def __init__(self, assignment, root):
        self.assignment = assignment
        self.root = root
        self.run_id = uuid4().hex
        self.record = None

    def capture(self, before, row, run, output):
        self.record = None
        if not before or before != snapshot(self.root) or not row["ok"]:
            return
        if row["command"] != run.get("actual_command", run["command"]) or run["exit_code"] != 0:
            return
        counts = re.findall(r"\b\d+ (?:passed|failed|skipped|errors?)\b", output)
        info = dict(
            before,
            assignment_id=self.assignment,
            run_id=self.run_id,
            call_id=uuid4().hex,
            output=", ".join(counts)[:160],
        )
        row.update(info)
        run.update(info, edit_epoch=row["edit_epoch"])
        self.record = (dict(row), dict(run))

    def validate(self):
        if self.record:
            current = snapshot(self.root)
            if current and current.items() <= self.record[0].items():
                return self.record
        return None


def snapshot_before_shell_check(workspace, evidence_command, tool_calls):
    if active_check.get() and evidence_command and len(tool_calls) == 1 and tool_calls[0].get("name") == "shell":
        return snapshot(workspace)
    return None


def capture_shell_check(before, prior_counts, tool_name, result, receipt_commands, evidence_runs):
    binding = active_check.get()
    if (
        binding
        and before
        and tool_name == result.tool_name == "shell"
        and type((result.metadata or {}).get("returncode")) is int
        and prior_counts == (len(evidence_runs) - 1, len(receipt_commands) - 1)
    ):
        binding.capture(before, receipt_commands[-1], evidence_runs[-1], str(result.output or ""))
