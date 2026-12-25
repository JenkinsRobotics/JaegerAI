# health: allow JH009 -- merged 0.0.9-dev intake module; follow-up split tracked separately
"""Knowledge index: FTS5 over items and wiki pages, local embeddings, cited search.

Lexical search runs on the intake database's own FTS5 table (BM25 with column
weights, so a title hit outranks a body hit) and on a wiki-page FTS5 table kept
in sync with the local wiki, so a query works offline with no model at all.
Semantic ranking adds embeddings from the free local embedding model through
Ollama on loopback — the same refusal rules as triage apply (no cloud model, no
hosted provider, no API key) — and the vectors live in the intake ``embeddings``
table behind a small ``put_vectors`` / ``iter_vectors`` interface that the planned
vector pack can adopt.  When the local model is unreachable the item stays
pending and search answers lexically; there is no cloud fallback anywhere.

Every hit carries what an answer needs to cite it: the source link, the source
and the date, plus a snippet from the item text.  ``format_cited_answer`` renders
an answer followed by numbered citations.
"""

from __future__ import annotations

import json
import math
import re
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Mapping, Protocol, Sequence
from urllib.parse import unquote, urlparse

from jaeger_memory.wiki import LocalWikiStore, WikiStoreError

from .redact import scrub_item_text
from .store import IntakeStore
from .triage import DEFAULT_HOST, DEFAULT_PORT, CloudModelRefused, ModelUnavailable, assert_local_model

EMBEDDING_MODEL = "qwen3-embedding:0.6b"
EMBEDDING_DIM = 1024
#: Chunk size / overlap in characters; one vector per chunk.
CHUNK_CHARS = 1_200
CHUNK_OVERLAP = 200
#: Reciprocal-rank-fusion constant; 60 is the standard choice.
RRF_K = 60
#: Chunks sent to the embedding model per request (bounds one call's size).
EMBED_BATCH = 32
MAX_RESULTS = 50
MAX_SNIPPET_CHARS = 400


class EmbeddingProvider(Protocol):
    """Transport contract for the local embedding model (injectable, so tests never need Ollama)."""

    model: str

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class OllamaEmbeddingClient:
    """Local Ollama embedding client (``/api/embed``).  Loopback only, never an API key."""

    def __init__(
        self,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        *,
        model: str = EMBEDDING_MODEL,
        timeout: float = 60.0,
        api_key: str = "",
    ) -> None:
        if api_key:
            raise CloudModelRefused("intake never uses API keys")
        assert_local_model(model, host=host)
        self.host = host
        self.port = int(port)
        self.model = model
        self.timeout = float(timeout)

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        assert_local_model(self.model, host=self.host)
        payload = {"model": self.model, "input": [str(text) for text in texts]}
        body = json.dumps(payload).encode("utf-8")
        try:
            import urllib.request

            request = urllib.request.Request(
                f"{self.base_url}/api/embed",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(request, timeout=self.timeout) as response:  # noqa: S310 - loopback only
                raw = response.read()
        except Exception as exc:  # noqa: BLE001 - connection refused / timeout / HTTP error
            raise ModelUnavailable(f"local embedding model unreachable: {type(exc).__name__}") from exc
        try:
            data = json.loads(raw.decode("utf-8"))
        except ValueError as exc:
            raise ModelUnavailable("local embedding model returned non-JSON") from exc
        vectors = data.get("embeddings") if isinstance(data, Mapping) else None
        if not isinstance(vectors, list) or len(vectors) != len(texts):
            raise ModelUnavailable("local embedding model returned the wrong vector count")
        out: list[list[float]] = []
        for vector in vectors:
            if not isinstance(vector, list) or not vector or not all(isinstance(x, (int, float)) for x in vector):
                raise ModelUnavailable("local embedding model returned a bad vector")
            out.append([float(x) for x in vector])
        return out


# ------------------------------------------------------------------ vectors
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


_LINK_SOURCES = {"notes": "notes", "reminders": "reminders", "calendar": "calendar", "message": "mail"}


def resolve_link(link: str) -> dict[str, Any]:
    """Resolve a source link to what it points at, without opening anything.

    ``file`` links carry an absolute path; the other schemes name the intake
    source and the native id that the item was stored under.
    """
    parsed = urlparse(str(link or ""))
    scheme = parsed.scheme.lower()
    if scheme == "file":
        path = unquote(parsed.path)
        return {"scheme": "file", "path": path, "exists": Path(path).exists()}
    if scheme == "wiki":
        return {"scheme": "wiki", "path": unquote(parsed.netloc + parsed.path).strip("/")}
    if scheme in _LINK_SOURCES:
        parts = [part for part in unquote(parsed.path).split("/") if part]
        source_id = parts[-1] if parts else ""
        if len(parts) >= 3 and parts[-2] == "pk":
            source_id = f"{parts[-3]}:pk:{parts[-1]}"
        return {"scheme": scheme, "source": _LINK_SOURCES[scheme], "source_id": source_id, "path": ""}
    return {"scheme": scheme, "path": unquote(parsed.path)}


# ------------------------------------------------------------------ the index
class KnowledgeIndex:
    """FTS5 + local embeddings over the intake store; one instance per intake database."""

    def __init__(
        self,
        store: IntakeStore,
        *,
        embedder: EmbeddingProvider | None = None,
        wiki: LocalWikiStore | None = None,
        chunk_chars: int = CHUNK_CHARS,
        chunk_overlap: int = CHUNK_OVERLAP,
    ) -> None:
        self._store = store
        self._embedder = embedder
        self._wiki = wiki
        self._chunk_chars = max(200, int(chunk_chars))
        self._chunk_overlap = max(0, min(int(chunk_overlap), self._chunk_chars // 2))
        #: ``lexical`` or ``hybrid`` for the most recent search (``lexical`` when the model is down).
        self.last_query_mode = "lexical"
        self.ensure_schema()

    @property
    def model(self) -> str:
        return str(getattr(self._embedder, "model", "") or "")

    @property
    def embedder(self) -> EmbeddingProvider | None:
        return self._embedder

    def ensure_schema(self) -> None:
        with self._store._session() as conn:  # noqa: SLF001 - same-package store
            conn.executescript(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS wiki_fts USING fts5(path UNINDEXED, title, text);
                CREATE TABLE IF NOT EXISTS wiki_pages_state (
                    path TEXT PRIMARY KEY,
                    mtime INTEGER NOT NULL DEFAULT 0,
                    size INTEGER NOT NULL DEFAULT 0,
                    indexed_at REAL NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS embeddings_model ON embeddings (model);
                """
            )

    # ------------------------------------------------------------------ chunking
    @staticmethod
    def chunk_text(text: str, *, chunk_chars: int = CHUNK_CHARS, overlap: int = CHUNK_OVERLAP) -> list[str]:
        """Deterministic word-aligned windows with overlap; the same text always yields the same chunks."""
        body = str(text or "").strip()
        if not body:
            return []
        chunks: list[str] = []
        start, size = 0, len(body)
        while start < size:
            end = min(size, start + max(1, int(chunk_chars)))
            if end < size:
                cut = body.rfind(" ", start + (end - start) // 2, end)
                if cut > start:
                    end = cut
            chunk = body[start:end].strip()
            if chunk:
                chunks.append(chunk)
            if end >= size:
                break
            start = max(end - max(0, int(overlap)), start + 1)
        return chunks

    # ------------------------------------------------------------------ vector interface
    def put_vectors(self, item_id: str, vectors: Sequence[Sequence[float]], *, model: str = "") -> None:
        """Replace every chunk vector of one item (the interface the vector pack can adopt)."""
        with self._store._session() as conn:  # noqa: SLF001 - same-package store
            conn.execute("DELETE FROM embeddings WHERE item_id=?", (item_id,))
            conn.executemany(
                "INSERT INTO embeddings (item_id, chunk, vector, model) VALUES (?,?,?,?)",
                [(item_id, index, pack_vector(vector), str(model or self.model)) for index, vector in enumerate(vectors)],
            )

    def vectors(self, item_id: str) -> list[tuple[int, list[float]]]:
        with self._store._session() as conn:  # noqa: SLF001 - same-package store
            rows = conn.execute(
                "SELECT chunk, vector FROM embeddings WHERE item_id=? ORDER BY chunk", (item_id,)
            ).fetchall()
        return [(int(r[0]), unpack_vector(bytes(r[1]))) for r in rows]

    def iter_vectors(self, *, model: str = "") -> Iterator[tuple[str, int, list[float]]]:
        """Stream every stored vector ``(item_id, chunk, vector)``, optionally for one model."""
        with self._store._session() as conn:  # noqa: SLF001 - same-package store
            rows = conn.execute(
                "SELECT item_id, chunk, vector FROM embeddings WHERE ?='' OR model=? ORDER BY item_id, chunk",
                (str(model), str(model)),
            ).fetchall()
        for row in rows:
            yield str(row[0]), int(row[1]), unpack_vector(bytes(row[2]))

    def vector_count(self) -> int:
        with self._store._session() as conn:  # noqa: SLF001 - same-package store
            row = conn.execute("SELECT COUNT(*) FROM embeddings").fetchone()
        return int(row[0]) if row else 0

    # ------------------------------------------------------------------ indexing
    def index_items(self, item_ids: Sequence[str]) -> dict[str, int]:
        """Chunk and embed items; items whose model call failed stay pending for a retry."""
        counts = {"indexed": 0, "pending": 0, "empty": 0}
        if self._embedder is None:
            counts["pending"] = len([i for i in item_ids if (self._store.item(i) or {}).get("text")])
            return counts
        plan: list[tuple[str, int]] = []
        texts: list[str] = []
        wanted: dict[str, dict[str, Any]] = {}
        for item_id in item_ids:
            item = self._store.item(item_id)
            if not item:
                continue
            chunks = self.chunk_text(item["text"], chunk_chars=self._chunk_chars, overlap=self._chunk_overlap)
            if not chunks:
                self.put_vectors(item_id, [])
                counts["empty"] += 1
                continue
            wanted[item_id] = item
            for index, chunk in enumerate(chunks):
                plan.append((item_id, index))
                texts.append(f"{item['title']}\n{chunk}" if item.get("title") else chunk)
        if not texts:
            return counts
        vectors: list[list[float]] = []
        for start in range(0, len(texts), EMBED_BATCH):
            try:
                vectors.extend(self._embedder.embed(texts[start : start + EMBED_BATCH]))
            except ModelUnavailable:
                counts["pending"] += len(wanted)
                return counts
            except CloudModelRefused:
                raise
        if len(vectors) != len(plan):
            counts["pending"] += len(wanted)
            return counts
        with self._store._session() as conn:  # noqa: SLF001 - same-package store
            conn.executemany("DELETE FROM embeddings WHERE item_id=?", [(item_id,) for item_id in wanted])
            conn.executemany(
                "INSERT INTO embeddings (item_id, chunk, vector, model) VALUES (?,?,?,?)",
                [(item_id, index, pack_vector(vector), self.model) for (item_id, index), vector in zip(plan, vectors)],
            )
        counts["indexed"] = len(wanted)
        return counts

    def index_pending(self, limit: int = 50) -> dict[str, int]:
        """Embed items that have text but no vectors yet (new since the last pass, or a retried failure)."""
        with self._store._session() as conn:  # noqa: SLF001 - same-package store
            rows = conn.execute(
                "SELECT i.item_id FROM items i LEFT JOIN embeddings e ON e.item_id = i.item_id "
                "WHERE i.text != '' AND e.item_id IS NULL ORDER BY i.ingested_at, i.item_id LIMIT ?",
                (int(limit),),
            ).fetchall()
        return self.index_items([str(r[0]) for r in rows])

    def pending_count(self) -> int:
        with self._store._session() as conn:  # noqa: SLF001 - same-package store
            row = conn.execute(
                "SELECT COUNT(*) FROM items i LEFT JOIN embeddings e ON e.item_id = i.item_id WHERE i.text != '' AND e.item_id IS NULL"
            ).fetchone()
        return int(row[0]) if row else 0

    # ------------------------------------------------------------------ wiki pages
    def sync_wiki(self, wiki: LocalWikiStore | None = None) -> int:
        """(Re)index changed wiki pages and drop removed ones; returns the number of pages written."""
        store = wiki or self._wiki
        if store is None:
            return 0
        pages = store.browse()
        written = 0
        with self._store._session() as conn:  # noqa: SLF001 - same-package store
            known = {str(r[0]): (int(r[1]), int(r[2])) for r in conn.execute("SELECT path, mtime, size FROM wiki_pages_state")}
            seen: set[str] = set()
            for page in pages:
                path = str(page["path"])
                seen.add(path)
                stamp = (int(page.get("mtime") or 0), int(page.get("size") or 0))
                if known.get(path) == stamp:
                    continue
                try:
                    content = str(store.read_page(path).get("content") or "")
                except (WikiStoreError, FileNotFoundError, OSError):  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
                    continue
                title = next((line.lstrip("# ").strip() for line in content.splitlines() if line.startswith("#")), page.get("name", ""))
                conn.execute("DELETE FROM wiki_fts WHERE path=?", (path,))
                conn.execute(
                    "INSERT INTO wiki_fts (path, title, text) VALUES (?,?,?)",
                    (path, scrub_item_text(title, limit=300), scrub_item_text(content)),
                )
                conn.execute(
                    "INSERT INTO wiki_pages_state (path, mtime, size, indexed_at) VALUES (?,?,?,?) "
                    "ON CONFLICT(path) DO UPDATE SET mtime=excluded.mtime, size=excluded.size, indexed_at=excluded.indexed_at",
                    (path, stamp[0], stamp[1], time.time()),
                )
                written += 1
            for path in set(known) - seen:
                conn.execute("DELETE FROM wiki_fts WHERE path=?", (path,))
                conn.execute("DELETE FROM wiki_pages_state WHERE path=?", (path,))
        return written

    # ------------------------------------------------------------------ search
    def search(
        self,
        query: str,
        *,
        sources: Sequence[str] | str | None = None,
        people: Sequence[str] | str | None = None,
        since: float | str | None = None,
        limit: int = 10,
    ) -> list[SearchHit]:
        """Ranked chunks with link, source and date; lexical always, embeddings when the local model answers."""
        tokens = _tokens(query)
        if not tokens:
            return []
        limit = max(1, min(int(limit), MAX_RESULTS))
        want_items, want_wiki = _source_filters(sources)
        names = _names(people)
        since_ts = _since(since)
        query_vector = self._query_vector(str(query))
        lexical: dict[str, float]
        vector: dict[str, tuple[float, int]]
        with self._store._session() as conn:  # noqa: SLF001 - same-package store
            if want_items is not None and not want_items:
                lexical_rows = []
                vector = {}
            else:
                lexical_rows = self._lexical_rows(conn, tokens, want_items, names, since_ts, limit * 4)
                vector = self._vector_rows(conn, query_vector, want_items, names, since_ts, limit * 4)
            wiki_rows = self._wiki_rows(conn, tokens, limit * 4) if want_wiki else []
        lexical = {row[0]: float(row[6]) for row in lexical_rows}
        fused = _rrf({"lexical": list(lexical), "vector": list(vector)})
        hits: list[SearchHit] = []
        by_id = {row[0]: row for row in lexical_rows}
        for rank, (key, score) in enumerate(fused.items(), 1):
            row = by_id.get(key)
            if row is None:
                row = self._row_for_vector(key, names, since_ts)
                if row is None:
                    continue
            hits.append(self._hit(row, rank, score, key in vector, key in lexical, vector.get(key, (0.0, 0))[1]))
        for row in wiki_rows:
            hits.append(self._wiki_hit(row))
        hits.sort(key=lambda hit: hit.rank)
        return hits[:limit]

    def knowledge_search(self, query: str, **kwargs: Any) -> list[SearchHit]:
        return self.search(query, **kwargs)

    # ------------------------------------------------------------------ search internals
    def _lexical_rows(
        self,
        conn: Any,
        tokens: Sequence[str],
        want_items: set[str] | None,
        names: Sequence[str],
        since_ts: float | None,
        limit: int,
    ) -> list[tuple[Any, ...]]:
        match = " ".join(f'"{token}"*' for token in tokens[:8])
        sql, args = (
            "SELECT i.item_id, i.source, i.title, i.ts, i.link, i.text, bm25(items_fts, 8.0, 1.0, 2.0) AS score, "
            "snippet(items_fts, 2, '[', ']', '…', 16) AS snip, i.people_json "
            "FROM items_fts JOIN items i ON i.item_id = items_fts.item_id WHERE items_fts MATCH ?",
            [match],
        )
        sql, args = _item_filters(sql, args, want_items, since_ts, limit)
        rows = conn.execute(sql, args).fetchall()
        return [row for row in rows if _people_match(json.loads(row[8] or "[]"), names)]

    def _row_for_vector(self, item_id: str, names: Sequence[str], since_ts: float | None) -> tuple[Any, ...] | None:
        item = self._store.item(item_id)
        if item is None or not _people_match(item.get("people") or [], names):
            return None
        if since_ts is not None and float(item.get("ts") or 0) < since_ts:
            return None
        return (
            item_id, item["source"], item["title"], item["ts"], item["link"], item["text"], 0.0, "", json.dumps(item.get("people") or []),
        )

    def _query_vector(self, query: str) -> list[float] | None:
        """Embed the query before the store session opens (the model call must not hold the store lock)."""
        if self._embedder is None or self.vector_count() == 0:
            return None
        try:
            vector = self._embedder.embed([query])[0]
        except ModelUnavailable:
            self.last_query_mode = "lexical"
            return None
        except CloudModelRefused:
            raise
        self.last_query_mode = "hybrid"
        return vector

    def _vector_rows(
        self,
        conn: Any,
        query_vector: list[float] | None,
        want_items: set[str] | None,
        names: Sequence[str],
        since_ts: float | None,
        limit: int,
    ) -> dict[str, tuple[float, int]]:
        if query_vector is None:
            return {}
        sql = "SELECT e.item_id, e.chunk, e.vector, i.people_json, i.ts FROM embeddings e JOIN items i ON i.item_id = e.item_id WHERE 1=1"
        args: list[Any] = []
        sql, args = _item_filters(sql, args, want_items, since_ts, 0)
        best: dict[str, tuple[float, int]] = {}
        for item_id, chunk, blob, people_json, ts in conn.execute(sql, args):
            if not _people_match(json.loads(people_json or "[]"), names):
                continue
            score = cosine(query_vector, unpack_vector(bytes(blob)))
            if score <= 0.0:
                continue
            current = best.get(str(item_id))
            if current is None or score > current[0]:
                best[str(item_id)] = (score, int(chunk))
        ranked = sorted(best.items(), key=lambda kv: (-kv[1][0], kv[0]))[:limit]
        return dict(ranked)

    def _wiki_rows(self, conn: Any, tokens: Sequence[str], limit: int) -> list[tuple[Any, ...]]:
        match = " ".join(f'"{token}"*' for token in tokens[:8])
        try:
            return conn.execute(
                "SELECT path, title, bm25(wiki_fts, 4.0, 1.0) AS score, snippet(wiki_fts, 2, '[', ']', '…', 16) "
                "FROM wiki_fts WHERE wiki_fts MATCH ? ORDER BY score LIMIT ?",
                (match, int(limit)),
            ).fetchall()
        except Exception:  # noqa: BLE001 - an unsynced or damaged index answers with items only  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
            return []

    def _hit(self, row: tuple[Any, ...], rank: int, score: float, in_vector: bool, in_lexical: bool, chunk_index: int) -> SearchHit:
        item_id, source, title, ts, link, text = str(row[0]), str(row[1]), str(row[2]), float(row[3] or 0), str(row[4]), str(row[5])
        snippet = str(row[7] or "")
        chunks = self.chunk_text(text, chunk_chars=self._chunk_chars, overlap=self._chunk_overlap)
        if in_vector:
            chunk = chunks[chunk_index] if 0 <= chunk_index < len(chunks) else (chunks[0] if chunks else "")
        else:
            chunk = _first_chunk_with(chunks, snippet) or (chunks[0] if chunks else "")
        people = json.loads(row[8] or "[]") if len(row) > 8 else []
        return SearchHit(
            item_id=item_id,
            source=source,
            title=title,
            link=link,
            ts=ts,
            date=iso_date(ts),
            snippet=snippet,
            chunk=chunk[:MAX_SNIPPET_CHARS],
            score=score,
            rank=rank,
            match="hybrid" if (in_vector and in_lexical) else ("vector" if in_vector else "lexical"),
            people=[p for p in people if isinstance(p, Mapping)],
            model=self.model if in_vector else "",
        )

    def _wiki_hit(self, row: tuple[Any, ...]) -> SearchHit:
        path = str(row[0])
        return SearchHit(
            item_id=f"wiki:{path}",
            source="wiki",
            title=str(row[1] or path.rsplit("/", 1)[-1]),
            link=f"wiki://{path}",
            snippet=str(row[3] or ""),
            chunk=str(row[3] or "")[:MAX_SNIPPET_CHARS],
            rank=MAX_RESULTS + 1,
            match="lexical",
            wiki_path=path,
        )


def knowledge_search(query: str, *, index: KnowledgeIndex, **kwargs: Any) -> list[SearchHit]:
    """Module-level form of the query tool: ranked chunks with link, source and date."""
    return index.search(query, **kwargs)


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


class IntakeIndex:
    """Cited full-text search over the intake store (missing-file & alias aware)."""

    def __init__(self, store: IntakeStore) -> None:
        self.store = store

    def search(
        self,
        query: str,
        *,
        sources: Sequence[str] | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Ranked hits with item_id, source, title, link, timestamp and snippet."""
        match = fts_match_query(query)
        if not match:
            return []
        sql = [
            """
            SELECT i.item_id AS item_id,
                   i.source AS source,
                   i.source_id AS source_id,
                   i.title AS title,
                   i.link AS link,
                   i.ts AS ts,
                   i.missing_since AS missing_since,
                   i.last_seen_at AS last_seen_at,
                   i.moved_to AS moved_to,
                   snippet(items_fts, %d, '[', ']', ' ... ', 12) AS snippet
            FROM items_fts
            JOIN items i ON i.item_id = items_fts.item_id
            WHERE items_fts MATCH ?
            """
            % self._text_col_idx()
        ]
        params: list[Any] = [match]
        if sources:
            sql.append("AND i.source IN (%s)" % ",".join("?" for _ in sources))
            params.extend(sources)
        sql.append("ORDER BY rank LIMIT ?")
        params.append(int(limit))
        hits = self.store.fetch_all(" ".join(sql), tuple(params))
        for hit in hits:
            self._apply_citation_state(hit)
        return hits

    def _text_col_idx(self) -> int:
        cols = [row["name"] for row in self.store.fetch_all("PRAGMA table_info(items_fts)")]
        return cols.index("text") if "text" in cols else 2

    def _resolve_alias(self, item_id: str) -> dict[str, Any] | None:
        """Follow ``moved_to`` links to the row that currently holds the content."""
        seen: set[str] = set()
        current = item_id
        for _ in range(MAX_ALIAS_HOPS):
            if current in seen:
                return None
            seen.add(current)
            row = self.store.get_item(current)
            if row is None:
                return None
            moved_to = row.get("moved_to")
            if not moved_to:
                return row
            current = str(moved_to)
        return None

    def _apply_citation_state(self, hit: dict[str, Any]) -> None:
        """Flag a hit whose source is gone and drop its dead link."""
        moved_to = hit.get("moved_to")
        if moved_to:
            live = self._resolve_alias(str(moved_to))
            if live is not None and live.get("missing_since") is None:
                hit["link"] = live["link"]
                hit["source_gone"] = False
                return
            hit["link"] = None
            hit["source_gone"] = True
        elif hit.get("missing_since") is not None:
            hit["link"] = None
            hit["source_gone"] = True
        else:
            hit["source_gone"] = False
        if hit["source_gone"]:
            hit["source_gone_label"] = "source gone (last seen %s)" % _last_seen_date(hit)


__all__ = [
    "IntakeIndex",
    "MAX_ALIAS_HOPS",
    "MAX_QUERY_TOKENS",
    "fts_match_query",
    "CHUNK_CHARS",
    "CHUNK_OVERLAP",
    "EMBEDDING_MODEL",
    "EmbeddingProvider",
    "KnowledgeIndex",
    "OllamaEmbeddingClient",
    "SearchHit",
    "answer_payload",
    "cosine",
    "format_cited_answer",
    "format_citations",
    "iso_date",
    "knowledge_search",
    "pack_vector",
    "resolve_link",
    "unpack_vector",
]
