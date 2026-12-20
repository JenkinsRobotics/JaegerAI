"""Unit tests for jaeger_memory.transparency.MemoryTransparencyService."""

from __future__ import annotations

from pathlib import Path

import pytest

from jaeger_memory.learning import PersistentLearningStore
from jaeger_memory.store import SqliteStateMemory
from jaeger_memory.transparency import (
    MemoryTransparencyService,
    TransparencyError,
    make_fact_record_id,
    make_learning_record_id,
    make_wiki_record_id,
)
from jaeger_memory.wiki import LocalWikiStore


def _build_stores(tmp_path: Path):
    memory_store = SqliteStateMemory(tmp_path / "state.db")
    learning_store = PersistentLearningStore(tmp_path / "learning")
    wiki_store = LocalWikiStore(tmp_path / "wiki")
    return memory_store, learning_store, wiki_store


def test_unified_list_filter_update_forget_and_explain(tmp_path: Path) -> None:
    memory_store, learning_store, wiki_store = _build_stores(tmp_path)

    memory_store.remember("editor", "VS Code", subject="user", category="user_profile")
    memory_store.remember("deploy_host", "127.0.0.1:33418", subject="jaeger", category="infra")
    entry = learning_store.add(
        scope="learned_knowledge",
        subject="gateway",
        content="Use owner_local_only for sensitive routes",
        importance=0.8,
        tags=["security", "gateway"],
    )
    wiki_page = wiki_store.write_page(section="notes", name="architecture", content="# Gateway Notes\nLoopback only.")

    def _resolve_excerpt(session_id: str, turn_id: str | None) -> str | None:
        if session_id == "sess_1" and turn_id == "turn_7":
            return "Please remember I prefer VS Code over Cursor for the code CLI."
        return None

    svc = MemoryTransparencyService(
        memory_store=memory_store,
        learning_store=learning_store,
        wiki_store=wiki_store,
        turn_excerpt_resolver=_resolve_excerpt,
    )

    fact_user_id = make_fact_record_id("user", "editor")
    fact_infra_id = make_fact_record_id("jaeger", "deploy_host")
    learning_id = make_learning_record_id(entry.entry_id)
    wiki_id = make_wiki_record_id(wiki_page["path"])

    svc.record_provenance(
        fact_user_id,
        scope="global",
        source_session_id="sess_1",
        source_turn_id="turn_7",
        reason="Explicit user preference stated in chat.",
    )
    svc.record_provenance(
        fact_infra_id,
        scope="project",
        project_id="proj_alpha",
        reason="Project deployment configuration.",
    )

    all_records = svc.list_records()
    ids = {r.id for r in all_records}
    assert {fact_user_id, fact_infra_id, learning_id, wiki_id} == ids

    user_records = svc.list_records(kind="user")
    assert [r.id for r in user_records] == [fact_user_id]
    assert user_records[0].kind == "user"

    search_hits = svc.list_records(query="owner_local_only")
    assert [r.id for r in search_hits] == [learning_id]

    proj_only = svc.list_records(scope="project", project_id="proj_alpha")
    assert [r.id for r in proj_only] == [fact_infra_id]

    # Explain with explicit reason + source excerpt
    explanation = svc.explain_record(fact_user_id)
    assert explanation.reason == "Explicit user preference stated in chat."
    assert explanation.source_session_id == "sess_1"
    assert explanation.source_turn_id == "turn_7"
    assert "VS Code" in (explanation.source_excerpt or "")
    assert explanation.origin_store == "facts"

    # Explain learning without explicit reason synthesizes one
    learn_exp = svc.explain_record(learning_id)
    assert learn_exp.origin_store == "learning"
    assert "Learned entry" in learn_exp.reason

    # Update text and scope
    updated = svc.update_record(fact_user_id, text="VS Code Insiders", reason="Updated by user")
    assert updated.text == "VS Code Insiders"
    assert updated.reason == "Updated by user"
    assert memory_store.recall("editor", subject="user") == "VS Code Insiders"

    updated_learning = svc.update_record(learning_id, text="Always enforce owner_local_only on sensitive routes")
    assert "Always enforce" in updated_learning.text

    updated_wiki = svc.update_record(wiki_id, text="# Gateway Notes\nUpdated loopback doc.")
    assert "Updated loopback doc." in updated_wiki.text

    # Forget all three kinds
    res_fact = svc.forget_record(fact_user_id)
    assert res_fact["deleted"] == fact_user_id
    assert svc.get_record(fact_user_id) is None

    res_learn = svc.forget_record(learning_id)
    assert learning_id in res_learn["removed"]
    assert svc.get_record(learning_id) is None

    res_wiki = svc.forget_record(wiki_id)
    assert res_wiki["deleted"] == wiki_id
    assert svc.get_record(wiki_id) is None


def test_project_memory_scope_modes(tmp_path: Path) -> None:
    memory_store, learning_store, wiki_store = _build_stores(tmp_path)
    memory_store.remember("tz", "America/Los_Angeles", subject="user")
    memory_store.remember("branch", "0.0.9-dev", subject="repo")

    svc = MemoryTransparencyService(memory_store=memory_store, learning_store=learning_store, wiki_store=wiki_store)
    proj_rec = make_fact_record_id("repo", "branch")
    svc.record_provenance(proj_rec, scope="project", project_id="proj_1")

    assert svc.get_project_memory_scope("proj_1")["mode"] == "default"
    assert len(svc.list_records(project_id="proj_1", respect_project_mode=True)) == 2

    svc.set_project_memory_scope("proj_1", "project_only")
    assert svc.get_project_memory_scope("proj_1")["mode"] == "project_only"
    only_proj = svc.list_records(project_id="proj_1", respect_project_mode=True)
    assert [r.id for r in only_proj] == [proj_rec]

    svc.set_project_memory_scope("proj_1", "off")
    assert svc.list_records(project_id="proj_1", respect_project_mode=True) == []

    with pytest.raises(TransparencyError) as exc_info:
        svc.set_project_memory_scope("proj_1", "bogus")
    assert exc_info.value.code == "invalid_argument"


def test_invalid_ids_and_missing_records(tmp_path: Path) -> None:
    memory_store, _, _ = _build_stores(tmp_path)
    svc = MemoryTransparencyService(memory_store=memory_store)

    with pytest.raises(TransparencyError) as exc:
        svc.get_record("unknown:abc")
    assert exc.value.code == "invalid_id"

    with pytest.raises(TransparencyError) as exc2:
        svc.explain_record("fact:user:missing")
    assert exc2.value.code == "not_found"

    with pytest.raises(TransparencyError) as exc3:
        svc.forget_record("fact:user:missing")
    assert exc3.value.code == "not_found"
