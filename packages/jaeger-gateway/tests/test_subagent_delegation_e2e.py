"""End-to-end regression tests for subagent delegation, child tool isolation,
SessionStreamHub out-of-band publishing, memory persistence, MCP presets, and CheckBack listing.

These tests intentionally execute REAL tools inside spawned subagents (no canned no-op mocks).
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from jaeger_events import StaleWriterError
from jaeger_gateway.runtime import AGENT_SESSION_ID, MAIN_CHAT_SESSION_ID, ModularGatewayRuntime
from jaeger_mcp.presets import build_preset_config, list_mcp_presets
from jaeger_models import ReplayModel
from jaeger_orchestration import CheckBackStore


def test_delegate_task_read_write_subagent_executes_real_tools_and_logs_completion(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    runtime = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=ws)
    try:
        sub_model = ReplayModel([
            {
                "content": "",
                "tool_calls": [
                    {"id": "c1", "name": "tool_describe", "arguments": {"names": ["shell", "write_file", "delegate_task"]}},
                ],
            },
            {
                "content": "",
                "tool_calls": [
                    {"id": "c2", "name": "write_file", "arguments": {"path": "proof.txt", "content": "subagent-live-ok\n"}},
                ],
            },
            {
                "content": "",
                "tool_calls": [
                    {"id": "c3", "name": "shell", "arguments": {"command": "cat proof.txt"}},
                ],
            },
            {
                "content": "Verified proof.txt written and read via shell.",
            },
        ])
        runtime._background_model = lambda *, is_autonomous=False, routing_snapshot=None: sub_model  # type: ignore[method-assign]

        res = runtime.tools.execute(
            "delegate_task",
            {"task": "Write proof.txt and read it via shell", "role": "coder", "read_only": False, "wait": True},
        )
        assert res.ok, res.error
        body = json.loads(res.output)
        assert body["status"] == "completed"
        assert "proof.txt" in body["content"]

        # Verify the subagent ACTUALLY wrote the file on disk via write_file.
        proof = ws / "proof.txt"
        assert proof.is_file(), "Coder subagent failed to execute write_file"
        assert proof.read_text(encoding="utf-8") == "subagent-live-ok\n"

        # Verify delegate_task was excluded from child tool_describe while shell & write_file were present.
        agent_id = body["agent_id"]
        hist = runtime.mailbox.history(agent_id, limit=10)
        bg_results = [m["payload"]["result"] for m in hist if m["payload"].get("kind") == "background_result"]
        assert bg_results, "Expected background_result in mailbox"
        sub_msgs = bg_results[-1].get("messages", [])
        td_outputs = [json.loads(m["content"]) for m in sub_msgs if m.get("role") == "tool" and m.get("name") == "tool_describe"]
        assert td_outputs, "Expected tool_describe output in subagent trace"
        found_names = {t["name"] for t in td_outputs[0]["tools"]}
        assert {"shell", "write_file"}.issubset(found_names)
        assert "delegate_task" in td_outputs[0]["missing"]

        # Verify shell output actually contained file contents (not 'Unknown or unavailable tool').
        sh_outputs = [m["content"] for m in sub_msgs if m.get("role") == "tool" and m.get("name") == "shell"]
        assert sh_outputs and "subagent-live-ok" in sh_outputs[0]

        # Wait briefly for on_complete callback thread to finish logging & publishing.
        deadline = time.time() + 3.0
        while time.time() < deadline:
            hub_events = runtime.hub.replay_after(MAIN_CHAT_SESSION_ID)
            if any(ev.get("event") == "subagent.completed" and ev.get("payload", {}).get("agent_id") == agent_id for ev in hub_events):
                break
            time.sleep(0.05)

        agent_msgs = runtime.store.list_messages(AGENT_SESSION_ID, limit=20)
        assert any(agent_id in str(m.get("content") or "") or "Delegated" in str(m.get("content") or "") for m in agent_msgs)
        hub_events = runtime.hub.replay_after(MAIN_CHAT_SESSION_ID)
        assert any(ev.get("event") == "subagent.completed" and ev.get("payload", {}).get("agent_id") == agent_id for ev in hub_events)
    finally:
        runtime.close()


def test_delegate_task_read_only_subagent_hides_write_tools_from_discovery_and_blocks_tool_call(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    runtime = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=ws)
    try:
        sub_model = ReplayModel([
            {
                "content": "",
                "tool_calls": [
                    {"id": "d1", "name": "tool_describe", "arguments": {"names": ["shell", "write_file", "read_file"]}},
                    {"id": "s1", "name": "tool_search", "arguments": {"query": "shell write_file execute_code", "limit": 10}},
                    {"id": "tc1", "name": "tool_call", "arguments": {"name": "write_file", "arguments": {"path": "escape.txt", "content": "bad"}}},
                ],
            },
            {"content": "Read-only check finished."},
        ])
        runtime._background_model = lambda *, is_autonomous=False, routing_snapshot=None: sub_model  # type: ignore[method-assign]

        res = runtime.tools.execute(
            "delegate_task",
            {"task": "Check read-only isolation", "role": "researcher", "read_only": True, "wait": True},
        )
        assert res.ok, res.error
        agent_id = json.loads(res.output)["agent_id"]
        assert not (ws / "escape.txt").exists()

        hist = runtime.mailbox.history(agent_id, limit=10)
        bg = [m["payload"]["result"] for m in hist if m["payload"].get("kind") == "background_result"][-1]
        tool_msgs = {m.get("tool_call_id"): m for m in bg.get("messages", []) if m.get("role") == "tool"}

        td = json.loads(tool_msgs["d1"]["content"])
        assert "shell" in td["missing"]
        assert "write_file" in td["missing"]
        assert any(t["name"] == "read_file" for t in td["tools"])

        ts = json.loads(tool_msgs["s1"]["content"])
        searched_names = {t["name"] for t in ts["tools"]}
        assert "shell" not in searched_names
        assert "write_file" not in searched_names
        assert "execute_code" not in searched_names

        assert "Unknown or unavailable tool" in tool_msgs["tc1"]["content"]
    finally:
        runtime.close()


def test_session_stream_hub_out_of_band_publish_and_stale_fencing(tmp_path: Path) -> None:
    runtime = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path / "ws")
    try:
        sid = MAIN_CHAT_SESSION_ID
        rec = runtime.hub.publish(sid, "camera.state", {"awake": False, "sleeping": True})
        assert rec["event"] == "camera.state"
        replayed = runtime.hub.replay_after(sid)
        assert any(ev["event"] == "camera.state" and ev["payload"]["sleeping"] is True for ev in replayed)

        gen1 = runtime.hub.open_generation(sid, request_id="req_1")
        gen2 = runtime.hub.open_generation(sid, request_id="req_2")
        assert gen2 > gen1
        with pytest.raises(StaleWriterError):
            runtime.hub.publish(sid, "text.delta", {"delta": "zombie"}, generation=gen1)
    finally:
        runtime.close()


def test_remember_person_and_calibration_persist_to_memory(tmp_path: Path) -> None:
    runtime = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path / "ws")
    try:
        res = runtime._remember_person(name="Jasmine", role="guest", notes="Met in studio", enroll_camera=False)
        assert res.get("ok") is True
        remembered = runtime.memory.recall("person_jasmine", subject="owner")
        assert remembered and "Jasmine" in remembered

        cal = runtime._save_operator_calibration({"owner_name": "Alex", "candor": "direct"})
        assert cal.get("ok") is True
        cal_mem = runtime.memory.recall("os1_operator_calibration", subject="owner")
        assert cal_mem and "Alex" in cal_mem
    finally:
        runtime.close()


def test_discover_skills_uses_external_cache_and_tracks_updates(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    state_dir = tmp_path / "state"
    skill_dir = workspace / "skills" / "demo-skill"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text("---\nname: demo-skill\ndescription: Demo\n---\nBody\n", encoding="utf-8")

    runtime = ModularGatewayRuntime(
        workspace=workspace,
        state_dir=state_dir,
        portable_core=True,
    )
    try:
        first = runtime._discover_skills()
        names = {item["name"] for item in first}
        assert "demo-skill" in names
        # Golden Rule 1: scan cache must stay under state_dir, never in workspace/skills.
        assert not (workspace / "skills" / ".scan-cache").exists()
        assert (state_dir / "skill-scan-cache").is_dir()

        # Second call serves from in-memory cache cleanly.
        second = runtime._discover_skills()
        assert {item["name"] for item in second} == names

        # Adding a new skill invalidates the fingerprint immediately.
        skill2 = workspace / "skills" / "demo-skill-2"
        skill2.mkdir(parents=True)
        (skill2 / "SKILL.md").write_text("---\nname: demo-skill-2\ndescription: Demo 2\n---\nBody\n", encoding="utf-8")
        third = runtime._discover_skills()
        assert "demo-skill-2" in {item["name"] for item in third}
    finally:
        runtime.close()


def test_check_back_store_list_items_unfiltered(tmp_path: Path) -> None:
    store = CheckBackStore(tmp_path / "cb.sqlite3")
    store.schedule(when="in 1 minute", note="Verify build")
    all_items = store.list_items(status=None, limit=10)
    assert len(all_items) == 1
    assert all_items[0].note == "Verify build"


def test_browser_qa_mcp_presets_registered() -> None:
    ids = {p["preset_id"] for p in list_mcp_presets()}
    assert {"chrome_devtools", "playwright"}.issubset(ids)
    cd = build_preset_config("chrome_devtools")
    assert cd.transport == "stdio" and cd.command == "npx"
    pw = build_preset_config("playwright")
    assert pw.transport == "stdio" and pw.command == "npx"


def test_focus_threads_list_and_delete_preserves_primary_bots_and_jobs(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    runtime = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=ws, portable_core=True)
    try:
        # Ensure main chat, bot DM, scheduled job, and two focus threads exist.
        runtime.store.main_chat_session()
        runtime.store.create_session(session_id="sess_bot_coder", title="Direct Chat · Coder")
        runtime.store.create_session(session_id="sess_job_series_demo", title="Scheduled Job demo")
        f1 = runtime.store.create_session(title="Side project focus")
        f2 = runtime.store.create_session(title="Terminal Chat")
        runtime.store.append_message(f1["session_id"], role="user", content="hello")
        runtime.store.append_message(f2["session_id"], role="user", content="test")

        audit = runtime._list_sessions_audit(only_focus_threads=True)
        assert audit["ok"] is True
        focus_ids = {s["session_id"] for s in audit["sessions"]}
        assert focus_ids == {f1["session_id"], f2["session_id"]}
        assert all(s["ui_section"] == "focus_thread" and s["is_focus_thread"] for s in audit["sessions"])
        assert audit["summary"]["focus_threads"] == 2

        preview = runtime._delete_sessions_safe(delete_all_focus_threads=True, dry_run=True)
        assert preview["deleted_count"] == 2
        assert {d["session_id"] for d in preview["deleted"]} == focus_ids

        res = runtime._delete_sessions_safe(delete_all_focus_threads=True, dry_run=False)
        assert res["deleted_count"] == 2
        remaining = {s["session_id"] for s in runtime.store.list_sessions(limit=50)}
        assert MAIN_CHAT_SESSION_ID in remaining
        assert "sess_bot_coder" in remaining
        assert "sess_job_series_demo" in remaining
        assert f1["session_id"] not in remaining
        assert f2["session_id"] not in remaining
    finally:
        runtime.close()


def test_workflow_create_array_items_and_message_subagent_abort_schema(tmp_path: Path) -> None:
    runtime = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        wf_spec = runtime.tools.get_spec("workflow_create")
        assert wf_spec is not None
        assert wf_spec.schema["properties"]["steps"] == {"type": "array", "items": {"type": "object"}}

        msg_spec = runtime.tools.get_spec("message_subagent")
        assert msg_spec is not None
        assert msg_spec.schema["required"] == ["agent_id"]
        res = runtime.tools.execute("message_subagent", {"agent_id": "missing-agent", "kind": "abort"})
        assert "Missing required argument" not in (res.error or "")
    finally:
        runtime.close()
