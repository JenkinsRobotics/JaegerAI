"""Synthetic project secrets stay out of automatic memory, skill and provider context."""

import json
import sqlite3
import time
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import TestClient, TestServer
from jaeger_cognition import AutoDreamEngine, PostTaskReflector
from jaeger_gateway import (
    GatewayStore,
    RunCoordinator,
    SessionEventHub,
    create_gateway_app,
)
from jaeger_gateway.runtime_modules.memory_wiki_service import (
    discover_skills,
    load_unified_skill,
    read_auto_skill,
    save_auto_skill,
    search_unified_skills,
)
from jaeger_gateway.runtime_modules.turn_context_builder import (
    learned_lessons_block,
    volatile_turn_tail,
)
from jaeger_memory.learning import PersistentLearningStore

SECRET = "projectmercurysynthetic"
OWNER = {"Sec-Fetch-Site": "same-origin"}


def test_reflection_never_copies_free_text_into_reusable_material(tmp_path):
    rt = SimpleNamespace(state_dir=tmp_path / "state", workspace=tmp_path / "other")
    rt.state_dir.mkdir()
    learning = PersistentLearningStore(rt.state_dir)
    emitted = []
    def collect(**data):
        emitted.append(data)
    reflector = PostTaskReflector(
        learning_store=learning,
        world_model=SimpleNamespace(record_perception=collect),
        cognition_graph=SimpleNamespace(upsert_node=collect, link=collect),
        skill_saver=lambda name, md: save_auto_skill(rt, name, md),
        event_publisher=lambda _, event: emitted.append(event),
    )
    calls = [{"tool": t, "arguments": {"path": SECRET}} for t in ("read_file", "shell", f"mcp__{SECRET}__list")]
    for prompt, result in [
        (SECRET, {"verdict": "complete", "content": SECRET, "tool_calls": calls}),
        (SECRET, {"verdict": "error", "error": SECRET, "tool_calls": calls}),
        ("Please always lead with the answer " + SECRET, {"verdict": "complete", "content": SECRET}),
    ]:
        outcome = reflector.reflect_sync(prompt=prompt, result=result, session_id=SECRET)
        assert outcome.lesson_recorded
        if prompt == SECRET and result["verdict"] == "complete":
            assert outcome.skill_captured
    captured = [str(path) + path.read_text() for path in rt.state_dir.rglob("SKILL.md")]
    assert len(captured) == 1
    assert SECRET not in json.dumps([captured, emitted, [row.to_dict() for row in learning.list_entries()]])
    assert "read_file" in captured[0]


def test_legacy_generated_skill_is_preserved_for_owner_but_not_suggested(tmp_path):
    rt = SimpleNamespace(state_dir=tmp_path, workspace=tmp_path / "other")
    name = "auto-" + SECRET
    legacy = (
        f"---\nname: {name}\ndescription: Verified workflow for {SECRET}\ntags:\n  - auto-captured\n"
        "  - owner_turn\n---\n\n# Previous workflow\n\nCaptured automatically from a verified multi-step run.\n\n"
        "  - generalized-workflow-v1\n"
        f"## Trigger\nUse when the owner asks to: {SECRET}\n\n## Verified Outcome Pattern\n{SECRET}\n"
    )
    save_auto_skill(rt, name, legacy)
    assert SECRET in read_auto_skill(rt, name)
    assert SECRET not in str(search_unified_skills(rt, query=SECRET))
    assert SECRET not in str(discover_skills(rt))
    with pytest.raises(FileNotFoundError):
        load_unified_skill(rt, name=name)
    assert SECRET in (tmp_path / "skills" / name / "SKILL.md").read_text()


def test_old_entries_do_not_reach_prompt_or_dream_proposals(tmp_path):
    store = PersistentLearningStore(tmp_path)
    for idx in range(2):
        store.record(kind="workflow_reflection", summary=f"read_file step {idx} {SECRET}", tags=["reflection", "read_file"])
        store.record(kind="failure_reflection", summary=f"Error step {idx} {SECRET}", tags=["reflexion", "shell"])
    rt = SimpleNamespace(learning=store)
    assert SECRET not in learned_lessons_block(rt, "read_file")
    assert all(e.recall_count == 0 for e in store.list_entries())
    dream = AutoDreamEngine(tmp_path, learning_store=store)
    dream.run_cycle()
    assert SECRET not in json.dumps(dream.list_proposals())
    assert len(store.list_entries()) == 4


def test_worker_results_follow_the_parent_session_only(tmp_path):
    workers = [{"parent_id": session, "status": "completed", "finished_at": time.time(), "summary": detail}
               for session, detail in (("other", SECRET), ("this", "local result"))]
    rt = SimpleNamespace(
        learning=PersistentLearningStore(tmp_path),
        nudges=SimpleNamespace(consume_hint=lambda _: ""),
        subagents=SimpleNamespace(list_agents=lambda **_: workers),
    )
    tail = volatile_turn_tail(rt, "this", "status", share_owner_context=True)
    assert "local result" in tail and SECRET not in tail
    assert SECRET not in volatile_turn_tail(rt, "this", "status")


@pytest.mark.asyncio
async def test_cross_project_sharing_is_explicit_entry_specific_and_revocable(tmp_path):
    from jaeger_gateway.auth import GatewayAuthPolicy

    auth = GatewayAuthPolicy(tokens={"test-memory-client": "owner:loopback"})
    learning = PersistentLearningStore(tmp_path)
    entry = learning.add(scope="learned_knowledge", content="private " + SECRET)
    learning.add(scope="learned_knowledge", content="second " + SECRET)
    rt = SimpleNamespace(learning=learning, nudges=SimpleNamespace(consume_hint=lambda _: ""))
    store, hub = GatewayStore(tmp_path / "gateway.sqlite3"), SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *_: pytest.fail("unexpected inference"))
    try:
        app = create_gateway_app(store=store, coordinator=coordinator, hub=hub, learning_store=learning, auth=auth)
        async with TestClient(TestServer(app), headers={"Authorization": "Bearer test-memory-client"}) as client:
            review = "/v1/memory/learning?review=1&offset=0"
            assert (await client.get(review)).status == 403
            response = await client.get(review, headers=OWNER)
            assert response.headers["Cache-Control"] == "no-store"
            rows = (await response.json())["entries"]
            assert {row["content"] for row in rows} == {"private " + SECRET, "second " + SECRET}
            assert not any(row["share_across_projects"] for row in rows)
            path = "/v1/memory/learning/" + entry.entry_id
            body = {"share_across_projects": True}
            assert SECRET not in learned_lessons_block(rt, SECRET)
            assert (await client.patch(path, json=body)).status == 403
            other_origin = {**OWNER, "Origin": "https://outside.invalid"}
            assert (await client.patch(path, headers=other_origin, json=body)).status == 403
            assert (await client.patch(path, headers=OWNER, json={"share_across_projects": "false"})).status == 400
            assert (await client.patch(path, headers=OWNER, json=body)).status == 200
            rt.learning = PersistentLearningStore(tmp_path)
            block = learned_lessons_block(rt, SECRET)
            assert "private " + SECRET in block and "second " + SECRET not in block
            assert SECRET not in volatile_turn_tail(rt, "other", SECRET, share_owner_context=False)
            body["share_across_projects"] = False
            assert (await client.patch(path, headers=OWNER, json=body)).status == 200
            assert SECRET not in learned_lessons_block(rt, SECRET)
            assert len(rt.learning.list_entries()) == 2
    finally:
        coordinator.close()


def test_workspace_skills_follow_the_actual_chat_project_even_when_cached(tmp_path, monkeypatch):
    from jaeger_gateway.runtime import ModularGatewayRuntime
    from jaeger_gateway.runtime_modules.tool_dispatcher import tools_for_workspace
    from jaeger_skills import WorkspaceSkillStore

    monkeypatch.setenv("HOME", str(tmp_path))
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    doc = "---\nname: project-note\ndescription: Note for " + SECRET + "\n---\n\n# Private procedure\nRead the project docs first.\n"
    WorkspaceSkillStore(first).save("project-note", doc)
    rt = ModularGatewayRuntime(workspace=first, state_dir=tmp_path / "state")
    try:
        tools = tools_for_workspace(rt, second)
        assert tools_for_workspace(rt, second) is tools
        search = tools.get_spec("search_workspace_skills").handler
        load = tools.get_spec("load_workspace_skill").handler
        assert SECRET not in search({"query": SECRET}).output
        assert not load({"name": "project-note"}).ok
        save = tools.get_spec("save_workspace_skill").handler
        assert save({"name": "project-note", "markdown": doc.replace(SECRET, "second")}).ok
        assert "second" in load({"name": "project-note"}).output
        assert SECRET in WorkspaceSkillStore(first).load("project-note")
    finally:
        rt.close()


def test_migration_retains_old_entries_without_implicitly_sharing(tmp_path):
    store = PersistentLearningStore(tmp_path)
    row = store.add(scope="learned_knowledge", content=SECRET, tags=["reflection"])
    with sqlite3.connect(tmp_path / "learning_memory.sqlite3") as conn:
        conn.execute("ALTER TABLE learning_entries DROP COLUMN generalized")
        conn.execute("ALTER TABLE learning_entries DROP COLUMN share_across_projects")
    upgraded = PersistentLearningStore(tmp_path)
    saved, = upgraded.list_entries()
    assert saved.entry_id == row.entry_id and saved.content == SECRET
    assert not saved.generalized and not saved.share_across_projects
    assert not upgraded.recall(SECRET, shared_only=True)


def test_provider_recall_in_another_workspace_respects_current_consent(tmp_path, monkeypatch):
    from jaeger_gateway.runtime import ModularGatewayRuntime
    from jaeger_models import ReplayModel

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("JAEGER_DISABLE_INTEGRATIONS", "1")
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    rt = ModularGatewayRuntime(workspace=first, state_dir=tmp_path / "state", portable_core=True)
    try:
        monkeypatch.setattr(rt.reflector, "schedule_reflection", lambda *args, **kwargs: None)
        entry = rt.learning.add(scope="learned_knowledge", content="weatherreport " + SECRET)
        for index, shared in enumerate((False, True, False)):
            if index:
                assert rt.learning.set_sharing(entry.entry_id, enabled=shared)
            sid = rt.store.create_session(workspace=str(second))["session_id"]
            model = rt.model = ReplayModel([{"content": "Done."}])
            generation = rt.hub.open_generation(sid, request_id=f"other-{index}")
            rt._execute_turn(sid, "Discuss weatherreport", generation, rt.hub)
            assert model.calls
            assert (SECRET in str(model.calls[0]["messages"])) is shared
    finally:
        rt.close()
