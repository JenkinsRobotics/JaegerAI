"""Scalable request-aware skill retrieval and hint formatting."""

from __future__ import annotations

import logging
import math
import os
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .dedupe import is_low_signal_learned_slug
from .index import discover_safe_skill_entries
from .references import (
    DEFAULT_MAX_REF_BYTES,
    MAX_COMPANION_FILES,
    discover_skill_references,
    load_skill_reference,
)
from .store import clean_skill_name

logger = logging.getLogger(__name__)

_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")
_JS_ALIAS_RE = re.compile(r"\b([a-z0-9]{2,})\.js\b")
_HEADING_RE = re.compile(r"(?m)^#{1,2}\s+(.+?)\s*$")
_QUARANTINE_FILE = "quarantine_meta.json"
_GLOBAL_DISABLE_IDS = frozenset({"skills:index", "skills:auto"})
_PROTECTED_SUFFIXES = ("ss", "us", "is", "js", "ts", "os", "cs")

_STOPWORDS = frozenset(
    ["a", "about", "add", "after", "agent", "all", "also", "an", "and", "any", "are", "as", "at", "be", "been", "before", "being", "build", "building", "but", "by", "can", "change", "could", "day", "did", "do", "does", "doing", "done", "evening", "file", "files", "find", "for", "from", "get", "give", "good", "had", "has", "have", "hello", "help", "helpful", "here", "hey", "hi", "how", "in", "into", "is", "it", "its", "jaeger", "just", "like", "look", "make", "making", "me", "more", "morning", "most", "my", "need", "new", "no", "nope", "not", "now", "of", "ok", "okay", "on", "only", "or", "our", "out", "over", "playbook", "please", "procedure", "read", "set", "should", "show", "skill", "skills", "so", "some", "step", "steps", "stuff", "such", "tell", "than", "thank", "thanks", "that", "the", "their", "them", "then", "there", "these", "they", "thing", "things", "this", "those", "to", "today", "up", "us", "use", "used", "using", "very", "want", "was", "way", "we", "were", "what", "when", "where", "which", "who", "why", "will", "with", "workflow", "would", "write", "yes", "you", "your"]
)

_PARSED_DOC_CACHE: dict[tuple[str, int, int], _ParsedSkillDoc] = {}
_MAX_DOC_CACHE = 1024


@dataclass
class SkillMatch:
    """Single ranked skill match with companion references and conflict metadata."""

    name: str
    description: str
    source: str
    path: str
    score: float
    matched_terms: list[str] = field(default_factory=list)
    references: list[str] = field(default_factory=list)
    conflict_with: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name, "description": self.description, "source": self.source, "path": self.path,
            "score": round(float(self.score), 4), "matched_terms": list(self.matched_terms),
            "references": list(self.references), "conflict_with": list(self.conflict_with),
        }


@dataclass
class SkillRetrievalResult:
    """Structured outcome of request-aware skill retrieval."""

    query: str
    matches: list[SkillMatch] = field(default_factory=list)
    ambiguous: bool = False
    ambiguity_note: str = ""
    conflicts: list[tuple[str, str]] = field(default_factory=list)
    catalog_size: int = 0
    excluded_count: int = 0
    below_threshold: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "query": self.query, "matches": [m.to_dict() for m in self.matches],
            "ambiguous": self.ambiguous, "ambiguity_note": self.ambiguity_note,
            "conflicts": [list(p) for p in self.conflicts], "catalog_size": self.catalog_size,
            "excluded_count": self.excluded_count, "below_threshold": self.below_threshold,
        }


_AUTO_LEARNED_TAGS = frozenset({"auto-captured", "procedural-v2", "autodream"})
_CONVERSATIONAL_RE = re.compile(
    r"^(?:hi|hello|hey|yo|sup|good\s+(?:morning|afternoon|evening)|thanks?|thank\s+you|"
    r"how\s+are\s+you|what['’]?s\s+up|ok(?:ay)?|cool|great|nice|bye|goodbye)[!?. ]*$",
    re.IGNORECASE,
)
_ENGINEERING_CUES = frozenset({
    "fix", "edit", "patch", "implement", "refactor", "debug", "pytest", "vitest",
    "jest", "tsc", "eslint", "ruff", "mypy", "compile", "deploy", "migrate",
    "migration", "bug", "traceback", "exception", "crash", "failing", "test",
    "tests", "commit", "branch", "merge", "build", "lint", "typecheck", "install",
    "docker", "sql", "schema", "endpoint", "component", "css", "html", "tsx",
    "python", "python3", "typescript", "javascript", "rust", "cargo", "swift",
    "xcode", "npm", "pnpm", "yarn", "pip", "uv", "git",
})
_URL_CUE_RE = re.compile(r"(?:https?://|www\.)\S+|\b(?:[\w-]+\.)+(?:com|net|org|edu|gov|dev|io|ai|co|uk|app|info)\b(?:/\S*)?")
_FILE_EXT_CUE_RE = re.compile(
    r"\.(?:pyi?|js|[cm]js|jsx|tsx?|swift|rs|go|java|c|cc|cpp|h|hpp|rb|php|html?|css|scss|"
    r"sql|sh|zsh|ps1|toml|ya?ml|json|xml|vue|svelte|kt|dart|cs|md)\b"
)
_RESEARCH_CUES = frozenset({
    "compare", "comparison", "architecture", "architectures", "explain", "summarize",
    "summary", "research", "difference", "differences", "overview", "benchmark",
    "analyze", "analysis", "survey", "study", "matrix", "tradeoff", "tradeoffs",
    "pros", "cons", "documentation", "docs", "literature",
})
_RESEARCH_PHRASES = (
    "web search", "how does", "what is", "why does", "compare ", "difference between",
)


def classify_query_intent(query: str) -> str:
    """Classify a user request into conversational, research, engineering, or general."""
    raw = str(query or "").strip()
    if not raw:
        return "conversational"
    if _CONVERSATIONAL_RE.match(raw):
        return "conversational"
    lower = _URL_CUE_RE.sub(" ", raw.lower())
    tokens = set(_TOKEN_RE.findall(lower))
    eng_hits = len(tokens & _ENGINEERING_CUES) + (1 if _FILE_EXT_CUE_RE.search(lower) else 0)
    res_hits = len(tokens & _RESEARCH_CUES) + sum(1 for p in _RESEARCH_PHRASES if p in lower)
    if eng_hits >= 1 and eng_hits >= res_hits:
        return "engineering"
    if res_hits >= 1 and eng_hits == 0:
        return "research"
    return "engineering" if eng_hits > 0 else "general"


@dataclass(frozen=True)
class _ParsedSkillDoc:
    name_tokens: frozenset[str]
    trigger_tokens: frozenset[str]
    tag_tokens: frozenset[str]
    desc_tokens: frozenset[str]
    heading_tokens: frozenset[str]
    all_tokens: frozenset[str]
    trigger_phrases: tuple[str, ...]
    conflicts: frozenset[str]
    quarantined: bool
    is_auto_learned: bool = False
    is_low_signal_learned: bool = False


def _normalize_token(tok: str) -> str:
    if len(tok) <= 3 or tok.endswith(_PROTECTED_SUFFIXES):
        return tok
    if len(tok) > 4 and tok.endswith("ies"):
        return tok[:-3] + "y"
    if len(tok) > 6 and tok.endswith("ing"):
        stem = tok[:-3]
        return stem[:-1] if len(stem) >= 4 and stem[-1] == stem[-2] else stem
    if len(tok) > 5 and tok.endswith("ed"):
        stem = tok[:-2]
        return stem[:-1] if len(stem) >= 4 and stem[-1] == stem[-2] else stem
    if len(tok) > 4 and tok.endswith("s"):
        return tok[:-1]
    return tok


def _tokenize_with_map(text: str) -> dict[str, str]:
    """Return mapping ``canonical_token -> first_surface_token`` with stopwords removed."""
    lower = (text or "").lower()
    raw_tokens = _TOKEN_RE.findall(lower)
    for alias in _JS_ALIAS_RE.findall(lower):
        raw_tokens.append(f"{alias}js")
    out: dict[str, str] = {}
    for raw in raw_tokens:
        if raw in _STOPWORDS:
            continue
        norm = _normalize_token(raw)
        if norm not in _STOPWORDS and len(norm) >= 2 and norm not in out:
            out[norm] = raw
    return out


def _as_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [p for p in (x.strip().strip("'\"") for x in value.split(",")) if p]
    if isinstance(value, (list, tuple, set)):
        return [str(v).strip() for v in value if v is not None and str(v).strip()]
    return []


def _parse_rich_frontmatter(text: str) -> dict[str, Any]:
    """Parse YAML frontmatter including lists (`tags`, `triggers`, `conflicts`) safely."""
    if not (text or "").startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end == -1:
        return {}
    raw_block = text[3:end]
    try:
        loaded = yaml.safe_load(raw_block)
        if isinstance(loaded, dict):
            return loaded
    except yaml.YAMLError:
        logger.debug("Falling back to line-based frontmatter parser", exc_info=True)

    out: dict[str, Any] = {}
    list_key: str | None = None
    for line in raw_block.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if line.startswith((" ", "\t")) and stripped.startswith("-") and list_key:
            item = stripped[1:].strip().strip("'\"")
            if item:
                out.setdefault(list_key, []).append(item)
            continue
        list_key = None
        if ":" in line and not line.startswith((" ", "\t")):
            key, val = line.split(":", 1)
            k, v = key.strip(), val.strip()
            if not v:
                out[k] = []
                list_key = k
            elif v.startswith("[") and v.endswith("]"):
                out[k] = [x for x in (p.strip().strip("'\"") for p in v[1:-1].split(",")) if x]
            else:
                out[k] = v.strip("'\"")
    return out


def _is_truthy_flag(val: Any) -> bool:
    return val if isinstance(val, bool) else str(val or "").strip().lower() in ("true", "yes", "1")


def _parse_skill_doc(name: str, description: str, skill_md_path: Path) -> _ParsedSkillDoc:
    cache_key: tuple[str, int, int] | None = None
    try:
        st = skill_md_path.stat()
        cache_key = (str(skill_md_path), st.st_mtime_ns, st.st_size)
        if cache_key in _PARSED_DOC_CACHE:
            return _PARSED_DOC_CACHE[cache_key]
        raw_text = skill_md_path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        logger.debug("Could not read skill markdown %s for indexing", skill_md_path, exc_info=True)
        raw_text = ""

    fm = _parse_rich_frontmatter(raw_text)
    _, sep, body = raw_text.partition("\n---\n")
    headings = _HEADING_RE.findall(body if sep else raw_text)[:12]
    tags = _as_str_list(fm.get("tags"))
    triggers = _as_str_list(fm.get("triggers")) + _as_str_list(fm.get("keywords"))
    conflicts: set[str] = set()
    for item in _as_str_list(fm.get("conflicts")):
        try:
            conflicts.add(clean_skill_name(item))
        except ValueError:
            if clean := item.strip().lower():
                conflicts.add(clean)

    name_tokens = frozenset(_tokenize_with_map(name))
    trigger_tokens = frozenset(_tokenize_with_map(" ".join(triggers)))
    tag_tokens = frozenset(_tokenize_with_map(" ".join(tags)))
    desc_tokens = frozenset(_tokenize_with_map(description))
    heading_tokens = frozenset(_tokenize_with_map(" ".join(headings)))
    raw_tag_set = {t.strip().lower() for t in tags}
    is_auto_learned = (
        name.strip().lower().startswith("learned-")
        or bool(raw_tag_set & _AUTO_LEARNED_TAGS)
    )
    is_low_signal = is_low_signal_learned_slug(name)
    doc = _ParsedSkillDoc(
        name_tokens, trigger_tokens, tag_tokens, desc_tokens, heading_tokens,
        name_tokens | trigger_tokens | tag_tokens | desc_tokens | heading_tokens,
        tuple(t.lower() for t in triggers if len(t.strip()) >= 4 and " " in t.strip()),
        frozenset(conflicts), _is_truthy_flag(fm.get("quarantined")),
        is_auto_learned=is_auto_learned,
        is_low_signal_learned=is_low_signal,
    )
    if cache_key is not None:
        if len(_PARSED_DOC_CACHE) >= _MAX_DOC_CACHE:
            _PARSED_DOC_CACHE.clear()
        _PARSED_DOC_CACHE[cache_key] = doc
    return doc


def _add_excluded_name(excluded: set[str], raw_name: str) -> None:
    cleaned = str(raw_name or "").strip().lower()
    if not cleaned:
        return
    excluded.add(cleaned)
    try:
        canonical = clean_skill_name(cleaned)
    except ValueError:
        canonical = ""
    if canonical:
        excluded.add(canonical)


def normalize_skill_exclusions(
    exclude_names: Iterable[str] = (),
    disabled_ids: Iterable[str] = (),
) -> tuple[bool, set[str]]:
    """Normalize skill exclusion lists and disabled_ids (skills:index, skills:auto, skill:<name>, bare name)."""
    disabled_all = False
    excluded: set[str] = set()
    for n in exclude_names:
        _add_excluded_name(excluded, str(n or ""))
    for raw in disabled_ids:
        item = str(raw or "").strip().lower()
        if not item:
            continue
        if item in _GLOBAL_DISABLE_IDS:
            disabled_all = True
        elif item.startswith("skill:") and len(item) > 6:
            _add_excluded_name(excluded, item[6:].strip())
        elif ":" not in item:
            _add_excluded_name(excluded, item)
    return disabled_all, excluded


def is_skill_disabled(
    name: str,
    *,
    disabled_ids: Iterable[str] = (),
    exclude_names: Iterable[str] = (),
) -> bool:
    """Return True when name is blocked by global or per-skill exclusion rules."""
    disabled_all, excluded = normalize_skill_exclusions(exclude_names=exclude_names, disabled_ids=disabled_ids)
    if disabled_all:
        return True
    raw = str(name or "").strip().lower()
    if not raw:
        return False
    if raw in excluded:
        return True
    try:
        canonical = clean_skill_name(raw)
    except ValueError:
        logger.debug("Ignoring invalid disabled skill id %r", raw, exc_info=True)
        return False
    return canonical in excluded


_normalize_exclusions = normalize_skill_exclusions


def _count_present_excluded(
    stores: Sequence[tuple[str, str | os.PathLike[str], bool]],
    excluded: set[str],
) -> int:
    if not excluded:
        return 0
    found: set[str] = set()
    for _, raw_root, _ in stores:
        root = Path(raw_root)
        skills_root = root if root.name == "skills" else (root / "skills")
        if not skills_root.is_dir():
            continue
        for name in excluded:
            if name not in found and (skills_root / name / "SKILL.md").is_file():
                found.add(name)
    return len(found)


def _field_multiplier(doc: _ParsedSkillDoc, token: str) -> float:
    fields = ((3.0, doc.name_tokens), (2.8, doc.trigger_tokens), (2.5, doc.tag_tokens),
              (1.6, doc.desc_tokens), (1.2, doc.heading_tokens))
    weights = [w for w, field_set in fields if token in field_set]
    return ((max(weights) + 0.25 * (len(weights) - 1)) / 3.0) if weights else 0.0


def _score_skill(
    query_lower: str, q_map: dict[str, str], doc: _ParsedSkillDoc,
    name: str, df: Counter[str], catalog_size: int,
) -> tuple[float, list[str], frozenset[str]]:
    matched_canon = [t for t in q_map if t in doc.all_tokens]
    phrase_bonus = 0.0
    name_phrase = name.replace("-", " ").replace("_", " ")
    if name in query_lower or (len(name_phrase) >= 4 and name_phrase in query_lower):
        phrase_bonus += 0.35
    if any(p in query_lower for p in doc.trigger_phrases):
        phrase_bonus += 0.30
    if not matched_canon and phrase_bonus == 0.0:
        return 0.0, [], frozenset()

    max_idf = math.log((catalog_size + 1.5) / 1.5) + 0.5
    matched_idf = sum(
        (math.log((catalog_size + 1.5) / (df[t] + 0.5)) + 0.5) * _field_multiplier(doc, t)
        for t in matched_canon
    )
    query_idf = sum(
        (math.log((catalog_size + 1.5) / (df[t] + 0.5)) + 0.5) if df[t] > 0 else 0.55
        for t in q_map
    )
    coverage = matched_idf / max(query_idf, 1e-6)
    specificity = min(1.0, matched_idf / max(0.70 * max_idf, 1.0)) if matched_canon else 0.0
    return min(1.0, coverage * specificity + phrase_bonus), [q_map[t] for t in matched_canon], frozenset(matched_canon)


def _detect_conflicts_and_ambiguity(
    matches: list[SkillMatch], doc_by_name: dict[str, _ParsedSkillDoc], canon_by_name: dict[str, frozenset[str]],
) -> tuple[list[tuple[str, str]], bool, str]:
    conflicts_set: set[tuple[str, str]] = set()
    for i, a in enumerate(matches):
        for b in matches[i + 1 :]:
            if b.name in doc_by_name[a.name].conflicts or a.name in doc_by_name[b.name].conflicts:
                conflicts_set.add((a.name, b.name) if a.name < b.name else (b.name, a.name))
                if b.name not in a.conflict_with:
                    a.conflict_with.append(b.name)
                if a.name not in b.conflict_with:
                    b.conflict_with.append(a.name)

    ambiguous, ambiguity_note = False, ""
    if len(matches) >= 2 and matches[1].score >= 0.80 * matches[0].score:
        m1, m2 = matches[0], matches[1]
        t1, t2 = canon_by_name[m1.name], canon_by_name[m2.name]
        jaccard = (len(t1 & t2) / len(t1 | t2)) if (t1 | t2) else 0.0
        if jaccard >= 0.50 or not (t1 - t2) or not (t2 - t1):
            ambiguous = True
            ambiguity_note = (
                f"Closely matched skills ({m1.name}, {m2.name}) overlap on this request; "
                "inspect descriptions or disambiguate before loading."
            )
    return sorted(conflicts_set), ambiguous, ambiguity_note


def retrieve_relevant_skills(
    query: str, stores: Sequence[tuple[str, str | os.PathLike[str], bool]], *,
    cache_dir: str | os.PathLike[str] | None = None, exclude_names: Iterable[str] = (),
    disabled_ids: Iterable[str] = (), limit: int = 3, min_score: float = 0.22,
) -> SkillRetrievalResult:
    """Retrieve high-signal skills for a request using IDF-weighted scoring."""
    disabled_all, excluded = _normalize_exclusions(exclude_names, disabled_ids)
    if disabled_all:
        return SkillRetrievalResult(query=query, matches=[], catalog_size=0, excluded_count=0, below_threshold=False)

    excluded_count = _count_present_excluded(stores, excluded)
    store_symlinks = {label: allow for label, _, allow in stores}
    safe_entries = discover_safe_skill_entries(stores, cache_dir=cache_dir, exclude_names=excluded, max_per_store=500)

    catalog: list[tuple[Any, _ParsedSkillDoc]] = []
    for entry in safe_entries:
        skill_md = Path(entry.path)
        if (skill_md.parent / _QUARANTINE_FILE).exists():
            excluded_count += 1
            continue
        doc = _parse_skill_doc(entry.name, entry.description, skill_md)
        if doc.quarantined:
            excluded_count += 1
            continue
        catalog.append((entry, doc))

    catalog_size = len(catalog)
    q_map = _tokenize_with_map(query)
    if not catalog or not q_map:
        return SkillRetrievalResult(
            query=query, matches=[], catalog_size=catalog_size, excluded_count=excluded_count, below_threshold=True,
        )

    df: Counter[str] = Counter()
    for _, doc in catalog:
        df.update(doc.all_tokens)

    query_lower = (query or "").lower()
    intent = classify_query_intent(query)
    cap = max(1, min(int(limit), 20))
    scored = []
    for entry, doc in catalog:
        explicitly_named = entry.name.lower() in query_lower
        if doc.is_low_signal_learned and not explicitly_named:
            continue
        if doc.is_auto_learned and intent in ("conversational", "research") and not explicitly_named:
            continue
        score, matched_terms, matched_canon = _score_skill(query_lower, q_map, doc, entry.name, df, catalog_size)
        if doc.is_auto_learned and not explicitly_named:
            if len(matched_canon) < 2 and not any(p in query_lower for p in doc.trigger_phrases):
                continue
            score *= 0.75
        if score >= min_score:
            scored.append((score, entry, doc, matched_terms, matched_canon))

    if not scored:
        return SkillRetrievalResult(
            query=query, matches=[], catalog_size=catalog_size, excluded_count=excluded_count, below_threshold=True,
        )

    scored.sort(key=lambda item: (-item[0], item[1].name))
    matches: list[SkillMatch] = []
    canon_by_name: dict[str, frozenset[str]] = {}
    doc_by_name: dict[str, _ParsedSkillDoc] = {}
    for score, entry, doc, matched_terms, matched_canon in scored[:cap]:
        refs = discover_skill_references(Path(entry.path).parent, allow_symlinks=store_symlinks.get(entry.source, False))
        matches.append(SkillMatch(
            name=entry.name, description=entry.description, source=entry.source, path=entry.path,
            score=round(score, 4), matched_terms=matched_terms, references=refs,
        ))
        canon_by_name[entry.name] = matched_canon
        doc_by_name[entry.name] = doc

    conflicts, ambiguous, ambiguity_note = _detect_conflicts_and_ambiguity(matches, doc_by_name, canon_by_name)
    return SkillRetrievalResult(
        query=query, matches=matches, ambiguous=ambiguous, ambiguity_note=ambiguity_note,
        conflicts=conflicts, catalog_size=catalog_size, excluded_count=excluded_count, below_threshold=False,
    )


def format_relevant_skills_hint(result: SkillRetrievalResult, *, max_chars: int = 420) -> str:
    """Render a compact, bounded ``<relevant_skills>`` hint block for the trailing user turn."""
    if not result.matches:
        return ""
    budget = max(180, int(max_chars))
    header = (
        "<relevant_skills>\n"
        "Call `load_workspace_skill(name=...)` (with `reference_path=...` if listed) before acting:"
    )
    footer = "\n</relevant_skills>"

    body_lines = [
        f"\n- {m.name}" + (f" (refs: {', '.join(m.references[:2])})" if m.references else "")
        for m in result.matches
    ]
    if result.conflicts:
        pairs = ", ".join(f"{a} <-> {b}" for a, b in result.conflicts[:2])
        body_lines.append(f"\nConflicts: {pairs} (do not apply both blindly).")
    if result.ambiguous and result.ambiguity_note:
        body_lines.append(f"\nAmbiguous: {result.ambiguity_note}")

    used = len(header) + len(footer)
    kept: list[str] = []
    for line in body_lines:
        if used + len(line) <= budget:
            kept.append(line)
            used += len(line)
        else:
            remain = budget - used
            if remain > 16:
                kept.append(line[: remain - 3].rstrip() + "...")
            break
    if not kept:
        kept.append(f"\n- {result.matches[0].name}"[: max(0, budget - len(header) - len(footer))])
    return header + "".join(kept) + footer


__all__ = [
    "DEFAULT_MAX_REF_BYTES", "MAX_COMPANION_FILES", "SkillMatch", "SkillRetrievalResult",
    "classify_query_intent", "discover_skill_references", "format_relevant_skills_hint",
    "is_skill_disabled", "load_skill_reference", "normalize_skill_exclusions", "retrieve_relevant_skills",
]
