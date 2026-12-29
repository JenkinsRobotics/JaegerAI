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
from typing import Any, Mapping

import logging
logger = logging.getLogger(__name__)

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
            except OSError as exc:
                logger.debug("discover_project_instructions: suppressed %s: %s", type(exc).__name__, exc)
                continue
            if resolved in seen:
                continue
            seen.add(resolved)
            try:
                raw = resolved.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                logger.debug("discover_project_instructions: suppressed %s: %s", type(exc).__name__, exc)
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


def compile_project_plan_context(
    summary: Mapping[str, Any] | None,
    *,
    max_chars: int = 4_000,
) -> str:
    """Render a multi-step project execution summary into a bounded prompt context block."""
    if not isinstance(summary, Mapping) or not summary.get("plans"):
        return ""
    pid = str(summary.get("project_id") or "project").strip()
    counts = summary.get("counts") if isinstance(summary.get("counts"), Mapping) else {}
    owners = [str(o) for o in (summary.get("owners") or ()) if str(o).strip()]
    lines = [
        f"Active multi-step project ({pid}): "
        f"{int(counts.get('done', 0))}/{int(counts.get('total', 0))} steps verified done, "
        f"{int(counts.get('working', 0))} working, {int(counts.get('ready', 0))} ready, "
        f"{int(counts.get('waiting', 0))} waiting.",
    ]
    if owners:
        lines.append(f"Owners: {', '.join(owners)}")
    for plan in summary.get("plans") or ():
        if not isinstance(plan, Mapping):
            continue
        lines.append(f"Plan [{plan.get('state', 'unknown')}] {plan.get('title', '')} ({plan.get('plan_id', '')}):")
        for step in plan.get("steps") or ():
            if not isinstance(step, Mapping):
                continue
            delivs = ", ".join(str(d) for d in (step.get("deliverables") or ()))
            deps = ", ".join(str(d) for d in (step.get("depends_on") or ()))
            owner = str(step.get("owner") or "unassigned")
            ver = step.get("verification") if isinstance(step.get("verification"), Mapping) else {}
            ver_tag = " [verified]" if ver.get("status") == "verified" else ""
            dep_tag = f" deps=[{deps}]" if deps else ""
            lines.append(
                f"  - ({step.get('state', '?')}{ver_tag}) {step.get('title', '')} "
                f"owner={owner} deliverables=[{delivs}]{dep_tag}"
            )
    blockers = [b for b in (summary.get("blockers") or ()) if isinstance(b, Mapping)]
    if blockers:
        lines.append("Blockers:")
        for b in blockers[:6]:
            lines.append(f"  - [{b.get('state', 'blocked')}] {b.get('title', '')}: {str(b.get('detail') or '')[:160]}")
    rendered = "\n".join(lines).strip()
    if len(rendered) > max_chars:
        rendered = rendered[:max_chars].rstrip() + "\n... [truncated]"
    return rendered


def compile_project_context_block(
    workspace: Path,
    *,
    max_file_chars: int = 8_000,
    max_total_chars: int = 16_000,
    project_summary: Mapping[str, Any] | None = None,
) -> str:
    """Render discovered project instructions and optional active multi-step plan state."""
    files = discover_project_instructions(
        workspace,
        max_file_chars=max_file_chars,
        max_total_chars=max_total_chars,
    )
    sections: list[str] = []
    if files:
        sections.append("\nProject instructions (auto-loaded from workspace):")
        for item in files:
            sections.append(f"\n--- {item.rel_path} ---\n{item.content}")
    plan_block = compile_project_plan_context(project_summary)
    if plan_block:
        sections.append(f"\n{plan_block}")
    return "\n".join(sections)


__all__ = [
    "INSTRUCTION_FILENAMES",
    "ProjectInstructionFile",
    "compile_project_context_block",
    "compile_project_plan_context",
    "discover_project_instructions",
]
