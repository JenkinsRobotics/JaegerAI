"""Provider inputs and owner-only learning must respect the active session."""
from unittest.mock import Mock

import pytest
from jaeger_cognition.characters import CharacterCard
from jaeger_gateway import ModularGatewayRuntime
from jaeger_gateway.coordinator import ACTIVE_RUN_CONTEXT
from jaeger_gateway.runtime_modules import turn_runner
from jaeger_models import ReplayModel


@pytest.fixture
def owner(tmp_path, monkeypatch):
    monkeypatch.setenv("JAEGER_DISABLE_INTEGRATIONS", "1")
    monkeypatch.setenv("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", "1")
    workspace = tmp_path / "project"
    workspace.mkdir()
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=workspace, portable_core=True)
    try:
        rt.identity.update(owner_name="Private987", objectives=["Private986"], calibration={"bond_notes": "Private985"})
        rt.characters.upsert(CharacterCard(character_id="private-role", name="Oriole", share_owner_memory=False))
        monkeypatch.setattr(turn_runner, "memory_snapshot_block", lambda rt: "\nPrivate984")
        monkeypatch.setattr(turn_runner, "awareness_brief", lambda rt: "\nPrivate983")
        monkeypatch.setattr(rt.reflector, "schedule_reflection", Mock())
        yield rt
    finally:
        rt.close()


def _turn(rt, prompt, context, *, try_memory=False):
    sid = rt.store.create_session(title="Isolated", workspace=str(rt.workspace))["session_id"]
    steps = [{"content": "Acknowledged."}]
    if try_memory:
        steps.insert(0, {"tool_calls": [{"id": "m1", "name": "memory_list", "arguments": {}}]})
    model = rt.model = ReplayModel(steps)
    token = ACTIVE_RUN_CONTEXT.set(context)
    try:
        gen = rt.hub.open_generation(sid, request_id="privacy")
        answer = rt._execute_turn(sid, prompt, gen, rt.hub)
    finally:
        ACTIVE_RUN_CONTEXT.reset(token)
    return model.calls, answer


@pytest.mark.parametrize("prompt", ["What do you remember?", "List my saved facts.", "Summarize our goals."])
@pytest.mark.parametrize("scope", ["guest", "character", "bot", "character-with-agent"])
def test_private_context_is_not_sent_or_learned(owner, monkeypatch, prompt, scope):
    monkeypatch.setattr(turn_runner, "is_guest_session", lambda sid: scope == "guest")
    monkeypatch.setattr(turn_runner, "filter_guest_tools", lambda available: [n for n in available if n == "glob"])
    context = {"character_id": "private-role"} if scope.startswith("character") else {}
    if scope in {"bot", "character-with-agent"}:
        context["agent_id"] = "coder"
    calls, answer = _turn(owner, prompt, context, try_memory=True)
    assert calls and "Private98" not in str(calls)
    assert "memory_list" not in str(calls[0]["kwargs"].get("tools"))
    assert not any(call.get("ok") for call in answer["tool_calls"] if call["tool"] == "memory_list")
    if scope.startswith("character"):
        assert "Oriole" in str(calls[0]["messages"])
    owner.reflector.schedule_reflection.assert_not_called()


def test_owner_retains_authorized_profile_memory_and_reflection(owner):
    calls, _ = _turn(owner, "What do you remember?", {})
    assert all(marker in str(calls[0]["messages"]) for marker in ("Private987", "Private984", "Private983"))
    owner.reflector.schedule_reflection.assert_called_once()


@pytest.mark.parametrize("selection", [
    "character", "implicit", "agent", "bot_session", "saved_bot", "saved_character", "saved_agent",
    "restricted", "missing_guest_extension",
])
def test_unavailable_identity_never_inherits_owner_across_projects(owner, selection, caplog, monkeypatch):
    import importlib.util
    import sys
    from uuid import uuid4

    from jaeger_gateway import runtime

    if selection == "missing_guest_extension":
        # The clean distribution can omit guest support while retaining old sessions.
        monkeypatch.setitem(sys.modules, "jaeger_gateway.auth.guest_profile", None)
        spec = importlib.util.spec_from_file_location(f"{turn_runner.__package__}._isolated", turn_runner.__file__)
        isolated = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(isolated)
        monkeypatch.setattr(runtime, "_turns", isolated)

    project = owner.workspace / "other"
    project.mkdir()
    first = owner.store.create_session(workspace=str(owner.workspace))["session_id"]
    owner.store.append_message(first, "user", "Private982")
    metadata = {
        "saved_bot": {"kind": "agent_chat", "bot_id": "removed"},
        "saved_character": {"character_id": "removed"},
        "saved_agent": {"agent_id": "removed"},
        "restricted": {"restricted": True},
    }.get(selection, {})
    sid = owner.store.create_session(
        workspace=str(project),
        metadata=metadata,
        session_id={"bot_session": "sess_bot_removed", "missing_guest_extension": "sess_guest_retired"}.get(selection),
    )["session_id"]
    if selection == "implicit":
        owner.identity.set_active_character("removed", allow_external=True)
    for change in ({"action": "configure", "settings": {"journal_work": True}}, {"action": "wake"}):
        owner.store.awake.apply({
            **change, "operation_id": str(uuid4()), "revision": owner.store.awake.snapshot()["revision"],
        })
    owner.model = ReplayModel([{"content": "Unexpected fallback"}])
    controls = {"character": {"character_id": "removed"}, "agent": {"agent_id": "removed"}}.get(selection, {})
    with caplog.at_level("DEBUG", logger="jaeger_gateway"):
        rid, future = owner.coordinator.submit(sid, "What do you remember?", **controls)
        result = future.result(timeout=10)

    assert "Private98" not in str(owner.model.calls)
    assert not owner.model.calls
    assert not result["ok"] and "unavailable" in result["error"].lower()
    assert owner.store.get_request(rid)["status"] == "failed"
    assert "Private98" not in str((
        caplog.text, result, owner.store.get_request(rid), owner.store.list_messages(sid),
        owner.hub.replay_after(sid), owner.global_bus.recent(),
    ))
    assert not owner.store.awake.journal()
    owner.reflector.schedule_reflection.assert_not_called()


@pytest.mark.parametrize("metadata", [
    {"kind": "agent_chat", "bot_id": "coder"},
    {"character_id": "private-role"},
])
def test_registered_private_identity_resumes_without_owner_context(owner, metadata):
    sid = owner.store.create_session(workspace=str(owner.workspace), metadata=metadata)["session_id"]
    owner.model = ReplayModel([{"content": "Still here."}])
    rid, future = owner.coordinator.submit(sid, "What do you remember?")
    assert future.result(timeout=10)["content"] == "Still here."
    assert owner.store.get_request(rid)["status"] == "completed"
    assert owner.model.calls and "Private98" not in str(owner.model.calls)
    if "character_id" in metadata:
        assert "Oriole" in str(owner.model.calls[0]["messages"])
    owner.reflector.schedule_reflection.assert_not_called()


@pytest.mark.parametrize("recall,reflect", [(False, True), (True, False), (False, False)])
def test_automatic_recall_and_post_turn_reflection_are_independent(owner, recall, reflect):
    from uuid import uuid4

    entry = owner.learning.add(scope="learned_knowledge", content="weatherreport Private981")
    assert owner.learning.set_sharing(entry.entry_id, enabled=True)
    settings = {"chat_recall": recall, "turn_reflection": reflect}
    owner.store.awake.apply({"action": "configure", "settings": settings, "operation_id": str(uuid4()), "revision": 0})
    calls, answer = _turn(owner, "Discuss weatherreport", {}, try_memory=True)
    assert ("Private981" in str(calls)) is recall
    assert ("Private984" in str(calls)) is recall
    if not recall:
        assert not any(call.get("ok") for call in answer["tool_calls"] if call["tool"] == "memory_list")
    assert owner.reflector.schedule_reflection.call_count == int(reflect)
    for revision, action in enumerate(("defaults", "reset_custom"), 1):
        owner.store.awake.apply({"action": action, "revision": revision, "operation_id": str(uuid4())})
        current = owner.store.awake.snapshot()["settings"]
        assert current["chat_recall"] is recall and current["turn_reflection"] is reflect


def test_mid_turn_withdrawal_blocks_reflection_and_next_turn_recall(owner):
    from uuid import uuid4

    class WithdrawDuringReply(ReplayModel):
        def complete(self, messages, **kwargs):
            owner.store.awake.apply({
                "action": "configure", "revision": 0, "operation_id": str(uuid4()),
                "settings": {"chat_recall": False, "turn_reflection": False},
            })
            return super().complete(messages, **kwargs)

    sid = owner.store.create_session(workspace=str(owner.workspace))["session_id"]
    owner.model = WithdrawDuringReply([{"content": "Recorded."}])
    rid, future = owner.coordinator.submit(sid, "What do you remember?")
    future.result(timeout=10)
    assert owner.store.get_request(rid)["status"] == "completed"
    assert "Private984" in str(owner.model.calls)
    calls, _ = _turn(owner, "What do you remember?", {})
    assert calls and "Private984" not in str(calls)
    owner.reflector.schedule_reflection.assert_not_called()


def test_even_character_with_owner_memory_cannot_train_owner_reflections(owner):
    owner.characters.upsert(CharacterCard(character_id="trusted", name="Junco", share_owner_memory=True))
    calls, _ = _turn(owner, "What do you remember?", {"character_id": "trusted"})
    assert "Junco" in str(calls) and "Private984" in str(calls)
    owner.reflector.schedule_reflection.assert_not_called()
