"""Knowledge index: FTS5 ranking with working links, local embeddings only, hybrid search, wiki pages, citations."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from jaeger_memory.intake import CloudModelRefused, IntakeStore, KnowledgeIndex, ModelUnavailable, OllamaEmbeddingClient
from jaeger_memory.intake.index import (
    SearchHit,
    answer_payload,
    format_cited_answer,
    format_citations,
    resolve_link,
)
from jaeger_memory.intake.readers.base import make_item
from .conftest import FakeEmbedder


def _commit(store: IntakeStore, items: list[dict], source: str) -> None:
    store.commit_items(cursor={"n": len(items)}, items=items, source=source, lane="backfill")


def _items(fx, files_root: Path) -> list[dict]:
    fx.write_tree(files_root, {"brief.md": "The gimbal motors need a torque check before Friday."}, mtime=1_700_000_000)
    return [
        make_item(source="notes", source_id="note-1", title="Droid parts", text="Jonathan said the droid parts ship on Monday.",
                  ts=1_700_000_000, link="notes://note/note-1", people=[{"role": "author", "handle": "jon@example.test", "display": "Jonathan Fixture"}]),
        make_item(source="reminders", source_id="rem-1", title="Order servo brackets", text="Check the bolt pattern", ts=1_700_100_000, link="reminders://reminder/rem-1"),
        make_item(source="documents", source_id="brief.md", title="brief.md", text="The gimbal motors need a torque check before Friday.",
                  ts=1_700_200_000, link=(files_root / "brief.md").as_uri()),
        make_item(source="desktop", source_id="weather.md", title="weather.md", text="Unrelated fixture about weather in the mountains", ts=1_700_300_000,
                  link="file:///nonexistent-weather.md"),
    ]


@pytest.fixture
def indexed(fx, store, files_root) -> KnowledgeIndex:
    items = _items(fx, files_root)
    _commit(store, items[:3], "notes")
    _commit(store, [items[1]], "reminders")
    _commit(store, [items[2]], "documents")
    _commit(store, [items[3]], "desktop")
    return KnowledgeIndex(store)


def test_lexical_search_is_ranked_with_working_links(indexed: KnowledgeIndex, store: IntakeStore) -> None:
    hits = indexed.search("gimbal")
    assert hits and indexed.last_query_mode == "lexical"
    assert [hit.source for hit in hits] == ["documents"], "only the file mentions the gimbal"
    hit = hits[0]
    assert hit.link.startswith("file://") and resolve_link(hit.link)["exists"] is True, "file links point at the real file"
    assert hit.date == "2023-11-17" and hit.rank == 1 and hit.snippet, "1_700_200_000 is 2023-11-17 05:46 UTC"
    assert "gimbal" in hit.chunk

    notes = indexed.search("droid parts")
    assert notes[0].source == "notes" and notes[0].link == "notes://note/note-1"
    resolved = resolve_link(notes[0].link)
    assert resolved["source"] == "notes" and store.item_by_source_id("notes", resolved["source_id"]) is not None
    assert [p["display"] for p in notes[0].people] == ["Jonathan Fixture"]


def test_title_hits_outrank_body_hits(indexed: KnowledgeIndex) -> None:
    hits = indexed.search("servo brackets")
    assert hits[0].source == "reminders", "the title carries the phrase; the body only has 'bolt pattern'"


def test_search_filters_by_source_people_and_date(indexed: KnowledgeIndex) -> None:
    assert [h.source for h in indexed.search("gimbal", sources=["notes"])] == []
    assert [h.source for h in indexed.search("gimbal", sources="documents")] == ["documents"]
    assert [h.source for h in indexed.search("droid parts", people=["jonathan fixture"])] == ["notes"]
    assert indexed.search("droid parts", people=["nobody else"]) == []
    assert indexed.search("droid parts", since=1_700_000_001) == []
    assert len(indexed.search("droid parts", since="2023-01-01")) == 1
    assert indexed.search("") == [] and indexed.search("   ") == []


def test_embeddings_come_from_the_local_provider_and_live_in_the_store(fx, store: IntakeStore, files_root: Path, fake_embedder) -> None:
    _commit(store, _items(fx, files_root)[:3], "notes")
    index = KnowledgeIndex(store, embedder=fake_embedder)
    assert index.pending_count() == 3
    result = index.index_pending(limit=10)
    assert result == {"indexed": 3, "pending": 0, "empty": 0}
    assert index.pending_count() == 0
    assert fake_embedder.calls and all(isinstance(batch, list) for batch in fake_embedder.calls)
    expected = sum(len(KnowledgeIndex.chunk_text(row["text"])) for source in ("notes", "reminders", "documents") for row in store.items_for_source(source))
    assert expected == 3 and index.vector_count() == expected, "one vector per chunk (each short fixture item is a single chunk)"
    assert index.model == fake_embedder.model
    with store._session() as conn:
        models = {row[0] for row in conn.execute("SELECT DISTINCT model FROM embeddings")}
    assert models == {fake_embedder.model}, "every stored vector records which local model produced it"
    item_id = store.items_for_source("notes")[0]["item_id"]
    assert [chunk for chunk, _vec in index.vectors(item_id)] == list(range(len(index.vectors(item_id))))
    assert [iid for iid, _c, _v in index.iter_vectors(model=fake_embedder.model)]


def test_hybrid_search_surfaces_a_vector_only_match(fx, store: IntakeStore, files_root: Path, fake_embedder) -> None:
    _commit(store, [
        make_item(source="notes", source_id="n1", title="Motor note", text="motor", ts=1_700_000_000, link="notes://note/n1"),
        make_item(source="notes", source_id="n2", title="Torque note", text="torque", ts=1_700_000_001, link="notes://note/n2"),
        make_item(source="notes", source_id="n3", title="Kitchen note", text="pasta recipe with basil", ts=1_700_000_002, link="notes://note/n3"),
    ], "notes")
    index = KnowledgeIndex(store, embedder=fake_embedder)
    index.index_pending()
    hits = index.search("motor torque")
    assert index.last_query_mode == "hybrid"
    by_source = {hit.item_id: hit for hit in hits}
    # Lexical AND needs both words; each note has one, so only the vector path can rank them.
    assert {hit.source for hit in hits} == {"notes"}
    assert all(hit.match == "vector" for hit in hits), [hit.match for hit in hits]
    assert by_source and "pasta" not in " ".join(hit.chunk for hit in hits)
    assert hits[0].rank == 1 and hits[0].score > 0


def test_model_down_leaves_items_pending_and_search_stays_lexical(fx, store: IntakeStore, files_root: Path) -> None:
    _commit(store, _items(fx, files_root)[:3], "notes")
    down = FakeEmbedder(down=True)
    index = KnowledgeIndex(store, embedder=down)
    assert index.index_pending() == {"indexed": 0, "pending": 3, "empty": 0}
    assert index.pending_count() == 3 and index.vector_count() == 0
    hits = index.search("gimbal")
    assert hits and index.last_query_mode == "lexical", "no cloud fallback, no crash: lexical answer while the model is down"


def test_index_without_embedder_only_reports_pending(fx, store: IntakeStore, files_root: Path) -> None:
    _commit(store, _items(fx, files_root)[:3], "notes")
    index = KnowledgeIndex(store)
    assert index.index_pending() == {"indexed": 0, "pending": 3, "empty": 0}
    assert index.search("gimbal")[0].match == "lexical"


def test_empty_text_items_are_never_pending(fx, store: IntakeStore) -> None:
    _commit(store, [make_item(source="desktop", source_id="a.png", title="a.png", text="", ts=1, link="file:///x")], "desktop")
    assert KnowledgeIndex(store).pending_count() == 0


class _Handler(BaseHTTPRequestHandler):
    seen: list[dict] = []

    def do_POST(self) -> None:  # noqa: N802 - http.server API
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        _Handler.seen.append({"path": self.path, "body": body, "headers": dict(self.headers)})
        vectors = [[0.1, 0.2, 0.3] for _ in body.get("input", [])]
        payload = json.dumps({"embeddings": vectors, "model": body.get("model")}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args: object) -> None:
        return


def test_ollama_embedding_client_uses_loopback_only_and_refuses_cloud() -> None:
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        client = OllamaEmbeddingClient(port=port, model="qwen3-embedding:0.6b")
        vectors = client.embed(["one", "two"])
        assert vectors == [[0.1, 0.2, 0.3], [0.1, 0.2, 0.3]]
        assert _Handler.seen[-1]["path"] == "/api/embed" and _Handler.seen[-1]["body"]["model"] == "qwen3-embedding:0.6b"
        assert not any("key" in name.lower() or "auth" in name.lower() for name in _Handler.seen[-1]["headers"]), "no credential is ever sent"
        assert client.embed([]) == []

        with pytest.raises(CloudModelRefused):
            OllamaEmbeddingClient(api_key="FAKE")
        with pytest.raises(CloudModelRefused):
            OllamaEmbeddingClient(model="qwen3-embedding:0.6b:cloud")
        with pytest.raises(CloudModelRefused):
            OllamaEmbeddingClient(host="example.com")
        server.socket.close()
        server.shutdown()
    finally:
        server.server_close()
    down = OllamaEmbeddingClient(port=1)
    with pytest.raises(ModelUnavailable):
        down.embed(["x"])


def test_wiki_pages_are_indexed_and_cited(fx, store: IntakeStore, wiki) -> None:
    wiki.write_page(section="entities", name="jonathan-fixture", content="# Jonathan Fixture\n- Ships the droid parts [notes](notes://note/note-1) (2026-12-16)\n")
    wiki.write_page(section="concepts", name="torque", content="# Torque\n- Gimbal motors need a torque check.\n")
    index = KnowledgeIndex(store, wiki=wiki)
    assert index.sync_wiki() == 2
    assert index.sync_wiki() == 0, "unchanged pages are not re-indexed"
    hits = index.search("droid parts", sources=["wiki"])
    assert [hit.source for hit in hits] == ["wiki"]
    assert hits[0].link == "wiki://entities/jonathan-fixture.md" and resolve_link(hits[0].link)["path"] == "entities/jonathan-fixture.md"
    wiki.write_page(section="concepts", name="torque", content="# Torque\n- Gimbal motors need a torque check and a re-torque.\n")
    assert index.sync_wiki() == 1
    assert index.search("re-torque", sources="wiki")[0].wiki_path == "concepts/torque.md"


def test_citations_render_numbered_links_back_to_the_source() -> None:
    hits = [
        SearchHit(item_id="a", source="notes", title="Droid parts", link="notes://note/note-1", date="2026-12-16"),
        SearchHit(item_id="b", source="documents", title="brief.md", link="file:///tmp/brief.md", date="2026-12-17"),
    ]
    lines = format_citations(hits)
    assert lines == ["1. [Droid parts](notes://note/note-1) — notes, 2026-12-16", "2. [brief.md](file:///tmp/brief.md) — documents, 2026-12-17"]
    rendered = format_cited_answer("The parts ship Monday [1].", hits)
    assert rendered.startswith("The parts ship Monday [1].\nSources:\n1. [Droid parts]")
    assert format_cited_answer("No sources.", []) == "No sources."
    payload = answer_payload("Answer [1].", hits)
    assert payload["citations"][0] == {"n": 1, "item_id": "a", "source": "notes", "title": "Droid parts", "date": "2026-12-16", "link": "notes://note/note-1"}
    assert payload["formatted"].count("\n") == 3


def test_chunking_is_deterministic_and_bounded() -> None:
    text = ("word " * 500).strip()
    chunks = KnowledgeIndex.chunk_text(text, chunk_chars=100, overlap=20)
    assert chunks and all(len(chunk) <= 100 for chunk in chunks)
    assert chunks == KnowledgeIndex.chunk_text(text, chunk_chars=100, overlap=20)
    assert KnowledgeIndex.chunk_text("", chunk_chars=100) == []
    joined = " ".join(chunks)
    assert joined.startswith("word word")
    assert len(text) <= len(chunks) * 100, "the chunks cover the whole text"
    assert len(joined) <= len(text) + len(chunks) * (20 + 1), "overhead is bounded by overlap + separator per chunk"


def test_vector_interface_replaces_chunks_per_item(fx, store: IntakeStore) -> None:
    index = KnowledgeIndex(store)
    index.put_vectors("item-a", [[1.0, 0.0], [0.0, 1.0]], model="fixture-model")
    assert [v for _c, v in index.vectors("item-a")] == [[1.0, 0.0], [0.0, 1.0]]
    index.put_vectors("item-a", [[0.5, 0.5]], model="fixture-model")
    assert [chunk for chunk, _vec in index.vectors("item-a")] == [0]
    assert index.vector_count() == 1 and list(index.iter_vectors(model="fixture-model"))[0][0] == "item-a"
    assert list(index.iter_vectors(model="other")) == []
