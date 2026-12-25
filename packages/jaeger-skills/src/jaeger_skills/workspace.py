"""Workspace-scoped skill store: Jaeger saves a learned procedure into
``<workspace>/skills/<name>/SKILL.md`` and rediscovers it in a fresh session.

Content is treated strictly as procedure data (markdown only): nothing is
executed, no scripts are allowed, and the existing tool permission policy is
untouched. Every publish and every load re-runs the hard validator, the
advisory linter, and the skills-guard scanner (trust level ``agent-created``);
only content classified ``safe`` is published or surfaced.
"""

from __future__ import annotations

import contextlib
import errno
import os
import re
import shutil
import stat
import tempfile
from pathlib import Path

from .merge import merge_skill_markdown
from .skill_linter import ERROR, lint_skill
from .skills_guard import scan_skill
from .store import (
    MAX_SKILL_BYTES,
    SkillSummary,
    SkillValidationError,
    clean_skill_name,
    parse_frontmatter,
    rank_skills,
    validate_skill_markdown,
)

AGENT_CREATED = "agent-created"
SKILL_FILE = "SKILL.md"
_MAX_SEARCH_LIMIT = 50


def legacy_auto_capture(text: str) -> bool:
    """Older generated workflows embedded raw prompts and outcomes without a scope."""
    # Older captures inserted unescaped prompt text in their description and body.
    # Never let a tag in that text opt the workflow into automatic retrieval.
    header = text.partition("\n---\n")[0].splitlines()
    if any(line.startswith("description: Verified workflow for ") for line in header):
        return "  - auto-captured" in text
    return "  - auto-captured" in header and "  - generalized-workflow-v1" not in header and (
        "Captured automatically from a verified multi-step run" in text
        or "## Verified Outcome Pattern" in text
        or "  - owner_turn" in header
    )


class SkillStoreError(Exception):
    """Raised when a skill cannot be stored, found, or trusted."""


class SkillExistsError(SkillStoreError):
    """Raised when a skill name is already published (overwrite is denied)."""


class WorkspaceSkillStore:
    """Durable, workspace-local store for agent-learned procedures."""

    def __init__(self, workspace: str | os.PathLike[str], *, allow_symlinks: bool = False) -> None:
        raw = Path(workspace)
        self._allow_symlinks = bool(allow_symlinks)
        # Reject a symlinked skills root on the original path, before resolving.
        if not self._allow_symlinks and (raw / "skills").is_symlink():
            raise SkillStoreError("workspace skills root must not be a symlink")
        self.workspace = raw.resolve()
        self.skills_root = self.workspace / "skills"

    def _check_skills_root(self) -> None:
        """Reject a skills root swapped for a symlink after ``__init__``."""
        if not self._allow_symlinks and self.skills_root.is_symlink():
            raise SkillStoreError("workspace skills root must not be a symlink")

    # -- path safety -----------------------------------------------------

    def _skill_dir(self, name: str) -> Path:
        """Resolve ``skills/<normalized-name>`` and reject escapes/symlinks unless trusted shared store."""
        self._check_skills_root()
        clean = clean_skill_name(name)  # raises SkillValidationError on bad names
        candidate = self.skills_root / clean
        if not self._allow_symlinks:
            if candidate.is_symlink() or (candidate / SKILL_FILE).is_symlink():
                raise SkillStoreError(f"skill path contains a symlink: {name!r}")
            resolved = candidate.resolve()
            if resolved != self.skills_root and not resolved.is_relative_to(self.skills_root):
                raise SkillStoreError(f"skill path escapes the workspace skills root: {name!r}")
            return resolved
        if not candidate.is_dir():
            raise SkillStoreError(f"skill {clean!r} not found")
        return candidate.resolve()

    def _skill_file(self, name: str) -> Path:
        return self._skill_dir(name) / SKILL_FILE

    def _read_bounded(self, root_fd: int, clean: str) -> str:
        """Read at most MAX_SKILL_BYTES + 1 bytes of ``skills/<clean>/SKILL.md``.

        The whole path is pinned to directory descriptors: the skills root is
        opened with O_DIRECTORY|O_NOFOLLOW, the skill directory is opened by
        name relative to that root fd with the same flags, and SKILL.md is
        opened by name relative to the skill dir fd with O_NOFOLLOW. A parent
        directory swapped for an outside symlink between checks and open is
        therefore refused (ELOOP) instead of reading a foreign file. The fd
        must fstat as a regular file before the bounded read.
        """
        nofollow = 0 if self._allow_symlinks else getattr(os, "O_NOFOLLOW", 0)
        flags = os.O_RDONLY | os.O_DIRECTORY | nofollow
        try:
            skill_fd = os.open(clean, flags, dir_fd=root_fd)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                raise SkillStoreError(f"skill path contains a symlink: {clean!r}") from exc
            if exc.errno == errno.ENOENT:
                raise SkillStoreError(f"skill {clean!r} not found") from exc
            raise
        try:
            entries = os.listdir(skill_fd)
            if SKILL_FILE not in entries:
                raise SkillStoreError(f"skill {clean!r} missing {SKILL_FILE}")
            file_flags = os.O_RDONLY | nofollow | getattr(os, "O_NONBLOCK", 0)
            try:
                fd = os.open(SKILL_FILE, file_flags, dir_fd=skill_fd)
            except OSError as exc:
                if exc.errno == errno.ELOOP:
                    raise SkillStoreError(f"skill path contains a symlink: {SKILL_FILE!r}") from exc
                if exc.errno == errno.ENOENT:
                    raise SkillStoreError(f"skill {clean!r} not found") from exc
                raise
            owned_fd: int | None = fd
            try:
                if not stat.S_ISREG(os.fstat(owned_fd).st_mode):
                    raise SkillStoreError(f"skill {clean!r} is not a regular file")
                fh = os.fdopen(owned_fd, "rb")
                owned_fd = None
                with fh:
                    data = fh.read(MAX_SKILL_BYTES + 1)
            except OSError as exc:
                if exc.errno == errno.ELOOP:
                    raise SkillStoreError(f"skill path contains a symlink: {SKILL_FILE!r}") from exc
                raise
            finally:
                if owned_fd is not None:
                    with contextlib.suppress(OSError):
                        os.close(owned_fd)
        finally:
            os.close(skill_fd)
        if len(data) > MAX_SKILL_BYTES:
            raise SkillValidationError(f"Skill content exceeds {MAX_SKILL_BYTES} bytes")
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise SkillValidationError(f"Skill content is not valid UTF-8: {exc}") from exc

    # -- safety gates ----------------------------------------------------

    def _lint_ok(self, skill_md: Path, *, allow_title_slug: bool = False) -> None:
        findings = lint_skill(skill_md)
        errors = [f for f in findings if f.severity == ERROR]
        if allow_title_slug and errors:
            dir_slug = skill_md.parent.name.strip().lower()
            raw_text = skill_md.read_text(encoding="utf-8-sig")
            fm = parse_frontmatter(raw_text)
            fm_dict = fm[0] if isinstance(fm, tuple) else fm
            fm_name = str((fm_dict or {}).get("name") or "").strip().strip("\"'")
            fm_slug = re.sub(r"[^a-z0-9]+", "-", fm_name.lower()).strip("-")
            if fm_slug and fm_slug == dir_slug:
                errors = [f for f in errors if f.rule not in ("name-format", "name-dir-mismatch")]
        if errors:
            detail = "; ".join(f"{f.rule}: {f.message}" for f in errors[:3])
            raise SkillStoreError(f"skill failed lint: {detail}")

    def _scan_safe(self, path: Path) -> None:
        result = scan_skill(path, AGENT_CREATED, trust_level=AGENT_CREATED)
        if result.verdict != "safe":
            raise SkillStoreError(
                f"skills-guard classified the skill as {result.verdict!r}; refusing to publish"
            )

    def _stage_snapshot(self, clean: str, text: str) -> tuple[Path, Path]:
        """Write ``text`` to a private ``<staging>/<clean>/SKILL.md`` snapshot.

        Returns ``(staging_root, staged_md)``; the caller owns cleaning the
        staging root.
        """
        staging = Path(tempfile.mkdtemp(prefix=".jaeger-skill-stage-", dir=self.workspace))
        stage_dir = staging / clean  # parent name matches the frontmatter name
        stage_dir.mkdir()
        staged_md = stage_dir / SKILL_FILE
        staged_md.write_text(text, encoding="utf-8")
        return staging, staged_md

    def _load_verified(self, name: str) -> tuple[str, str, Path]:
        """Shared load gate: scope, symlink, content, validator, lint, scanner.

        Returns ``(clean_name, validated_text, skill_file)`` or raises. Only
        ``SKILL.md`` may live in a skill directory. The bounded bytes are read
        once, snapshotted into private staging, and the validator, linter and
        scanner all run on that exact snapshot — the same bytes returned to
        the model — never on a reopened, mutable original file.
        """
        clean = clean_skill_name(name)
        skill_dir = self._skill_dir(clean)  # root + original-path symlink + escape checks
        skill_file = skill_dir / SKILL_FILE
        if (not self._allow_symlinks and skill_file.is_symlink()) or not skill_file.is_file():
            raise SkillStoreError(f"skill {clean!r} not found")
        # Pin the read to directory fds so a parent swapped for an outside
        # symlink just before the open cannot redirect the read.
        root_flags = os.O_RDONLY | os.O_DIRECTORY | (0 if self._allow_symlinks else getattr(os, "O_NOFOLLOW", 0))
        root_fd = os.open(self.skills_root, root_flags)
        try:
            raw = self._read_bounded(root_fd, clean)  # fd-pinned, bounded, UTF-8
        finally:
            os.close(root_fd)
        text = validate_skill_markdown(clean, raw)  # validator recheck
        staging, staged_md = self._stage_snapshot(clean, text)
        try:
            self._lint_ok(staged_md, allow_title_slug=self._allow_symlinks)  # lint the exact returned bytes
            self._scan_safe(staged_md)  # scan the exact returned bytes
        finally:
            shutil.rmtree(staging, ignore_errors=True)  # clean only owned staging
        return clean, text, skill_file

    # -- public API ------------------------------------------------------

    def save(self, name: str, markdown: str) -> Path:
        """Validate, lint, scan, then atomically publish a new SKILL.md.

        Never overwrites an existing skill. Staging happens in a private
        temporary directory inside the workspace (at ``<temp>/<name>/SKILL.md``
        so the linter's name-dir check sees a matching parent) and only that
        owned staging directory is cleaned up.
        """
        clean = clean_skill_name(name)
        text = validate_skill_markdown(clean, markdown)  # hard validator
        self._check_skills_root()  # reject a root swapped for a symlink after init
        dest_dir = self.skills_root / clean
        if dest_dir.is_symlink() or dest_dir.exists() or (dest_dir / SKILL_FILE).exists():
            raise SkillExistsError(f"skill {clean!r} already exists; overwrite is denied")

        self.workspace.mkdir(parents=True, exist_ok=True)
        self.skills_root.mkdir(parents=True, exist_ok=True)  # real dir, never a symlink
        staging, staged_md = self._stage_snapshot(clean, text)
        try:
            self._lint_ok(staged_md)
            self._scan_safe(staged_md)
            # Recheck the skills root immediately before publishing, then use
            # dir_fd-relative O_NOFOLLOW opens so a swapped root or destination
            # directory cannot redirect the write outside the workspace.
            self._check_skills_root()
            root_fd = os.open(self.skills_root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                try:
                    os.mkdir(clean, 0o755, dir_fd=root_fd)
                except FileExistsError:
                    raise SkillExistsError(
                        f"skill {clean!r} already exists; overwrite is denied"
                    ) from None
                try:
                    dest_fd = os.open(
                        clean, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd
                    )
                except OSError as exc:
                    if exc.errno == errno.ELOOP:
                        raise SkillStoreError(
                            f"skill path contains a symlink: {clean!r}"
                        ) from exc
                    raise
                try:
                    staged_fd = os.open(
                        staged_md.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                    )
                    try:
                        os.link(
                            SKILL_FILE,
                            SKILL_FILE,
                            src_dir_fd=staged_fd,
                            dst_dir_fd=dest_fd,
                            follow_symlinks=False,
                        )
                    finally:
                        os.close(staged_fd)
                except FileExistsError:
                    # Leave any potentially replaced destination untouched.
                    raise SkillExistsError(
                        f"skill {clean!r} already exists; overwrite is denied"
                    ) from None
                finally:
                    os.close(dest_fd)
            finally:
                os.close(root_fd)
            return dest_dir / SKILL_FILE
        finally:
            shutil.rmtree(staging, ignore_errors=True)  # clean only owned staging

    def search(self, query: str, limit: int = 5) -> list[SkillSummary]:
        """Rank published skills by relevance, surfacing only safe ones."""
        try:
            cap = max(1, min(int(limit), _MAX_SEARCH_LIMIT))
        except (TypeError, ValueError):
            cap = 5
        self._check_skills_root()  # reject a root swapped for a symlink after init
        root = self.skills_root
        if (not self._allow_symlinks and root.is_symlink()) or not root.is_dir():  # reads never create a missing skills folder
            return []
        candidates: list[SkillSummary] = []
        for entry in sorted(root.iterdir()):
            try:
                clean, text, skill_file = self._load_verified(entry.name)
            except (SkillValidationError, SkillStoreError, OSError):
                continue  # never surface unsafe or invalid files
            if legacy_auto_capture(text) or (
                clean.startswith("auto-")
                and (
                    clean.startswith("auto-other-tool")
                    or "select an authorized tool and verify the result." in text.lower()
                )
            ):
                continue
            fm = parse_frontmatter(text)
            candidates.append(
                SkillSummary(
                    name=clean,
                    description=fm.get("description", ""),
                    path=str(skill_file),
                )
            )
        return rank_skills(query, candidates, limit=cap)

    def update(self, name: str, markdown: str) -> Path:
        """Validate, lint, scan, then atomically replace an existing SKILL.md.

        Allows Jaeger to evolve a previously learned procedure while keeping
        ``save()`` strictly non-overwriting and preserving every safety gate
        (scope, O_NOFOLLOW symlink checks, hard validator, linter, skills-guard).
        """
        clean = clean_skill_name(name)
        text = validate_skill_markdown(clean, markdown)
        skill_dir = self._skill_dir(clean)
        skill_file = skill_dir / SKILL_FILE
        if skill_file.is_symlink() or not skill_file.is_file():
            raise SkillStoreError(f"skill {clean!r} not found; use save() to create a new skill")

        staging, staged_md = self._stage_snapshot(clean, text)
        try:
            self._lint_ok(staged_md)
            self._scan_safe(staged_md)
            self._check_skills_root()
            root_fd = os.open(self.skills_root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                try:
                    dest_fd = os.open(
                        clean, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd
                    )
                except OSError as exc:
                    if exc.errno == errno.ELOOP:
                        raise SkillStoreError(f"skill path contains a symlink: {clean!r}") from exc
                    raise
                try:
                    staged_fd = os.open(
                        staged_md.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                    )
                    try:
                        os.replace(
                            SKILL_FILE,
                            SKILL_FILE,
                            src_dir_fd=staged_fd,
                            dst_dir_fd=dest_fd,
                        )
                    finally:
                        os.close(staged_fd)
                finally:
                    os.close(dest_fd)
            finally:
                os.close(root_fd)
            return skill_file
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    def evolve(self, name: str, markdown: str, *, base_markdown: str | None = None) -> Path:
        """Safely evolve an existing skill via three-way merge (preserving owner frontmatter/body edits)."""
        clean = clean_skill_name(name)
        try:
            _, existing, _ = self._load_verified(clean)
        except SkillStoreError:
            return self.save(clean, markdown)
        base = base_markdown if base_markdown is not None else existing
        merged = merge_skill_markdown(base, existing, markdown)
        return self.update(clean, merged.text)

    def load(self, name: str) -> str:
        """Return the stored SKILL.md body after rechecking scope, validator, scanner."""
        _, text, _ = self._load_verified(name)
        return text
