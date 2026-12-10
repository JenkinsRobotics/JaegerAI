"""Tests for smart dynamic checkpoints, full chat history pagination, and live clock HUD."""
from __future__ import annotations
from pathlib import Path

from jaeger_ai.interfaces.nexus import gateway as nexus_gw
from jaeger_gateway.checkpoints import build_heuristic_checkpoints, merge_ai_checkpoints
from jaeger_gateway.store import GatewayStore


def test_heuristic_checkpoints_filter_noise_and_group_projects():
    msgs = [
        {"id": 10, "role": "user", "content": "Kick off the NAS sha256 verification against my backup manifest", "created_at": 1000.0},
        {"id": 11, "role": "user", "content": "hows it going", "created_at": 1050.0},
        {"id": 12, "role": "user", "content": "]", "created_at": 1060.0},
        {"id": 13, "role": "user", "content": "[SCHEDULED JOB FIRED NOW — job_id=abc] Check NAS", "created_at": 1070.0},
        {"id": 14, "role": "user", "content": "Now let's organize my Apple Reminders and Life OS notes using PARA", "created_at": 1200.0},
        {"id": 15, "role": "user", "content": "ok", "created_at": 1210.0},
        {"id": 16, "role": "user", "content": "Design creative worldbuilding storyboard and spatial lore map", "created_at": 1400.0},
        {"id": 17, "role": "user", "content": "What time is it?", "created_at": 1450.0},
    ]
    res = build_heuristic_checkpoints(msgs)
    cps = res["checkpoints"]
    assert len(cps) == 3
    assert [c["message_id"] for c in cps] == [10, 14, 16]
    assert cps[0]["project"] == "Storage & Backups"
    assert cps[1]["project"] == "Life OS & Productivity"
    assert cps[2]["project"] == "Creative & Worldbuilding"
    assert res["active_project"] == "Creative & Worldbuilding"


def test_merge_ai_checkpoints_preserves_pinned_and_rejects_unknown_ids():
    fallback = {
        "active_project": "Storage & Backups",
        "checkpoints": [{"id": "cp_10", "message_id": 10, "title": "NAS Verify", "project": "Storage & Backups", "summary": "", "turns": 2, "pinned": False, "auto": True}],
    }
    pinned = [{"id": "cp_99", "message_id": 99, "title": "My Kept Milestone", "project": "Creative & Worldbuilding", "summary": "Keep forever", "turns": 1, "pinned": True, "auto": False}]
    raw = '{"active_project":"Avatar & UI","checkpoints":[{"message_id":10,"project":"NAS","title":"Backup Check","summary":"Verified hashes","turns":3},{"message_id":99999,"project":"Fake","title":"Hallucinated","summary":"","turns":1}]}'
    merged = merge_ai_checkpoints(raw, valid_message_ids={10, 14}, fallback=fallback, existing_pinned=pinned)
    ids = [c["message_id"] for c in merged["checkpoints"]]
    assert 10 in ids
    assert 99 in ids
    assert 99999 not in ids
    assert merged["active_project"] == "Avatar & UI"


def test_store_checkpoints_persist_and_toggle_pin(tmp_path):
    store = GatewayStore(tmp_path / "gw.sqlite3")
    sid = store.main_chat_session()["session_id"]
    m1 = store.append_message(sid, "user", "Start NAS sha256 manifest backup verification")
    store.append_message(sid, "assistant", "Started verification.")
    m2 = store.append_message(sid, "user", "Build Pill-Bot avatar LED HUD clock display for Jaeger Nexus UI")
    store.append_message(sid, "assistant", "Building HUD.")

    initial = store.get_session_checkpoints(sid)
    assert initial["total_messages"] == 4
    assert len(initial["checkpoints"]) == 2
    assert initial["active_project"] == "Avatar & Nexus UI"

    pinned = store.toggle_checkpoint_pin(sid, message_id=m1, title="Backup Pin")
    by_id = {c["message_id"]: c for c in pinned["checkpoints"]}
    assert by_id[m1]["pinned"] is True
    assert by_id[m1]["title"] == "Backup Pin"

    # Saving new auto checkpoints must NEVER drop pinned ones
    saved = store.save_session_checkpoints(
        sid,
        checkpoints=[{"id": f"cp_{m2}", "message_id": m2, "title": "HUD", "project": "Avatar & Nexus UI", "summary": "", "turns": 1, "pinned": False, "auto": True}],
        active_project="Avatar & Nexus UI",
    )
    saved_ids = {c["message_id"] for c in saved["checkpoints"]}
    assert m1 in saved_ids and m2 in saved_ids


def test_nexus_gateway_translates_avatar_hud_and_auto_pulses_clock_on_time_query():
    evs = nexus_gw.translate("avatar.hud", {
        "kind": "clock", "title": "LOCAL TIME", "value": "12:08", "unit": "AM", "detail": "Mon, Nov 30 · PST", "duration_ms": 5200
    })
    assert len(evs) == 1
    assert evs[0]["event"] == "avatar_hud"
    assert evs[0]["kind"] == "clock"
    assert evs[0]["value"] == "12:08"

    started = nexus_gw.translate("run.started", {"prompt": "What time is it?"})
    hud_evs = [e for e in started if e.get("event") == "avatar_hud"]
    assert len(hud_evs) == 1
    assert hud_evs[0]["kind"] == "clock"
    assert hud_evs[0]["value"]


def test_kv_prefix_cache_stable_and_volatile_clock_at_tail(tmp_path: Path) -> None:
    """Live clock must live in the Tier-3 volatile tail AFTER the static prefix & deferred catalog so KV cache stays warm."""
    from jaeger_gateway.runtime import ModularGatewayRuntime
    from jaeger_loop.loop import AgentLoop
    from jaeger_models.router import ReplayModel

    rt = ModularGatewayRuntime(workspace=tmp_path, state_dir=tmp_path / "state")
    try:
        truth1 = rt._live_runtime_truth_block(tmp_path)  # noqa: SLF001
        truth2 = rt._live_runtime_truth_block(tmp_path)  # noqa: SLF001
        assert truth1 == truth2
        assert "Current local date/time:" not in truth1

        tail = rt._volatile_turn_tail("sess_kv_test", "what time is it?")  # noqa: SLF001
        assert "Current local date/time:" in tail

        replay = ReplayModel([{"content": "ok", "tool_calls": []}])
        loop = AgentLoop(
            model=replay,
            tools=rt.tools,
            system_prompt="STATIC_PREFIX" + truth1,
            volatile_system_suffix=tail,
            progressive_tools=True,
        )
        eff = loop._effective_system_prompt()  # noqa: SLF001
        assert eff.startswith("STATIC_PREFIX")
        assert "Current local date/time:" not in eff
        loop.run_turn("what time is it?", history=[{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}])
        sent_msgs = replay.calls[-1]["messages"]
        assert sum(1 for m in sent_msgs if m["role"] == "system") == 1
        assert sent_msgs[0]["role"] == "system" and "Current local date/time:" not in sent_msgs[0]["content"]
        assert sent_msgs[-1]["role"] == "user"
        assert "<system-reminder>" in sent_msgs[-1]["content"]
        assert "Current local date/time:" in sent_msgs[-1]["content"]
        assert sent_msgs[-1]["content"].endswith("what time is it?")
    finally:
        rt.close()
