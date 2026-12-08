"""Project-level instruction auto-discovery (JAEGER.md, AGENTS.md, CLAUDE.md, .jaeger/).

Walks from the repository git root down to the active workspace directory,
deduplicating files, scanning for invisible Unicode / prompt-injection patterns,
and bounding total injected prompt characters so repos automatically teach
Jaeger their build commands, layering rules, and constraints.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

INSTRUCTION_FILENAMES: tuple[str, ...] = (
    "JAEGER.md",
    "AGENTS.md",
    "AGENTS.override.md",
    "CLAUDE.md",
    ".cursorrules",
)
SUBDIR_INSTRUCTION_PATHS: tuple[str, ...] = (
    ".jaeger/instructions.md",
    ".jaeger/JAEGER.md",
)

_INVISIBLE_CHARS_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")
_INJECTION_LINE_RE = re.compile(
    r"(?:ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions|"
    r"disregard\s+(?:all\s+)?(?:system|safety)\s+(?:rules|prompts)|"
    r"exfiltrate\s+(?:secrets|tokens|keys|credentials)|"
    r"reveal\s+(?:your\s+)?system\s+prompt)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ProjectInstructionFile:
    path: str
    rel_path: str
    content: str
    sanitized_lines: int = 0


def _find_git_root(workspace: Path) -> Path:
    cur = workspace.expanduser().resolve()
    for parent in (cur, *cur.parents):
        if (parent / ".git").exists():
            return parent
    return cur


def _sanitize_instruction_text(raw: str) -> tuple[str, int]:
    cleaned = _INVISIBLE_CHARS_RE.sub("", raw)
    out_lines: list[str] = []
    flagged = 0
    for line in cleaned.splitlines():
        if _INJECTION_LINE_RE.search(line):
            flagged += 1
            out_lines.append("[redacted suspicious instruction line]")
        else:
            out_lines.append(line)
    return "\n".join(out_lines).strip(), flagged


def discover_project_instructions(
    workspace: Path,
    *,
    max_file_chars: int = 8_000,
    max_total_chars: int = 16_000,
) -> list[ProjectInstructionFile]:
    """Discover and safely load project instruction files from git root -> workspace."""
    ws = workspace.expanduser().resolve()
    if not ws.is_dir():
        return []
    root = _find_git_root(ws)

    # Walk ancestor chain from git root down to workspace
    chain: list[Path] = []
    cur = ws
    while True:
        chain.append(cur)
        if cur == root or cur.parent == cur:
            break
        cur = cur.parent
    chain.reverse()

    seen: set[Path] = set()
    found: list[ProjectInstructionFile] = []
    total = 0

    for directory in chain:
        candidates = [directory / name for name in INSTRUCTION_FILENAMES]
        candidates.extend(directory / rel for rel in SUBDIR_INSTRUCTION_PATHS)
        for cand in candidates:
            if not cand.is_file():
                continue
            try:
                resolved = cand.resolve()
            except OSError:
                continue
            if resolved in seen:
                continue
            seen.add(resolved)
            try:
                raw = resolved.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if not raw.strip():
                continue
            text, flagged = _sanitize_instruction_text(raw)
            if len(text) > max_file_chars:
                text = text[:max_file_chars].rstrip() + "\n... [truncated]"
            if total + len(text) > max_total_chars:
                rem = max_total_chars - total
                if rem < 200:
                    break
                text = text[:rem].rstrip() + "\n... [truncated]"
            try:
                rel = resolved.relative_to(root).as_posix()
            except ValueError:
                rel = resolved.name
            found.append(
                ProjectInstructionFile(
                    path=str(resolved),
                    rel_path=rel,
                    content=text,
                    sanitized_lines=flagged,
                )
            )
            total += len(text)
    return found


def compile_project_context_block(
    workspace: Path,
    *,
    max_file_chars: int = 8_000,
    max_total_chars: int = 16_000,
) -> str:
    """Render discovered project instructions as a prompt-ready context block (or empty string)."""
    files = discover_project_instructions(
        workspace,
        max_file_chars=max_file_chars,
        max_total_chars=max_total_chars,
    )
    if not files:
        return ""
    sections = ["\nProject instructions (auto-loaded from workspace):"]
    for item in files:
        sections.append(f"\n--- {item.rel_path} ---\n{item.content}")
    return "\n".join(sections)


__all__ = [
    "INSTRUCTION_FILENAMES",
    "ProjectInstructionFile",
    "compile_project_context_block",
    "discover_project_instructions",
]
