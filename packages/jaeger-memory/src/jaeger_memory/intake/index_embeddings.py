"""Pure vector math, search hits, citation formatting, and query-filter helpers for intake index."""

from __future__ import annotations

import math
import re
import struct
import time
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

RRF_K = 60
MAX_RESULTS = 50
MAX_SNIPPET_CHARS = 400

def pack_vector(vector: Sequence[float]) -> bytes:
    return struct.pack(f"<{len(vector)}f", *[float(x) for x in vector])


def unpack_vector(blob: bytes) -> list[float]:
    return list(struct.unpack(f"<{len(blob) // 4}f", blob))


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = na = nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    if na <= 0.0 or nb <= 0.0:
        return 0.0
    return dot / math.sqrt(na * nb)


# ------------------------------------------------------------------ hits and citations
@dataclass
class SearchHit:
    item_id: str
    source: str
    title: str
    link: str
    ts: float = 0.0
    date: str = ""
    snippet: str = ""
    chunk: str = ""
    score: float = 0.0
    rank: int = 0
    match: str = "lexical"
    people: list[dict[str, Any]] = field(default_factory=list)
    wiki_path: str = ""
    model: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "source": self.source,
            "title": self.title,
            "link": self.link,
            "ts": self.ts,
            "date": self.date,
            "snippet": self.snippet,
            "chunk": self.chunk[:MAX_SNIPPET_CHARS],
            "score": round(self.score, 6),
            "rank": self.rank,
            "match": self.match,
            "people": self.people,
            "wiki_path": self.wiki_path,
            "model": self.model,
        }


def iso_date(ts: float) -> str:
    try:
        return time.strftime("%Y-%m-%d", time.gmtime(float(ts))) if float(ts) > 0 else ""
    except (OverflowError, OSError, ValueError):  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
        return ""


def citation_line(hit: SearchHit, number: int) -> str:
    label = hit.title or hit.wiki_path or "untitled"
    when = f", {hit.date}" if hit.date else ""
    return f"{number}. [{label}]({hit.link}) — {hit.source}{when}"


def format_citations(hits: Sequence[SearchHit]) -> list[str]:
    return [citation_line(hit, number) for number, hit in enumerate(hits, 1)]


def format_cited_answer(answer: str, hits: Sequence[SearchHit], *, heading: str = "Sources:") -> str:
    """Render an answer followed by its numbered citations (markdown links back to the sources)."""
    parts = [str(answer or "").strip()] if str(answer or "").strip() else []
    if hits:
        parts.append(heading)
        parts.extend(format_citations(hits))
    return "\n".join(parts)


def answer_payload(answer: str, hits: Sequence[SearchHit]) -> dict[str, Any]:
    return {
        "answer": str(answer or ""),
        "formatted": format_cited_answer(answer, hits),
        "citations": [
            {
                "n": number,
                "item_id": hit.item_id,
                "source": hit.source,
                "title": hit.title,
                "date": hit.date,
                "link": hit.link,
            }
            for number, hit in enumerate(hits, 1)
        ],
    }



# ------------------------------------------------------------------ helpers
_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)


def _tokens(query: str) -> list[str]:
    seen: list[str] = []
    for token in _TOKEN_RE.findall(str(query or "")):
        clean = token.replace('"', "").replace("'", "").strip()
        if len(clean) >= 2 and clean.lower() not in seen:
            seen.append(clean.lower())
    if not seen:
        singles = [t for t in _TOKEN_RE.findall(str(query or "")) if len(t) == 1]
        seen = singles[:1]
    return seen[:8]


def _names(people: Sequence[str] | str | None) -> list[str]:
    if people is None:
        return []
    if isinstance(people, str):
        people = [people]
    return [str(p).strip().lower() for p in people if str(p).strip()]


def _people_match(people: Sequence[Mapping[str, Any]], names: Sequence[str]) -> bool:
    if not names:
        return True
    for person in people:
        if not isinstance(person, Mapping):
            continue
        hay = f"{person.get('display', '')} {person.get('handle', '')}".lower()
        if any(name in hay for name in names):
            return True
    return False


def _since(value: float | str | None) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(value)
    except ValueError:  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
        pass
    try:
        return float(time.mktime(time.strptime(str(value)[:10], "%Y-%m-%d")))
    except ValueError:  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
        return None


def _source_filters(sources: Sequence[str] | str | None) -> tuple[set[str] | None, bool]:
    if sources is None:
        return None, True
    items = [sources] if isinstance(sources, str) else list(sources)
    wanted = {str(s).strip().lower() for s in items if str(s).strip()}
    if not wanted:
        return None, True
    return {s for s in wanted if s != "wiki"}, ("wiki" in wanted)


def _item_filters(sql: str, args: list[Any], want_items: set[str] | None, since_ts: float | None, limit: int) -> tuple[str, list[Any]]:
    if want_items is not None:
        if not want_items:
            sql += " AND 1=0"
        else:
            sql += " AND i.source IN (" + ",".join("?" for _ in want_items) + ")"
            args.extend(sorted(want_items))
    if since_ts is not None:
        sql += " AND i.ts >= ?"
        args.append(float(since_ts))
    if limit:
        sql += " ORDER BY score LIMIT ?"
        args.append(int(limit))
    return sql, args


def _rrf(rankings: Mapping[str, Sequence[str]]) -> dict[str, float]:
    """Reciprocal rank fusion: every ranking votes 1/(k + rank) per result; ties keep lexical order."""
    votes: dict[str, float] = {}
    order: dict[str, int] = {}
    for name, keys in rankings.items():
        for rank, key in enumerate(keys, 1):
            votes[key] = votes.get(key, 0.0) + 1.0 / (RRF_K + rank)
            order.setdefault(key, rank if name == "lexical" else MAX_RESULTS + rank)
    return {key: votes[key] for key in sorted(votes, key=lambda k: (-votes[k], order[k]))}


def _first_chunk_with(chunks: Sequence[str], snippet: str) -> str:
    marker = re.search(r"\[([^\]]+)\]", snippet)
    needle = (marker.group(1) if marker else snippet).lower()
    for chunk in chunks:
        if needle and needle in chunk.lower():
            return chunk
    return ""


# ---------------------------------------------------------------------------
# KI-3b: IntakeIndex (FTS5 + keep-and-mark-missing + moved_to alias resolution)
# ---------------------------------------------------------------------------

_FTS_TOKEN_RE = re.compile(r"[\w@./+#-]+")
MAX_QUERY_TOKENS = 32
#: Hops followed when resolving a chain of renamed paths (a moved alias).
MAX_ALIAS_HOPS = 8


def fts_match_query(query: str | None) -> str | None:
    """Build a safe FTS5 MATCH expression: every token becomes a quoted phrase."""
    tokens = _FTS_TOKEN_RE.findall(query or "")[:MAX_QUERY_TOKENS]
    if not tokens:
        return None
    return " ".join('"' + token.replace('"', '""') + '"' for token in tokens)


def _last_seen_date(hit: dict[str, Any]) -> str:
    """Calendar date a source-gone item was last seen (UTC, ``YYYY-MM-DD``)."""
    ts = hit.get("last_seen_at") or hit.get("missing_since")
    if not ts:
        return "unknown"
    return time.strftime("%Y-%m-%d", time.gmtime(int(ts)))


