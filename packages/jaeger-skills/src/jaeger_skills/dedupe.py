"""Canonical slugging and creation-time deduplication for auto-learned skills."""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Sequence
from pathlib import Path

from .store import clean_skill_name

logger = logging.getLogger(__name__)

_TOKEN_SPLIT_RE = re.compile(r"[^a-z0-9]+")
_FRONTMATTER_NAME_RE = re.compile(r"(?m)^name:\s*\S+\s*$")
_H1_RE = re.compile(r"(?m)^#\s+\S+\s*$")

_TOKEN_ALIASES: dict[str, str] = {
    "py": "python",
    "python3": "python",
    "python2": "python",
    "pip3": "pip",
    "tsx": "ts",
    "typescript": "ts",
    "jsx": "js",
    "javascript": "js",
    "mjs": "js",
    "cjs": "js",
    "npm": "node",
    "npx": "node",
    "pnpm": "node",
    "yarn": "node",
    "nodejs": "node",
    "jest": "vitest",
    "markdown": "md",
    "yml": "yaml",
    "htm": "html",
    "scss": "css",
    "sass": "css",
}

_NOISE_TOKENS: frozenset[str] = frozenset({
    "learned", "auto", "other", "tool", "shell", "load", "workspace",
    "skill", "skills", "search", "web", "fetch", "fetc", "sear", "work",
    "spac", "read", "write", "edit", "file", "files", "memory", "recall",
    "remember", "run", "check", "verify", "verified", "procedure",
    "engineering", "project", "source", "using", "with", "and", "for",
    "the", "when", "use", "modifying", "validating", "changes",
    "bash", "curl", "grep", "glob", "find", "cat", "ls", "echo", "sed",
    "awk", "head", "tail", "list", "dir", "stat", "info", "status",
    "session", "history", "note", "notes", "browse", "open",
})



def _normalize_token(raw: str) -> str:
    tok = str(raw or "").strip().lower().lstrip(".")
    if not tok:
        return ""
    tok = _TOKEN_ALIASES.get(tok, tok)
    if tok in _NOISE_TOKENS or len(tok) < 2:
        return ""
    return tok


def canonicalize_learned_tokens(
    exts: Iterable[str] = (),
    cmds: Iterable[str] = (),
) -> tuple[str, ...]:
    """Return sorted, alias-normalized concrete engineering tokens for a learned skill."""
    tokens: set[str] = set()
    for raw in (*exts, *cmds):
        for part in _TOKEN_SPLIT_RE.split(str(raw or "").lower()):
            norm = _normalize_token(part)
            if norm:
                tokens.add(norm)
    return tuple(sorted(tokens))


def canonicalize_learned_slug(
    exts: Sequence[str] = (),
    cmds: Sequence[str] = (),
    *,
    max_tokens: int = 3,
) -> str:
    """Build an order-independent canonical slug for a learned-* skill.

    Returns empty string when no concrete engineering tokens exist, preventing
    raw tool-call traces from being saved as skills.
    """
    tokens = canonicalize_learned_tokens(exts, cmds)
    if not tokens:
        return ""
    chosen = tokens[: max(1, int(max_tokens))]
    slug = "-".join(chosen)[:40].strip("-")
    if not slug:
        return ""
    try:
        return clean_skill_name(slug)
    except ValueError:
        logger.debug("Canonical learned slug rejected by clean_skill_name", exc_info=True)
        return ""


def _slug_tokens_from_name(name: str) -> set[str]:
    stem = str(name or "").strip().lower()
    stem = stem.removeprefix("learned-")
    out: set[str] = set()
    for part in _TOKEN_SPLIT_RE.split(stem):
        norm = _normalize_token(part)
        if norm:
            out.add(norm)
    return out


def _raw_slug_tokens_from_name(name: str) -> set[str]:
    stem = str(name or "").strip().lower().removeprefix("learned-")
    out: set[str] = set()
    for part in _TOKEN_SPLIT_RE.split(stem):
        tok = _TOKEN_ALIASES.get(part, part)
        if len(tok) >= 2:
            out.add(tok)
    return out


def is_low_signal_learned_slug(name: str) -> bool:
    """Return True when a learned-* slug consists purely of generic tool-trace noise."""
    cleaned = str(name or "").strip().lower()
    if not cleaned.startswith("learned-"):
        return False
    return not _slug_tokens_from_name(cleaned)
def _body_tokens(markdown: str) -> set[str]:
    out: set[str] = set()
    for part in _TOKEN_SPLIT_RE.split(str(markdown or "").lower()):
        norm = _normalize_token(part)
        if norm and len(norm) >= 3:
            out.add(norm)
    return out


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def retitle_skill_markdown(markdown: str, target_name: str) -> str:
    """Rewrite frontmatter name and top-level heading to target_name."""
    updated = _FRONTMATTER_NAME_RE.sub(f"name: {target_name}", markdown, count=1)
    updated = _H1_RE.sub(f"# {target_name}", updated, count=1)
    return updated


def find_near_duplicate_learned_skill(
    store_root: Path,
    candidate_name: str,
    candidate_md: str,
    *,
    slug_overlap_threshold: float = 0.66,
    body_similarity_threshold: float = 0.72,
) -> str | None:
    """Return an existing auto-learned learned-* skill name if candidate is a near-duplicate.

    Only learned-* directories are considered, including ones whose owner rewrite
    removed auto-learned markers. Skills outside the learned-* prefix are never matched.
    """
    skills_dir = store_root if store_root.name == "skills" else (store_root / "skills")
    if not skills_dir.is_dir():
        return None

    cand_clean = clean_skill_name(candidate_name)
    cand_slug_tokens = _slug_tokens_from_name(cand_clean)
    cand_body = _body_tokens(candidate_md)

    best_name: str | None = None
    best_score = 0.0

    for child in sorted(skills_dir.iterdir()):
        if not child.is_dir() or child.is_symlink():
            continue
        existing_name = child.name.strip().lower()
        if not existing_name.startswith("learned-"):
            continue
        md_path = child / "SKILL.md"
        if not md_path.is_file() or md_path.is_symlink():
            continue
        try:
            existing_md = md_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            logger.debug("Could not read existing skill %s", md_path, exc_info=True)
            continue
        # learned-* directories stay merge targets even if the owner removed auto markers.

        if existing_name == cand_clean:
            return existing_name

        ex_slug_tokens = _slug_tokens_from_name(existing_name)
        if cand_slug_tokens and ex_slug_tokens:
            if cand_slug_tokens == ex_slug_tokens:
                return existing_name
            slug_jacc = _jaccard(cand_slug_tokens, ex_slug_tokens)
            smaller = min(len(cand_slug_tokens), len(ex_slug_tokens))
            containment = len(cand_slug_tokens & ex_slug_tokens) / smaller if smaller else 0.0
            if slug_jacc >= slug_overlap_threshold or (smaller >= 2 and containment >= 1.0 and slug_jacc >= 0.5):
                if slug_jacc > best_score:
                    best_score = slug_jacc
                    best_name = existing_name
                continue
        elif not cand_slug_tokens and not ex_slug_tokens:
            # Order-independent exact match for legacy noise-only tool-sequence slugs.
            cand_raw = _raw_slug_tokens_from_name(cand_clean)
            ex_raw = _raw_slug_tokens_from_name(existing_name)
            if cand_raw and cand_raw == ex_raw:
                return existing_name

        body_jacc = _jaccard(cand_body, _body_tokens(existing_md))
        if body_jacc >= body_similarity_threshold and body_jacc > best_score:
            best_score = body_jacc
            best_name = existing_name

    return best_name


_REFINEMENTS_HEADING = "## Learned Refinements"
_STEP_PREFIX_RE = re.compile(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)")


def _normalize_line_for_dedupe(line: str) -> str:
    stripped = _STEP_PREFIX_RE.sub("", line.strip())
    return re.sub(r"\s+", " ", stripped).strip().lower()


def _extract_candidate_lines(markdown: str) -> list[str]:
    """Extract actionable body lines (bullets/steps) from incoming SKILL.md, ignoring frontmatter and headings."""
    body = str(markdown or "")
    if body.startswith("---\n"):
        _, _, rest = body[4:].partition("\n---\n")
        if rest:
            body = rest
    lines: list[str] = []
    in_fence = False
    for raw in body.splitlines():
        s = raw.strip()
        if s.startswith((chr(96) * 3, "~~~")):
            in_fence = not in_fence
            continue
        if in_fence or not s or s.startswith("#") or s == "---":
            continue
        if s.startswith(("-", "*", "+")) or re.match(r"^\d+[.)]\s+", s):
            lines.append(s)
    return lines


def merge_learned_skill_markdown(
    existing_md: str,
    incoming_md: str,
    *,
    max_chars: int = 8000,
) -> tuple[str, bool]:
    """Non-destructively merge genuinely new steps from incoming_md into existing_md.

    Preserves 100% of existing_md (frontmatter, body, and owner edits), skips lines whose
    normalized content is already present, and caps total size at max_chars.
    Returns (merged_markdown, changed).
    """
    base = str(existing_md or "")
    if not base.strip():
        return str(incoming_md or ""), True
    if len(base) >= max_chars:
        return base, False

    existing_norm: set[str] = set()
    for ln in base.splitlines():
        norm = _normalize_line_for_dedupe(ln)
        if norm:
            existing_norm.add(norm)

    additions: list[str] = []
    seen_new: set[str] = set()
    for ln in _extract_candidate_lines(incoming_md):
        norm = _normalize_line_for_dedupe(ln)
        if not norm or len(norm) < 12 or norm in existing_norm or norm in seen_new:
            continue
        seen_new.add(norm)
        bullet = f"- {_STEP_PREFIX_RE.sub('', ln).strip()}"
        additions.append(bullet)

    if not additions:
        return base, False

    base_lines = base.rstrip().splitlines()
    section_idx = next((i for i, ln in enumerate(base_lines) if ln.strip().lower() == _REFINEMENTS_HEADING.lower()), None)
    if section_idx is None:
        before, after = base.rstrip(), ""
        prefix = f"\n\n{_REFINEMENTS_HEADING}\n"
    else:
        end_idx = len(base_lines)
        in_fence = False
        for j in range(section_idx + 1, len(base_lines)):
            st = base_lines[j].strip()
            if st.startswith((chr(96) * 3, "~~~")):
                in_fence = not in_fence
                continue
            if not in_fence and st.startswith("#"):
                end_idx = j
                break
        before = "\n".join(base_lines[:end_idx]).rstrip()
        after = "\n".join(base_lines[end_idx:]).strip("\n")
        prefix = "\n"
    budget = max_chars - len(before) - len(after) - len(prefix) - 2
    if budget <= 0:
        return base, False

    kept: list[str] = []
    used = 0
    for item in additions:
        extra = len(item) + (1 if kept else 0)
        if used + extra > budget:
            break
        kept.append(item)
        used += extra

    if not kept:
        return base, False

    merged = before + prefix + "\n".join(kept) + "\n"
    if after:
        merged += "\n" + after + "\n"
    return merged, True


__all__ = [
    "canonicalize_learned_slug",
    "canonicalize_learned_tokens",
    "find_near_duplicate_learned_skill",
    "is_low_signal_learned_slug",
    "merge_learned_skill_markdown",
    "retitle_skill_markdown",
]
