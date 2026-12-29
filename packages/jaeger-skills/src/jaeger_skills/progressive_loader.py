"""Step-by-step (progressive) skill loading modeled on Hermes skills_tool.

Level 1: expose only name, description, and source headers in prompt context.
Level 2: read the full SKILL.md body from disk lazily only when a skill is invoked.
Level 3: read linked reference files on demand via load_skill_reference.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from .retrieval import discover_skill_references, load_skill_reference
from .store import MAX_SKILL_BYTES
from .unified_index import UnifiedSkillIndex


class SkillLoadError(RuntimeError):
    """Raised when a skill body cannot be safely loaded or fails hash verification."""


@dataclass(frozen=True)
class SkillHeader:
    """Level-1 progressive-disclosure skill header (metadata only, no body)."""

    name: str
    description: str
    source: str
    path: str
    content_sha256: str


@dataclass(frozen=True)
class LoadedSkillBody:
    """Level-2 full skill body loaded lazily when the skill is actually used."""

    name: str
    description: str
    source: str
    path: str
    content_sha256: str
    body: str
    linked_files: tuple[str, ...]
    body_chars: int


@dataclass(frozen=True)
class ContextSavingsReport:
    """Measured context savings of Level-1 headers vs eager full-body loading."""

    skill_count: int
    index_chars: int
    full_bodies_chars: int
    saved_chars: int
    saved_pct: float
    est_index_tokens: int
    est_full_tokens: int
    est_saved_tokens: int


def _extract_body(markdown: str) -> str:
    """Strip YAML frontmatter and return the procedural skill body."""
    normalized = markdown.replace("\r\n", "\n").replace("\r", "\n")
    if normalized.startswith("---\n"):
        _, sep, rest = normalized[4:].partition("\n---\n")
        if sep:
            return rest.strip()
    return normalized.strip()


def _read_bounded_skill(skill_md: Path) -> str:
    """Read SKILL.md with symlink and byte-size bounds."""
    if skill_md.is_symlink() or not skill_md.is_file():
        raise SkillLoadError(f"Skill file missing or symlinked: {skill_md}")
    try:
        st = skill_md.stat()
    except OSError as exc:
        raise SkillLoadError(f"Cannot stat skill file {skill_md}: {exc}") from exc
    if st.st_size <= 0 or st.st_size > MAX_SKILL_BYTES:
        raise SkillLoadError(f"Skill file size out of bounds ({st.st_size} bytes): {skill_md}")
    try:
        return skill_md.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise SkillLoadError(f"Cannot read skill file {skill_md}: {exc}") from exc


class ProgressiveSkillLoader:
    """Two-stage (plus references) lazy loader over a UnifiedSkillIndex.

    Constructing this loader performs zero full-body reads. Full SKILL.md
    content is only read when load_body is explicitly called for a skill.
    """

    def __init__(self, index: UnifiedSkillIndex) -> None:
        self._index = index
        self._by_name = index.by_name()
        self._body_cache: dict[str, LoadedSkillBody] = {}

    @property
    def index(self) -> UnifiedSkillIndex:
        """Return the underlying unified skill index."""
        return self._index

    def list_headers(self, *, exclude_names: Iterable[str] = ()) -> tuple[SkillHeader, ...]:
        """Return Level-1 headers (name + description + source only)."""
        excluded = {str(n or "").strip().lower() for n in exclude_names if str(n or "").strip()}
        return tuple(
            SkillHeader(
                name=e.name,
                description=e.description,
                source=e.source,
                path=e.path,
                content_sha256=e.content_sha256,
            )
            for e in self._index.entries
            if e.name not in excluded
        )

    def render_header_index(
        self,
        *,
        exclude_names: Iterable[str] = (),
        max_chars: int = 2400,
        max_skills: int = 40,
    ) -> str:
        """Render a compact Level-1 <available_skills> prompt block."""
        headers = self.list_headers(exclude_names=exclude_names)[:max_skills]
        if not headers:
            return ""
        lines = [
            "<available_skills>",
            "Load a skill body on demand only when the task matches its description:",
        ]
        total = sum(len(line) + 1 for line in lines) + len("</available_skills>")
        added = 0
        for h in headers:
            line = f"- {h.name} [{h.source}]: {h.description}"
            if total + len(line) + 1 > max_chars:
                break
            lines.append(line)
            total += len(line) + 1
            added += 1
        if added == 0:
            return ""
        lines.append("</available_skills>")
        return "\n".join(lines)

    def load_body(self, name: str, *, verify_hash: bool = True) -> LoadedSkillBody:
        """Level-2 lazy load of the full skill body when the skill is actually used."""
        clean = (name or "").strip().lower()
        if clean not in self._by_name:
            raise KeyError(f"Unknown skill: {name!r}")
        if clean in self._body_cache:
            return self._body_cache[clean]

        entry = self._by_name[clean]
        skill_md = Path(entry.path)
        raw_text = _read_bounded_skill(skill_md)
        normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n").strip() + "\n"
        actual_sha = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
        if verify_hash and entry.content_sha256 and actual_sha != entry.content_sha256:
            raise SkillLoadError(
                f"Skill {clean!r} changed on disk since indexing "
                f"(expected {entry.content_sha256[:12]}, got {actual_sha[:12]})"
            )

        body = _extract_body(raw_text)
        linked = tuple(discover_skill_references(skill_md.parent))
        loaded = LoadedSkillBody(
            name=entry.name,
            description=entry.description,
            source=entry.source,
            path=entry.path,
            content_sha256=actual_sha,
            body=body,
            linked_files=linked,
            body_chars=len(body),
        )
        self._body_cache[clean] = loaded
        return loaded

    def load_reference(self, name: str, rel_path: str) -> str:
        """Level-3 lazy load of a linked reference file inside a skill directory."""
        clean = (name or "").strip().lower()
        if clean not in self._by_name:
            raise KeyError(f"Unknown skill: {name!r}")
        skill_dir = Path(self._by_name[clean].path).parent
        content = load_skill_reference(skill_dir, rel_path)
        if content is None:
            raise SkillLoadError(f"Reference file {rel_path!r} unavailable for skill {clean!r}")
        return content

    def loaded_names(self) -> frozenset[str]:
        """Return names of skills whose full bodies have been loaded so far."""
        return frozenset(self._body_cache.keys())

    def measure_context_savings(self, *, exclude_names: Iterable[str] = ()) -> ContextSavingsReport:
        """Compare Level-1 header index size against eager full-body loading."""
        headers = self.list_headers(exclude_names=exclude_names)
        header_block = self.render_header_index(
            exclude_names=exclude_names,
            max_chars=1_000_000,
            max_skills=max(len(headers), 1),
        )
        index_chars = len(header_block)
        full_chars = 0
        for h in headers:
            full_chars += len(_read_bounded_skill(Path(h.path)))
        saved_chars = max(0, full_chars - index_chars)
        saved_pct = round((saved_chars / full_chars) * 100.0, 2) if full_chars > 0 else 0.0
        est_index_tokens = (index_chars + 3) // 4
        est_full_tokens = (full_chars + 3) // 4
        est_saved_tokens = max(0, est_full_tokens - est_index_tokens)
        return ContextSavingsReport(
            skill_count=len(headers),
            index_chars=index_chars,
            full_bodies_chars=full_chars,
            saved_chars=saved_chars,
            saved_pct=saved_pct,
            est_index_tokens=est_index_tokens,
            est_full_tokens=est_full_tokens,
            est_saved_tokens=est_saved_tokens,
        )


__all__ = [
    "ContextSavingsReport",
    "LoadedSkillBody",
    "ProgressiveSkillLoader",
    "SkillHeader",
    "SkillLoadError",
]
