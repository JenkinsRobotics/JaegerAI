"""Knowledge: sourced wiki facts, dedupe by fact hash, page cap, people identity across sources."""

from __future__ import annotations

import time

from jaeger_memory.intake.knowledge import KnowledgeWriter, fact_hash


class RegistryStub:
    """Read-only stand-in for jaeger_droid.people.PeopleRegistry (list_people only)."""

    def __init__(self, people=None) -> None:
        self._people = list(people or [])

    def list_people(self):
        return self._people


def _item(store, *, source="mail", source_id="m1", link="message://<1@example.test>", people=None, ts=None, text="body"):
    store.commit_items(
        cursor={"after": source_id},
        items=[{
            "source": source, "source_id": source_id, "text": text, "title": "subject",
            "ts": ts if ts is not None else time.time(), "link": link,
            "people": people if people is not None else [{"role": "from", "handle": "ada@example.test", "display": "Ada Fixture"}],
        }],
    )
    return store.item_by_source_id(source, source_id)


def test_fact_is_written_with_source_link_and_date(store, wiki) -> None:
    writer = KnowledgeWriter(store, wiki)
    item = _item(store, ts=1_700_000_000)
    result = writer.apply(item, {"knowledge": [{"subject": "Ada Fixture", "section": "entities", "fact": "Confirmed the droid parts order"}]})
    assert len(result.writes) == 1 and result.writes[0].skipped is False
    page = wiki.read_page("entities/ada-fixture.md")["content"]
    assert "- Confirmed the droid parts order" in page
    assert "[mail](message://<1@example.test>)" in page
    assert "(2023-11-14)" in page  # 1_700_000_000 epoch date
    assert wiki.browse(section="entities")


def test_same_fact_is_written_once_across_items(store, wiki) -> None:
    writer = KnowledgeWriter(store, wiki)
    first = _item(store, source_id="a", ts=1_700_000_000)
    second = _item(store, source_id="b", ts=1_700_000_100)
    fact = {"subject": "Ada Fixture", "section": "entities", "fact": "Same fact twice"}
    w1 = writer.apply(first, {"knowledge": [fact]})
    w2 = writer.apply(second, {"knowledge": [fact]})
    assert [w.skipped for w in w1.writes] == [False]
    assert [w.skipped for w in w2.writes] == [True], "duplicate fact must not be appended again"
    page = wiki.read_page("entities/ada-fixture.md")["content"]
    assert page.count("Same fact twice") == 1
    assert fact_hash("Same  fact") == fact_hash("Same fact")


def test_page_cap_splits_into_part_pages(store, wiki, tmp_path) -> None:
    writer = KnowledgeWriter(store, wiki, max_page_bytes=900)
    item = _item(store, ts=1_700_000_000)
    writes = writer.apply(item, {"knowledge": [
        {"subject": "Ada Fixture", "section": "entities", "fact": f"fact number {n} " + "y" * 200}
        for n in range(1, 5)
    ]})
    paths = {w.wiki_path for w in writes.writes}
    assert any(p.endswith("-2.md") for p in paths), "overflow must move to a part page, never drop the fact"
    for path in paths:
        assert len(wiki.read_page(path)["content"].encode()) <= 900


def test_invalid_section_falls_back_to_notes(store, wiki) -> None:
    writer = KnowledgeWriter(store, wiki)
    item = _item(store, ts=1_700_000_000)
    result = writer.apply(item, {"knowledge": [{"subject": "Loose thought", "section": "bogus", "fact": "A loose fact"}]})
    assert result.writes[0].wiki_path.startswith("notes/")


def test_people_identity_is_shared_across_sources(store, wiki) -> None:
    writer = KnowledgeWriter(store, wiki)
    _item(store, source="mail", source_id="m1", people=[{"role": "from", "handle": "ada@example.test", "display": "Ada Fixture"}])
    _item(store, source="messages", source_id="rowid:1", link="chatdb://message/1",
          people=[{"role": "from", "handle": "+15550000001", "display": "Ada Fixture"}])
    calendar_item = _item(store, source="calendar", source_id="ev-1", link="calendar://event/ev-1",
                          people=[{"role": "attendee", "handle": "ada@example.test", "display": "Ada Fixture"}])
    # The scheduler records identities for every item it processes, whatever its lane or label.
    for item in store.pending_items():
        writer.record_identities(item)
    people = {p["person_key"]: p for p in store.people()}
    ada = people["ada fixture"]
    kinds = {(h["kind"], h["handle"]) for h in ada["handles"]}
    assert ("email", "ada@example.test") in kinds
    assert ("phone", "+15550000001") in kinds
    assert store.link_registry_person("ada fixture", "person-1") >= 0
    assert any(i["registry_person_id"] == "person-1" for i in store.identities())


def test_registry_name_match_links_the_registry_id(store, wiki) -> None:
    registry = RegistryStub([{"person_id": "person-42", "name": "Ada Fixture"}])
    writer = KnowledgeWriter(store, wiki, registry=registry)
    item = _item(store, people=[{"role": "from", "handle": "ada@example.test", "display": "Ada Fixture"}])
    writer.record_identities(item)
    assert any(i["registry_person_id"] == "person-42" for i in store.identities())


def test_owner_handle_is_not_tracked_as_a_person(store, wiki) -> None:
    writer = KnowledgeWriter(store, wiki)
    item = _item(store, people=[{"role": "to", "handle": "owner@example.test", "display": "owner"}])
    writer.record_identities(item)
    assert store.identities() == []


def test_wiki_write_keeps_store_guards(store, wiki, tmp_path) -> None:
    writer = KnowledgeWriter(store, wiki)
    item = _item(store, ts=1_700_000_000)
    # A subject cannot escape the wiki root: LocalWikiStore's own guard rejects it.
    writer.apply(item, {"knowledge": [{"subject": "../../escape", "section": "entities", "fact": "x"}]})
    assert [p["path"] for p in wiki.browse()] == ["entities/escape.md"]
