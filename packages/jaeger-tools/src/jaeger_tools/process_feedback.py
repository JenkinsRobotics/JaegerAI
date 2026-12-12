"""Safe diagnostic excerpts for local commands that exited unsuccessfully."""

from __future__ import annotations

import re

from jaeger_authority import redact_text
from jaeger_contracts import ToolResult

# Strip terminal controls before looking for credentials. Color can divide a key or value.
_ANSI = re.compile(r"\x1b(?:\][^\x07\x1b]*(?:\x07|\x1b\\|$)|\[[0-?]*[ -/]*[@-~])")
_SECRET_FIELD = re.compile(
    r"""(?ix)(?:authorization|cookie|api[-_]?key|token|password|passwd|secret|private[-_]?key)
        \b["']?\s*[:=]|\bbearer\s+\S+|\b[a-z][a-z0-9+.-]{0,31}://[^\s/@:]+:[^\s/@]+@"""
)
_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
_STREAM_LIMIT = 4000


def _excerpt(stream: str) -> tuple[str, bool]:
    # Redact before clipping. Otherwise a long value can lose its identifying key
    # at the cut and reappear unmasked in the retained tail.
    plain = _ANSI.sub("", stream).strip()
    if _PRIVATE_KEY.search(plain):
        return "[private key output omitted]", True
    clean = redact_text(
        "\n".join(
            "[sensitive line omitted]" if _SECRET_FIELD.search(line) else line
            for line in plain.splitlines()
        )
    )
    if len(clean) <= _STREAM_LIMIT:
        return clean, False
    marker = "\n... [output truncated] ...\n"
    return clean[:1400] + marker + clean[-(_STREAM_LIMIT - 1400 - len(marker)) :], True


def failed_process(
    tool: str,
    returncode: int,
    stdout: str,
    stderr: str,
    *,
    unsandboxed: bool = False,
) -> ToolResult:
    """Keep the exit status separate from the bounded evidence used on the next turn."""
    out, out_cut = _excerpt(stdout)
    err, err_cut = _excerpt(stderr)
    # Budget both streams separately. A noisy test runner can fill stdout before
    # the useful compiler diagnostic or traceback arrives on stderr.
    diagnostic = "\n".join(
        f"[{label}]\n{text}"
        for label, text in (("stdout", out), ("stderr", err))
        if text
    )
    return ToolResult(
        tool_name=tool,
        ok=False,
        output=diagnostic,
        error=f"exit code {returncode}",
        truncated=out_cut or err_cut,
        metadata={
            "returncode": returncode,
            "process_diagnostic": True,
            **({"unsandboxed": unsandboxed} if tool == "shell" else {"stderr": err}),
        },
    )
