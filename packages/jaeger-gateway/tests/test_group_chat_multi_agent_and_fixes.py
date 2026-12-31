"""Regression tests for multi-agent group chat, specialist identity, compaction, slash parser, and vision fallback."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.error import URLError

import pytest

from jaeger_cognition import BUILTIN_SPECIALIST_AGENTS, IdentityProfile, compile_layered_system_prompt
from jaeger_gateway.core_groups_store import CoreGroupStore
from jaeger_gateway.runtime_modules.group_turn_runner import (
    GroupMemberProfile,
    execute_group_turn,
    select_group_responders,
)
from jaeger_gateway.runtime_modules.session_lifecycle import session_compress
from jaeger_gateway.runtime_modules.slash_catalog import (
    expand_workflow_slash_command,
    extract_inline_slash_commands,
)
from jaeger_gateway.runtime_modules.vision_inference_service import (
    call_ollama_vision,
    vision_model_candidates,
)
from jaeger_gateway.store import GatewayStore
from jaeger_gateway.stream import SessionEventHub


class _FakeModel:
    model_id = "codex:fake-group-model"
    name = "codex:fake-group-model"

    def __init__(self) -> None:
        self.calls: list[list[dict[str, Any]]] = []

    def complete(self, messages: list[dict[str, Any]], **_kw: Any) -> dict[str, Any]:
        self.calls.append(messages)
        sys_msg = str(messages[0].get("content") or "") if messages else ""
        speaker = "Agent"
        for line in sys_msg.splitlines():
            if line.startswith("- You are speaking as **"):
                speaker = line.split("**", 2)[1]
                break
        return {
            "content": f"Hello from {speaker}!",
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        }


class _FakeGovernor:
    def __init__(self, *, estop: bool = False) -> None:
        self.estop_active = estop
        self.owner_work_calls: list[str] = []

    def begin_owner_work(self, reason: str = "") -> None:
        self.owner_work_calls.append(f"begin:{reason}")

    def end_owner_work(self, reason: str = "") -> None:
        self.owner_work_calls.append(f"end:{reason}")

    def snapshot(self) -> dict[str, Any]:
        return {"estop_active": self.estop_active}

    def acquire_heavy_model(self, *_a: Any, **_kw: Any) -> tuple[bool, str]:
        return True, ""

    def release_heavy_model(self, *_a: Any, **_kw: Any) -> None:
        return None


@dataclass
class _FakeBot:
    bot_id: str
    name: str
    specialty: str
    instructions: str
    model_override: str = ""
    enabled: bool = True
    aliases: tuple[str, ...] = ()


class _FakeRoster:
    def __init__(self, bots: list[_FakeBot]) -> None:
        self._by_id = {b.bot_id: b for b in bots}

    def get(self, bot_id: str) -> _FakeBot | None:
        return self._by_id.get(bot_id)


def _make_group_runtime(tmp_path: Path, *, estop: bool = False) -> tuple[Any, GatewayStore, CoreGroupStore, _FakeModel]:
    store = GatewayStore(tmp_path / "gw.sqlite3")
    core_groups = CoreGroupStore(store)
    model = _FakeModel()
    ident_profile = IdentityProfile(ai_name="Ares", owner_name="Alex")
    roster = _FakeRoster([
        _FakeBot("systems_principal", "Rivet", "Systems Principal", "You are Rivet.", aliases=("rivet",)),
        _FakeBot("reliability_auditor", "Vale", "Reliability Auditor", "You are Vale.", aliases=("vale",)),
        _FakeBot("research_strategist", "Folio", "Research Strategist", "You are Folio.", aliases=("folio",)),
    ])
    rt = SimpleNamespace(
        store=store,
        state_dir=tmp_path,
        workspace=tmp_path,
        governor=_FakeGovernor(estop=estop),
        identity=SimpleNamespace(get=lambda: ident_profile),
        bot_roster=roster,
        characters=SimpleNamespace(get=lambda _cid: None),
        model=model,
        global_bus=SimpleNamespace(publish=lambda *_a, **_kw: None),
        routing=SimpleNamespace(load=lambda: SimpleNamespace(primary="cloud:fake-group-model", vision="cloud:fake-group-model", fallback="", reasoning_effort="medium")),
        _boot_app_version="0.0.9",
        _boot_git_commit="abc123",
        _autonomy_mode=SimpleNamespace(value="full_access"),
        sandbox=SimpleNamespace(name="unconfined"),
        tools=SimpleNamespace(list_tools=lambda: []),
        _build_active_model=lambda **_kw: model,
    )
    return rt, store, core_groups, model


def test_select_group_responders_mentions_and_broadcast():
    members = [
        GroupMemberProfile("jaeger", "Ares", "Coordinator", "", "", ("ares", "jaeger"), True),
        GroupMemberProfile("systems_principal", "Rivet", "Systems", "", "", ("rivet", "systems_principal"), False),
        GroupMemberProfile("reliability_auditor", "Vale", "QA", "", "", ("vale", "reliability_auditor"), False),
    ]
    assert [m.member_id for m in select_group_responders("Who is here", members)] == [
        "jaeger",
        "systems_principal",
        "reliability_auditor",
    ]
    assert [m.member_id for m in select_group_responders("@rivet @vale check this", members)] == [
        "systems_principal",
        "reliability_auditor",
    ]
    assert [m.member_id for m in select_group_responders("@everybody sound off", members)] == [
        "jaeger",
        "systems_principal",
        "reliability_auditor",
    ]
    # Unmatched explicit @mentions must NOT silently fall through to all members
    assert select_group_responders("@ghost check this", members) == []
    # Mixed matched + unmatched @mentions route only to matched members
    assert [m.member_id for m in select_group_responders("@rivet @ghost check this", members)] == [
        "systems_principal",
    ]
    # ConversationManager.plan_turn also returns no forced responders plus an unmatched signal
    from jaeger_gateway.group_settings import GroupRoomSettings
    from jaeger_gateway.runtime_modules.group_conversation_manager import ConversationManager
    unmatched_plan = ConversationManager().plan_turn("@ghost check this", members, settings=GroupRoomSettings())
    assert unmatched_plan.initial_speakers == []
    assert unmatched_plan.speaker_selection == "unmatched_mention"
    assert unmatched_plan.diagnostics["trigger"] == "unmatched_mention"
    assert unmatched_plan.diagnostics["unmatched_mentions"] == ["ghost"]


def test_execute_group_turn_dispatches_all_members_and_persists_attribution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    rt, store, core_groups, model = _make_group_runtime(tmp_path)
    monkeypatch.setattr(
        "jaeger_gateway.runtime_modules.group_turn_runner.resolve_turn_model",
        lambda _rt, _prompt: (model, "default"),
    )
    monkeypatch.setattr(
        "jaeger_gateway.runtime_modules.group_turn_runner.guard_with_preflight",
        lambda _rt, mod, **_kw: mod,
    )
    gid = "grp_test_room"
    agent_ids = ["jaeger", "systems_principal", "reliability_auditor", "research_strategist"]
    sess = store.create_session(
        title="Everybody",
        metadata={"kind": "group", "group_id": gid, "agent_ids": agent_ids},
    )
    core_groups.create_group(
        name="Everybody",
        group_id=gid,
        members=[{"member_id": aid, "display_name": aid, "kind": "agent"} for aid in agent_ids],
        metadata={"session_id": sess["session_id"]},
    )
    store.append_message(sess["session_id"], "user", "Who is here")

    hub = SessionEventHub()
    gen = hub.open_generation(sess["session_id"])
    res = execute_group_turn(rt, sess["session_id"], "Who is here", gen, hub, metadata=sess["metadata"])

    assert res["ok"] is True
    assert res["group_messages_persisted"] is True
    assert [r["sender_name"] for r in res["group_replies"]] == ["Ares", "Rivet", "Vale", "Folio"]
    assert len(model.calls) == 4

    persisted = [m for m in store.list_messages(sess["session_id"]) if m["role"] == "assistant"]
    assert len(persisted) == 4
    assert [m["metadata"]["sender_name"] for m in persisted] == ["Ares", "Rivet", "Vale", "Folio"]
    assert all(m["metadata"]["kind"] == "group_reply" for m in persisted)

    group_msgs = core_groups.list_messages(gid)
    assert group_msgs is not None
    assert [m["sender_id"] for m in group_msgs] == [
        "owner",
        "jaeger",
        "systems_principal",
        "reliability_auditor",
        "research_strategist",
    ]


def test_execute_group_turn_respects_mention_and_estop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    rt, store, core_groups, model = _make_group_runtime(tmp_path)
    monkeypatch.setattr(
        "jaeger_gateway.runtime_modules.group_turn_runner.resolve_turn_model",
        lambda _rt, _prompt: (model, "default"),
    )
    monkeypatch.setattr(
        "jaeger_gateway.runtime_modules.group_turn_runner.guard_with_preflight",
        lambda _rt, mod, **_kw: mod,
    )
    gid = "grp_mention"
    sess = store.create_session(
        title="Team",
        metadata={"kind": "group", "group_id": gid, "agent_ids": ["jaeger", "systems_principal", "reliability_auditor"]},
    )
    core_groups.create_group(
        name="Team",
        group_id=gid,
        members=[
            {"member_id": "jaeger", "display_name": "Ares", "kind": "agent"},
            {"member_id": "systems_principal", "display_name": "Rivet", "kind": "agent"},
            {"member_id": "reliability_auditor", "display_name": "Vale", "kind": "agent"},
        ],
    )
    hub = SessionEventHub()
    gen = hub.open_generation(sess["session_id"])
    res = execute_group_turn(rt, sess["session_id"], "@vale audit this", gen, hub, metadata=sess["metadata"])
    assert res["ok"] is True
    assert [r["sender_id"] for r in res["group_replies"]] == ["reliability_auditor"]

    # E-Stop blocks execution with zero model calls.
    rt_stopped, store2, _, model2 = _make_group_runtime(tmp_path / "estop", estop=True)
    sess2 = store2.create_session(title="Team", metadata={"kind": "group", "group_id": "grp_stop", "agent_ids": ["jaeger"]})
    gen2 = hub.open_generation(sess2["session_id"])
    res_stop = execute_group_turn(rt_stopped, sess2["session_id"], "hello", gen2, hub, metadata=sess2["metadata"])
    assert res_stop["ok"] is False
    assert res_stop["error"] == "estop_active"
    assert model2.calls == []


def test_specialist_prompt_anchors_on_specialist_name_not_jaeger():
    vale = next(a for a in BUILTIN_SPECIALIST_AGENTS if a.agent_id == "reliability_auditor")
    prompt = compile_layered_system_prompt(
        IdentityProfile(ai_name="Vale", owner_name="Alex"),
        character=None,
        agent=vale,
    )
    assert prompt.startswith(f"You are {vale.name},")
    assert "You are Jaeger" not in prompt
    assert "Alex" in prompt


def test_session_compress_reads_latest_window_and_does_not_duplicate_old_messages(tmp_path: Path):
    rt, store, _, _ = _make_group_runtime(tmp_path)
    sess = store.create_session(title="Long Chat")
    sid = sess["session_id"]
    for i in range(230):
        role = "user" if i % 2 == 0 else "assistant"
        store.append_message(sid, role, f"turn-message-{i:03d}")

    res1 = session_compress(rt, sid, reason="auto_compact", keep_recent=4)
    assert res1["compacted"] is True
    after1 = store.list_messages(sid, after_id=store.get_context_reset_after_id(sid), limit=50)
    preserved_texts_1 = [m["content"] for m in after1 if (m.get("metadata") or {}).get("source") == "compaction_tail_preserved"]
    assert preserved_texts_1 == [
        "turn-message-226",
        "turn-message-227",
        "turn-message-228",
        "turn-message-229",
    ]
    assert all((m.get("metadata") or {}).get("internal") is True for m in after1 if (m.get("metadata") or {}).get("source") == "compaction_tail_preserved")
    # Never re-inserts stale message #196..#199!
    assert not any("turn-message-19" in t for t in preserved_texts_1)

    # Add new messages and compact a second time: should NOT re-insert prior preserved messages.
    store.append_message(sid, "user", "fresh-user-1")
    store.append_message(sid, "assistant", "fresh-asst-1")
    store.append_message(sid, "user", "fresh-user-2")
    store.append_message(sid, "assistant", "fresh-asst-2")
    res2 = session_compress(rt, sid, reason="auto_compact", keep_recent=2)
    assert res2["compacted"] is True
    after2 = store.list_messages(sid, after_id=store.get_context_reset_after_id(sid), limit=50)
    preserved_texts_2 = [m["content"] for m in after2 if (m.get("metadata") or {}).get("source") == "compaction_tail_preserved"]
    assert preserved_texts_2 == ["fresh-user-2", "fresh-asst-2"]


def test_slash_meta_questions_do_not_trigger_workflows():
    assert extract_inline_slash_commands("Explain /ship and /fix") is None
    assert extract_inline_slash_commands("Can you explain /ship and /fix?") is None
    assert extract_inline_slash_commands("Could you describe /audit?") is None
    assert expand_workflow_slash_command("Deploy Nexus to production, not locally") is None
    combo = extract_inline_slash_commands("/audit /teamwork check gateway")
    assert combo is not None
    assert combo["read_only_turn"] is True


def test_vision_candidates_prioritize_cloud_and_preserve_primary_error(monkeypatch: pytest.MonkeyPatch):
    rt = SimpleNamespace(
        routing=SimpleNamespace(load=lambda: SimpleNamespace(vision="codex:gpt-6.3-astra", primary="codex:gpt-6.3-astra")),
    )
    cands = vision_model_candidates(rt)
    assert cands[0] == "codex:gpt-6.3-astra"
    assert cands.index("codex:gpt-6.3-astra") < cands.index("qwen3-vl:8b-instruct")

    def _boom_cloud(_rt: Any, _model_id: str, **_kw: Any) -> str:
        raise RuntimeError("primary_cloud_vision_quota_exceeded")

    def _boom_ollama(*_a: Any, **_kw: Any) -> Any:
        raise URLError("Connection refused")

    monkeypatch.setattr("jaeger_gateway.runtime_modules.vision_inference_service._call_cloud_vision", _boom_cloud)
    monkeypatch.setattr("jaeger_gateway.runtime_modules.vision_inference_service.urlopen", _boom_ollama)
    with pytest.raises(RuntimeError, match="primary_cloud_vision_quota_exceeded"):
        call_ollama_vision(rt, b64_image="iVBORw0KGgo=", prompt="describe")


def test_room_models_shared_snapshot_and_pins(tmp_path, monkeypatch):
    from threading import Barrier
    from jaeger_gateway.runtime_modules import room_first_pass

    rt, store, _, _ = _make_group_runtime(tmp_path)
    pins = {'jaeger': 'codex:test', 'systems_principal': 'gemini-cli:test'}
    session = store.create_session(title='Room', metadata={'kind': 'group', 'agent_ids': list(pins),
                                   'room_models': pins, 'model': 'grok:ignore'})
    sid = session['session_id']
    gate = Barrier(2, timeout=3)
    histories = {}

    def build(*, explicit_model_id, allow_fallback):
        assert not allow_fallback
        return SimpleNamespace(model_id=explicit_model_id)

    def reply(model, messages, **kwargs):
        histories[model.model_id] = messages[1:]
        gate.wait()
        return {'content': 'response ' + model.model_id, 'model': model.model_id}

    rt._build_active_model = build
    monkeypatch.setattr(room_first_pass, 'guard_with_preflight', lambda rt, model, **kw: model)
    monkeypatch.setattr(room_first_pass, 'complete_model', reply)
    hub = SessionEventHub()
    result = execute_group_turn(rt, sid, 'question', hub.open_generation(sid), hub)
    assert result['ok'], result
    assert set(histories) == set(pins.values())
    assert histories['codex:test'] == histories['gemini-cli:test']
    assert [r['company'] for r in result['group_replies']] == ['OpenAI', 'Google']
    rt._build_active_model = lambda **kw: SimpleNamespace(model_id='grok:wrong')
    result = execute_group_turn(rt, sid, '@rivet check', hub.open_generation(sid), hub)
    assert result['error'] == 'room_unavailable'
    assert len([m for m in store.list_messages(sid) if m['role'] == 'assistant']) == 2


def test_room_connection_boundaries():
    from jaeger_gateway.room_connections import connection_info, valid_locks
    assert not valid_locks({'a': 'gemini:m', 'b': 'gemini-cli:n'}, ['a', 'b'])
    assert not valid_locks({'a': 'codex:m', 'b': 'agy-claude:n'}, ['a', 'b'])
    assert connection_info('chatgpt:test')['connection'] == 'codex'
    assert connection_info('agy-claude:test')['connection'] == 'agy-claude'
