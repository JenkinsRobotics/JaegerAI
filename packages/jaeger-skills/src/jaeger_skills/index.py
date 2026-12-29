"""Progressive-disclosure skill index and procedural skill quality gates.

Builds a compact, cache-stable ``<available_skills>`` index from workspace,
state, and shared skill stores — surfacing only validated, skills-guard-safe,
non-boilerplate procedural playbooks.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

from .skills_guard import scan_skill, scan_skill_cached
from .store import (
    MAX_SKILL_BYTES,
    SkillSummary,
    SkillValidationError,
    clean_skill_name,
    parse_frontmatter,
    rank_skills,
    validate_skill_markdown,
)
from .workspace import AGENT_CREATED, SKILL_FILE, legacy_auto_capture

logger = logging.getLogger(__name__)

_BOILERPLATE_PHRASES = (
    "select an authorized tool and verify the result.",
    "description: general workflow using ",
    "captured automatically from a verified multi-step run",
)

_PROCEDURAL_HEADING_RE = re.compile(
    r"(?im)^##\s+(?:procedure|steps|workflow|when to use|verification|edge cases|checklist|how to)\b"
)
_ACTION_LINE_RE = re.compile(r"(?m)^\s*(?:[-*+]|\d+\.)\s+\S.{10,}")
_SECRET_SHAPE_RE = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9-]{12,}|"
    r"Bearer\s+[A-Za-z0-9._-]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY-----)"
)


@dataclass(frozen=True)
class SkillIndexEntry:
    """Single safe skill entry suitable for a progressive-disclosure prompt index."""

    name: str
    description: str
    source: str
    path: str = ""
    content_sha256: str = ""


def is_boilerplate_auto_skill(name: str, text: str) -> bool:
    """Return True for legacy or generic template ``auto-*`` skills lacking real procedures."""
    if legacy_auto_capture(text):
        return True
    clean = (name or "").strip().lower()
    lower = (text or "").lower()
    if clean.startswith("auto-other-tool"):
        return True
    header = lower.partition("\n---\n")[0]
    if "  - procedural-v2" in header:
        return False
    if clean.startswith("auto-") and any(phrase in lower for phrase in _BOILERPLATE_PHRASES):
        return True
    return False


def validate_procedural_skill_draft(name: str, markdown: str) -> tuple[bool, str]:
    """Gate synthesized procedural skills so only concrete, actionable playbooks are saved."""
    try:
        clean = clean_skill_name(name)
        text = validate_skill_markdown(clean, markdown)
    except SkillValidationError as exc:
        return False, str(exc)

    if clean.startswith("auto-other-tool"):
        return False, "generic auto-other-tool skill names are rejected"
    if is_boilerplate_auto_skill(clean, text):
        return False, "skill draft matches generic boilerplate template"
    if _SECRET_SHAPE_RE.search(text):
        return False, "skill draft contains secret-like token pattern"

    fm = parse_frontmatter(text)
    desc = (fm.get("description") or "").strip()
    if len(desc) < 16 or desc.lower().startswith("general workflow using"):
        return False, "skill description is too generic or too short"

    _, sep, body = text.partition("\n---\n")
    body_text = body.strip() if sep else ""
    if len(body_text) < 160:
        return False, "skill body is too short to contain an actionable procedure"
    if not _PROCEDURAL_HEADING_RE.search(body_text):
        return False, "skill body missing procedural section heading"
    action_lines = _ACTION_LINE_RE.findall(body_text)
    if len(action_lines) < 3:
        return False, "skill body needs at least 3 concrete procedural steps"
    return True, ""


def _read_skill_text_safe(skill_dir: Path, *, allow_symlinks: bool) -> str | None:
    """Bounded, symlink-safe read of ``<skill_dir>/SKILL.md`` without writing temp files."""
    if not allow_symlinks and skill_dir.is_symlink():
        return None
    skill_md = skill_dir / SKILL_FILE
    if (not allow_symlinks and skill_md.is_symlink()) or not skill_md.is_file():
        return None
    try:
        st = skill_md.stat()
        if st.st_size <= 0 or st.st_size > MAX_SKILL_BYTES:
            return None
        return skill_md.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        logger.debug("Skipping unreadable skill file %s", skill_md, exc_info=True)
        return None


def _is_skill_dir_safe(skill_dir: Path, *, source: str, cache_dir: Path | None) -> bool:
    """Verify ``skill_dir`` via skills-guard (cached when ``cache_dir`` is provided)."""
    trust = AGENT_CREATED if source in ("workspace", "state") else "community"
    try:
        if cache_dir is not None:
            result, _ = scan_skill_cached(skill_dir, source=trust, cache_dir=cache_dir)
        else:
            result = scan_skill(skill_dir, trust, trust_level=trust)
        return result.verdict == "safe"
    except Exception:  # noqa: BLE001
        logger.debug("Skills-guard check failed for %s", skill_dir, exc_info=True)
        return False


def discover_safe_skill_entries(
    stores: Sequence[tuple[str, str | os.PathLike[str], bool]],
    *,
    cache_dir: str | os.PathLike[str] | None = None,
    exclude_names: Iterable[str] = (),
    max_per_store: int = 120,
) -> list[SkillIndexEntry]:
    """Return deduplicated, skills-guard-verified, non-boilerplate skill summaries."""
    excluded = {str(n or "").strip().lower() for n in exclude_names if str(n or "").strip()}
    seen: set[str] = set()
    entries: list[SkillIndexEntry] = []
    cache_path = Path(cache_dir) if cache_dir is not None else None

    for source_label, raw_root, allow_symlinks in stores:
        root_path = Path(raw_root)
        skills_root = root_path if root_path.name == "skills" else (root_path / "skills")
        if (not allow_symlinks and skills_root.is_symlink()) or not skills_root.is_dir():
            continue
        scanned = 0
        try:
            children = sorted(skills_root.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            logger.debug("Skipping unreadable skills directory %s", skills_root, exc_info=True)
            continue
        for child in children:
            if scanned >= max_per_store:
                break
            if not child.is_dir():
                continue
            try:
                clean = clean_skill_name(child.name)
            except SkillValidationError:
                logger.debug("Skipping invalid skill directory name %r", child.name)
                continue
            if clean in seen or clean in excluded:
                continue
            raw_text = _read_skill_text_safe(child, allow_symlinks=allow_symlinks)
            if not raw_text:
                continue
            try:
                text = validate_skill_markdown(clean, raw_text)
            except SkillValidationError:
                logger.debug("Skipping invalid SKILL.md for %r", clean)
                continue
            if is_boilerplate_auto_skill(clean, text):
                continue
            scanned += 1
            if not _is_skill_dir_safe(child, source=source_label, cache_dir=cache_path):
                continue
            fm = parse_frontmatter(text)
            desc = " ".join((fm.get("description") or "").split())[:180]
            if not desc:
                continue
            seen.add(clean)
            entries.append(
                SkillIndexEntry(
                    name=clean,
                    description=desc,
                    source=source_label,
                    path=str(child / SKILL_FILE),
                    content_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                )
            )
    return entries


def build_skills_index_prompt(
    stores: Sequence[tuple[str, str | os.PathLike[str], bool]],
    *,
    query: str = "",
    cache_dir: str | os.PathLike[str] | None = None,
    exclude_names: Iterable[str] = (),
    max_chars: int = 2000,
    max_skills: int = 22,
) -> str:
    """Render a compact, token-bounded ``<available_skills>`` progressive-disclosure block.

    When ``query`` is empty (the default for cache-stable system prompts), entries are
    ordered deterministically: workspace skills (tier 0), ``jaeger-*`` platform skills in
    state (tier 1), remaining state skills (tier 2), then shared skills (tier 3), sorted
    alphabetically within each tier.
    When ``query`` is provided, relevant skills are prioritized before remaining entries.
    """
    entries = discover_safe_skill_entries(
        stores,
        cache_dir=cache_dir,
        exclude_names=exclude_names,
    )
    if not entries:
        return ""

    if (query or "").strip():
        summaries = [SkillSummary(name=e.name, description=e.description, path=e.path) for e in entries]
        ranked_names = [s.name for s in rank_skills(query, summaries, limit=len(entries))]
        by_name = {e.name: e for e in entries}
        ordered = [by_name[n] for n in ranked_names if n in by_name]
        seen = {e.name for e in ordered}
        ordered.extend(e for e in entries if e.name not in seen)
    else:
        def _sort_key(entry: SkillIndexEntry) -> tuple[int, str]:
            if entry.source == "workspace":
                return (0, entry.name)
            if entry.source == "state" and entry.name.startswith("jaeger-"):
                return (1, entry.name)
            if entry.source == "state":
                return (2, entry.name)
            if entry.source == "shared":
                return (3, entry.name)
            return (4, entry.name)

        ordered = sorted(entries, key=_sort_key)

    header = (
        "\n<available_skills>\n"
        "Installed procedural playbooks (call `load_workspace_skill(name)` before starting a matching task; "
        "use `search_workspace_skills(query)` to search more):"
    )
    footer = "\n</available_skills>"
    budget = max(320, int(max_chars)) - len(header) - len(footer)
    lines: list[str] = []
    used = 0
    cap = max(1, int(max_skills))
    for entry in ordered:
        if len(lines) >= cap:
            break
        desc = entry.description[:85].rstrip(" .")
        row = f"\n- {entry.name}: {desc}"
        if used + len(row) > budget:
            break
        lines.append(row)
        used += len(row)

    if not lines:
        return ""

    rest = ordered[len(lines):]
    extra_names: list[str] = []
    more_installed = ""
    if rest:
        prefix = "\nMore installed: "
        cur_len = len(prefix)
        for idx, entry in enumerate(rest):
            piece = entry.name if not extra_names else f", {entry.name}"
            still_hidden = len(rest) - (idx + 1)
            note_reserve = (
                len(f"\n- (+{still_hidden} more available via `search_workspace_skills`)")
                if still_hidden > 0
                else 0
            )
            if used + cur_len + len(piece) + note_reserve <= budget:
                extra_names.append(entry.name)
                cur_len += len(piece)
            else:
                break
        if extra_names:
            more_installed = prefix + ", ".join(extra_names)
            used += len(more_installed)

    remaining = len(rest) - len(extra_names)
    more_note_text = f"\n- (+{remaining} more available via `search_workspace_skills`)"
    more_note = more_note_text if remaining > 0 and used + len(more_note_text) <= budget else ""
    return header + "".join(lines) + more_installed + more_note + footer


__all__ = [
    "SkillIndexEntry",
    "build_skills_index_prompt",
    "discover_safe_skill_entries",
    "is_boilerplate_auto_skill",
    "validate_procedural_skill_draft",
]
