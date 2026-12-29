"""Safe `@file`, `@file:start-end`, and `@dir/` mention expansion for prompts (OpenCode pattern).

Expands explicit workspace file/directory mentions inline while strictly ignoring
email addresses, bot handles (`@coder`, `@ops`, etc.), path traversal, and
protected secret/credential files.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import logging
logger = logging.getLogger(__name__)

# Match @path (must be preceded by start-of-string or whitespace/open-paren, not an email char)
# and must contain either a path separator `/` or a file extension `.ext`.
_MENTION_RE = re.compile(
    r"(?:(?<=^)|(?<=[\s(\[{]))@([A-Za-z0-9_./-]*?(?:/[A-Za-z0-9_./-]*|\.[A-Za-z0-9]{1,8}))(?::(\d+)(?:-(\d+))?)?(?=$|[\s),.;!?\]}])"
)
_BLOCKED_NAMES = frozenset({".env", "secrets.env", "id_rsa", "id_ed25519", "mcp_oauth_tokens.json"})
_BLOCKED_PARTS = frozenset({".git", ".ssh", ".aws", ".jaeger", "node_modules", "__pycache__"})


@dataclass(frozen=True)
class ExpandedMention:
    raw: str
    rel_path: str
    start_line: int | None
    end_line: int | None
    content: str


def expand_file_mentions(
    prompt: str,
    workspace: Path,
    *,
    max_files: int = 6,
    max_file_chars: int = 8_000,
    max_total_chars: int = 24_000,
) -> tuple[str, list[ExpandedMention]]:
    """Expand safe workspace `@file` / `@file:start-end` / `@dir/` mentions into appended context."""
    if not prompt or "@" not in prompt:
        return prompt, []
    ws = workspace.expanduser().resolve()
    if not ws.is_dir():
        return prompt, []

    expanded: list[ExpandedMention] = []
    seen_keys: set[tuple[str, int | None, int | None]] = set()
    total_chars = 0

    for m in _MENTION_RE.finditer(prompt):
        if len(expanded) >= max_files or total_chars >= max_total_chars:
            break
        raw_rel = m.group(1).strip()
        if not raw_rel or raw_rel.startswith("/") or ".." in Path(raw_rel).parts:
            continue
        if any(part in _BLOCKED_PARTS for part in Path(raw_rel).parts):
            continue
        if Path(raw_rel).name.lower() in _BLOCKED_NAMES or Path(raw_rel).name.lower().startswith(".env."):
            continue

        cand = (ws / raw_rel).resolve()
        if cand != ws and ws not in cand.parents:
            continue

        start_line = int(m.group(2)) if m.group(2) else None
        end_line = int(m.group(3)) if m.group(3) else (start_line if start_line is not None else None)
        if start_line is not None and end_line is not None and end_line < start_line:
            start_line, end_line = end_line, start_line

        rel_str = cand.relative_to(ws).as_posix() if cand != ws else "."
        dedup_key = (rel_str, start_line, end_line)
        if dedup_key in seen_keys:
            continue

        if cand.is_dir():
            entries = sorted(
                p.name + ("/" if p.is_dir() else "")
                for p in cand.iterdir()
                if p.name not in _BLOCKED_PARTS
            )[:80]
            body = "\n".join(entries) or "(empty directory)"
        elif cand.is_file():
            try:
                if cand.stat().st_size > 1_000_000:
                    continue
                raw_text = cand.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                logger.debug("expand_file_mentions: suppressed %s: %s", type(exc).__name__, exc)
                continue
            lines = raw_text.splitlines()
            if start_line is not None:
                s_idx = max(0, start_line - 1)
                e_idx = min(len(lines), end_line or start_line)
                body = "\n".join(f"{i + 1}: {lines[i]}" for i in range(s_idx, e_idx))
            else:
                body = raw_text
        else:
            continue

        budget = min(max_file_chars, max_total_chars - total_chars)
        if budget < 100:
            break
        if len(body) > budget:
            body = body[:budget].rstrip() + "\n... [truncated]"

        seen_keys.add(dedup_key)
        expanded.append(
            ExpandedMention(
                raw=m.group(0),
                rel_path=rel_str,
                start_line=start_line,
                end_line=end_line,
                content=body,
            )
        )
        total_chars += len(body)

    if not expanded:
        return prompt, []

    blocks = [prompt, "\n\n<attached_mentions>"]
    for item in expanded:
        loc = (
            f"{item.rel_path}:{item.start_line}-{item.end_line}"
            if item.start_line is not None
            else item.rel_path
        )
        blocks.append(f'<file path="{loc}">\n{item.content}\n</file>')
    blocks.append("</attached_mentions>")
    return "\n".join(blocks), expanded


__all__ = ["ExpandedMention", "expand_file_mentions"]
