"""Unified skill index across skills/, .agents/skills/, extensions/, and user dirs.

Adopts Hermes's single-index, priority-ordered skill discovery model while reusing
Jaeger's existing frontmatter validation, boilerplate filtering, and skills-guard
scanning from jaeger_skills.index and jaeger_skills.store.
"""

from __future__ import annotations

import hashlib
import logging
import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .index import (
    SkillIndexEntry,
    _is_skill_dir_safe,
    _read_skill_text_safe,
    is_boilerplate_auto_skill,
)
from .store import (
    SkillValidationError,
    clean_skill_name,
    parse_frontmatter,
    validate_skill_markdown,
)
from .workspace import SKILL_FILE

logger = logging.getLogger(__name__)

_SKIP_DIRS = frozenset({".git", "node_modules", "__pycache__", ".venv", "venv", ".ruff_cache"})


@dataclass(frozen=True)
class SkillSourceRoot:
    """Single root directory participating in the unified skill index.

    Lower priority values take precedence when the same skill name appears
    in multiple roots.
    """

    label: str
    path: Path
    priority: int
    allow_symlinks: bool = False
    recursive: bool = False


@dataclass(frozen=True)
class SkillDuplicate:
    """Identical skill discovered in a lower-precedence root and shadowed by a winner."""

    name: str
    winner_source: str
    winner_path: str
    shadowed_source: str
    shadowed_path: str
    content_sha256: str


@dataclass(frozen=True)
class SkillConflict:
    """Same skill name discovered in multiple roots with differing content or metadata."""

    name: str
    winner_source: str
    winner_path: str
    winner_sha256: str
    shadowed_source: str
    shadowed_path: str
    shadowed_sha256: str
    metadata_diff: dict[str, tuple[str, str]] = field(default_factory=dict)


@dataclass(frozen=True)
class UnifiedSkillIndex:
    """Single deduplicated skill index with structured duplicate and conflict reporting."""

    entries: tuple[SkillIndexEntry, ...]
    duplicates: tuple[SkillDuplicate, ...]
    conflicts: tuple[SkillConflict, ...]
    roots_scanned: tuple[str, ...]

    def by_name(self) -> dict[str, SkillIndexEntry]:
        """Return a mapping of canonical skill name to winning index entry."""
        return {entry.name: entry for entry in self.entries}

    @property
    def has_conflicts(self) -> bool:
        """Return True when any shadowed skill diverges in content or metadata."""
        return bool(self.conflicts)

    def summary(self) -> dict[str, object]:
        """Return a structured summary suitable for diagnostics and status APIs."""
        return {
            "total_skills": len(self.entries),
            "duplicate_count": len(self.duplicates),
            "conflict_count": len(self.conflicts),
            "roots_scanned": list(self.roots_scanned),
            "duplicates": [
                {
                    "name": d.name,
                    "winner": d.winner_source,
                    "shadowed": d.shadowed_source,
                    "sha256": d.content_sha256[:12],
                }
                for d in self.duplicates
            ],
            "conflicts": [
                {
                    "name": c.name,
                    "winner": c.winner_source,
                    "shadowed": c.shadowed_source,
                    "winner_sha256": c.winner_sha256[:12],
                    "shadowed_sha256": c.shadowed_sha256[:12],
                    "metadata_diff": {k: list(v) for k, v in c.metadata_diff.items()},
                }
                for c in self.conflicts
            ],
        }


def default_skill_roots(
    repo_root: str | os.PathLike[str] | None = None,
    *,
    user_home: str | os.PathLike[str] | None = None,
    workspace_dir: str | os.PathLike[str] | None = None,
) -> tuple[SkillSourceRoot, ...]:
    """Build the canonical priority-ordered skill roots for Jaeger.

    Precedence (highest to lowest):
      1. workspace (<workspace_dir>/skills)
      2. user_skills (<user_home>/.jaeger/skills)
      3. user_extensions (<user_home>/.jaeger/extensions, recursive)
      4. repo_skills (<repo_root>/skills)
      5. agents_skills (<repo_root>/.agents/skills)
      6. extensions (<repo_root>/extensions, recursive)
    """
    roots: list[SkillSourceRoot] = []
    if workspace_dir is not None:
        ws = Path(workspace_dir)
        ws_skills = ws if ws.name == "skills" else ws / "skills"
        roots.append(SkillSourceRoot("workspace", ws_skills, priority=10))
    if user_home is not None:
        home = Path(user_home)
        roots.append(SkillSourceRoot("user_skills", home / ".jaeger" / "skills", priority=20))
        roots.append(
            SkillSourceRoot(
                "user_extensions",
                home / ".jaeger" / "extensions",
                priority=25,
                recursive=True,
            )
        )
    if repo_root is not None:
        repo = Path(repo_root)
        roots.append(SkillSourceRoot("repo_skills", repo / "skills", priority=30))
        roots.append(SkillSourceRoot("agents_skills", repo / ".agents" / "skills", priority=40))
        roots.append(
            SkillSourceRoot(
                "extensions",
                repo / "extensions",
                priority=50,
                recursive=True,
            )
        )
    return tuple(roots)


def _iter_skill_dirs(root: SkillSourceRoot) -> list[Path]:
    """Return sorted candidate skill directories under root without crossing symlinks."""
    base = root.path
    if (not root.allow_symlinks and base.is_symlink()) or not base.is_dir():
        return []
    if not root.recursive:
        try:
            children = sorted(base.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            logger.debug("Skipping unreadable skill root %s", base, exc_info=True)
            return []
        return [child for child in children if child.is_dir() and (child / SKILL_FILE).is_file()]

    found: list[Path] = []
    stack: list[Path] = [base]
    while stack:
        current = stack.pop()
        try:
            entries = sorted(current.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            logger.debug("Skipping unreadable directory %s during recursive scan", current, exc_info=True)
            continue
        subdirs: list[Path] = []
        for child in entries:
            if child.name in _SKIP_DIRS:
                continue
            if not root.allow_symlinks and child.is_symlink():
                continue
            if not child.is_dir():
                continue
            if (child / SKILL_FILE).is_file():
                found.append(child)
            else:
                subdirs.append(child)
        stack.extend(reversed(subdirs))
    return sorted(found, key=lambda p: str(p).lower())


def _parse_rich_frontmatter(text: str) -> dict[str, object]:
    """Parse full YAML frontmatter (supporting lists like tags) with store.parse_frontmatter fallback."""
    if text.startswith("---\n"):
        end = text.find("\n---", 3)
        if end != -1:
            try:
                parsed = yaml.safe_load(text[4:end])
                if isinstance(parsed, dict):
                    return parsed
            except yaml.YAMLError:
                logger.debug("Falling back to simple frontmatter parser", exc_info=True)
    return dict(parse_frontmatter(text))


def _normalize_metadata(fm: dict[str, object]) -> dict[str, str]:
    """Extract comparable normalized frontmatter metadata fields."""
    desc = " ".join(str(fm.get("description") or "").split())[:180]
    raw_tags = fm.get("tags")
    if isinstance(raw_tags, list):
        tags = ",".join(sorted(str(t).strip().lower() for t in raw_tags if str(t).strip()))
    else:
        tags = str(raw_tags or "").strip().lower()
    return {"description": desc, "tags": tags}


def _diff_metadata(winner_meta: dict[str, str], shadowed_meta: dict[str, str]) -> dict[str, tuple[str, str]]:
    """Return fields whose normalized values differ between winner and shadowed entries."""
    diff: dict[str, tuple[str, str]] = {}
    for key in sorted(set(winner_meta) | set(shadowed_meta)):
        left = winner_meta.get(key, "")
        right = shadowed_meta.get(key, "")
        if left != right:
            diff[key] = (left, right)
    return diff


def build_unified_skill_index(
    roots: Sequence[SkillSourceRoot],
    *,
    cache_dir: str | os.PathLike[str] | None = None,
    exclude_names: Iterable[str] = (),
    guard_check: bool = True,
    max_per_root: int = 200,
) -> UnifiedSkillIndex:
    """Scan all configured skill roots in priority order into one unified index.

    Detects exact duplicates (same name, identical content and metadata) and
    conflicts (same name, differing content hash or metadata) while keeping the
    highest-precedence entry active.
    """
    excluded = {str(n or "").strip().lower() for n in exclude_names if str(n or "").strip()}
    cache_path = Path(cache_dir) if cache_dir is not None else None
    ordered_roots = [
        root for _, root in sorted(enumerate(roots), key=lambda item: (item[1].priority, item[0]))
    ]

    winners: dict[str, tuple[SkillIndexEntry, dict[str, str]]] = {}
    entries: list[SkillIndexEntry] = []
    duplicates: list[SkillDuplicate] = []
    conflicts: list[SkillConflict] = []
    roots_scanned: list[str] = []

    for root in ordered_roots:
        skill_dirs = _iter_skill_dirs(root)
        if root.path.is_dir():
            roots_scanned.append(f"{root.label}:{root.path}")
        scanned = 0
        for child in skill_dirs:
            if scanned >= max_per_root:
                break
            try:
                clean = clean_skill_name(child.name)
            except SkillValidationError:
                logger.debug("Skipping invalid skill directory name %r", child.name)
                continue
            if clean in excluded:
                continue
            raw_text = _read_skill_text_safe(child, allow_symlinks=root.allow_symlinks)
            if not raw_text:
                continue
            try:
                text = validate_skill_markdown(clean, raw_text)
            except SkillValidationError:
                logger.debug("Skipping invalid SKILL.md for %r at %s", clean, child)
                continue
            if is_boilerplate_auto_skill(clean, text):
                continue
            scanned += 1
            if guard_check and not _is_skill_dir_safe(child, source=root.label, cache_dir=cache_path):
                continue
            fm = _parse_rich_frontmatter(text)
            meta = _normalize_metadata(fm)
            if not meta["description"]:
                continue
            sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
            skill_md_path = str(child / SKILL_FILE)

            if clean in winners:
                win_entry, win_meta = winners[clean]
                meta_diff = _diff_metadata(win_meta, meta)
                if sha == win_entry.content_sha256 and not meta_diff:
                    duplicates.append(
                        SkillDuplicate(
                            name=clean,
                            winner_source=win_entry.source,
                            winner_path=win_entry.path,
                            shadowed_source=root.label,
                            shadowed_path=skill_md_path,
                            content_sha256=sha,
                        )
                    )
                else:
                    conflicts.append(
                        SkillConflict(
                            name=clean,
                            winner_source=win_entry.source,
                            winner_path=win_entry.path,
                            winner_sha256=win_entry.content_sha256,
                            shadowed_source=root.label,
                            shadowed_path=skill_md_path,
                            shadowed_sha256=sha,
                            metadata_diff=meta_diff,
                        )
                    )
                continue

            entry = SkillIndexEntry(
                name=clean,
                description=meta["description"],
                source=root.label,
                path=skill_md_path,
                content_sha256=sha,
            )
            winners[clean] = (entry, meta)
            entries.append(entry)

    return UnifiedSkillIndex(
        entries=tuple(entries),
        duplicates=tuple(duplicates),
        conflicts=tuple(conflicts),
        roots_scanned=tuple(roots_scanned),
    )


__all__ = [
    "SkillConflict",
    "SkillDuplicate",
    "SkillSourceRoot",
    "UnifiedSkillIndex",
    "build_unified_skill_index",
    "default_skill_roots",
]
