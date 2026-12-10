"""Vertical-slice integration tests: BotRoster + Gateway + Canonical WS + supervised ACP (Gemini & Codex)."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path

from jaeger_gateway.routes_canonical_ws import CallerContext, CanonicalRpcAuthority
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.runtime_modules.approval_coordinator import notify_approval_resolved

_ACP_SLICE_AGENT = r"""
import json, sys
from pathlib import Path

agent_name = sys.argv[1] if len(sys.argv) > 1 else "gemini"
cancel_marker = sys.argv[2] if len(sys.argv) > 2 else ""
sid = f"sess_{agent_name}_001"
req_id = 5000

def send(obj):
    print(json.dumps(obj), flush=True)

def read_next():
    for raw in sys.stdin:
        raw = raw.strip()
        if raw:
            return json.loads(raw)
    return None

while True:
    msg = read_next()
    if msg is None:
        break
    method = msg.get("method")
    rid = msg.get("id")
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": 1, "agentInfo": {"name": agent_name}}})
    elif method == "session/new":
        send({"jsonrpc": "2.0", "id": rid, "result": {"sessionId": sid}})
    elif method == "session/load":
        sid = msg["params"]["sessionId"]
        send({"jsonrpc": "2.0", "id": rid, "result": {"sessionId": sid}})
    elif method == "session/prompt":
        prompt = msg["params"]["prompt"][0]["text"]
        # Always emit a thought chunk first — must NEVER enter final answer
        send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
            "sessionUpdate": "agent_thought_chunk",
            "content": {"type": "text", "text": f"INTERNAL_THOUGHT_{agent_name.upper()}"},
        }}})
        if "[HOLD]" in prompt:
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": f"{agent_name}: streaming before stop"},
            }}})
            while True:
                nxt = read_next()
                if nxt is None:
                    break
                if nxt.get("method") == "session/cancel":
                    if cancel_marker:
                        Path(cancel_marker).write_text(f"CANCELLED:{agent_name}:{sid}", encoding="utf-8")
                    send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "cancelled"}})
                    break
        else:
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": f"{agent_name}: requesting approval... "},
            }}})
            target_file = f"{agent_name}_output.txt"
            req_id += 1
            send({"jsonrpc": "2.0", "id": req_id, "method": "session/request_permission", "params": {
                "sessionId": sid,
                "toolCall": {
                    "toolCallId": "tc_write",
                    "title": f"Write {target_file} in isolated worktree",
                    "kind": "edit",
                    "rawInput": {"path": target_file},
                },
                "options": [
                    {"optionId": "allow_once", "name": "Allow once", "kind": "allow_once"},
                    {"optionId": "deny", "name": "Deny", "kind": "reject_once"},
                ],
            }})
            reply = read_next() or {}
            outcome = (reply.get("result") or {}).get("outcome") or {}
            if outcome.get("outcome") == "selected" and outcome.get("optionId") == "allow_once":
                req_id += 1
                send({"jsonrpc": "2.0", "id": req_id, "method": "fs/write_text_file", "params": {
                    "path": str(Path.cwd() / target_file),
                    "content": f"written-by-{agent_name}\n",
                }})
                _ = read_next()
                send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": f"wrote {target_file}"},
                }}})
            else:
                send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": "permission denied"},
                }}})
            send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}})
    elif method == "session/close":
        break
"""


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@jaeger.local"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Jaeger Test"], cwd=repo, check=True)
    (repo / "README.md").write_text("base\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def _run_vertical_slice(tmp_path: Path, agent_id: str) -> None:
    repo = tmp_path / f"repo_{agent_id}"
    _init_git_repo(repo)
    script = tmp_path / f"fake_{agent_id}.py"
    script.write_text(_ACP_SLICE_AGENT, encoding="utf-8")
    cancel_marker = tmp_path / f"cancel_{agent_id}.txt"

    rt = ModularGatewayRuntime(state_dir=tmp_path / f"state_{agent_id}", workspace=repo, portable_core=True)
    try:
        rt.bot_roster.upsert(
            bot_id=agent_id,
            name=agent_id.title(),
            specialty=f"External ACP coding specialist ({agent_id})",
            backend="acp",
            acp_agent=agent_id,
            use_worktree=True,
        )
        rt.acp_bridge._overrides[agent_id] = [sys.executable, str(script), agent_id, str(cancel_marker)]

        auth = CanonicalRpcAuthority(
            store=rt.store,
            coordinator=rt.coordinator,
            hub=rt.hub,
            on_approval_resolved=lambda aid, dec, sid="": notify_approval_resolved(rt, aid, dec, sid),
        )
        owner = CallerContext(actor="owner:local", is_owner=True, is_owner_local=True)
        sid = f"sess_bot_{agent_id}"
        auth.dispatch("session.create", {"session_id": sid, "title": f"Direct Chat · @{agent_id}"}, lambda _s, _c: None, caller=owner)

        # 1) Streaming + Approval + Preserved Worktree
        sub = auth.dispatch(
            "prompt.submit",
            {"session_id": sid, "input_id": f"in_ok_{agent_id}", "prompt": "Write the proof file"},
            lambda _s, _c: None,
            caller=owner,
        )
        assert sub["admitted"] is True

        # Wait for open approval request via canonical session.resume
        prompt_entry = None
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            snap = auth.dispatch("session.resume", {"session_id": sid, "include_messages": False}, lambda _s, _c: None, caller=owner)
            if snap["open_requests"]:
                prompt_entry = snap["open_requests"][0]
                break
            time.sleep(0.05)
        assert prompt_entry is not None, f"Expected pending ACP approval for {agent_id}"
        assert f"acp:{agent_id}" in prompt_entry["approval"]["tool_name"]

        resp = auth.dispatch(
            "request.respond",
            {
                "prompt_id": prompt_entry["prompt_id"],
                "session_id": sid,
                "execution_generation": prompt_entry["execution_generation"],
                "payload": {"decision": "approve"},
            },
            lambda _s, _c: None,
            caller=owner,
        )
        assert resp["ok"] is True

        # Wait for completion
        final_snap = None
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            snap = auth.dispatch("session.resume", {"session_id": sid, "include_messages": True}, lambda _s, _c: None, caller=owner)
            if snap["handle"]["execution_state"] == "idle" and any(m["role"] == "assistant" for m in snap["messages"]):
                final_snap = snap
                break
            time.sleep(0.05)
        assert final_snap is not None
        asst = [m for m in final_snap["messages"] if m["role"] == "assistant"][-1]
        assert f"{agent_id}: requesting approval... wrote {agent_id}_output.txt" in asst["content"]
        assert f"INTERNAL_THOUGHT_{agent_id.upper()}" not in asst["content"]

        # Verify preserved isolated worktree & clean original checkout
        wt_meta = asst["metadata"].get("worktree") or {}
        assert wt_meta.get("isolated") is True
        assert wt_meta.get("preserved") is True
        assert wt_meta.get("dirty") is True
        wt_path = Path(wt_meta["path"])
        assert (wt_path / f"{agent_id}_output.txt").read_text(encoding="utf-8").strip() == f"written-by-{agent_id}"
        assert not (repo / f"{agent_id}_output.txt").exists()

        # Verify reasoning delta streamed separately in event journal
        events_win = auth.dispatch("session.events.since", {"session_id": sid, "after_seq": 0}, lambda _s, _c: None, caller=owner)
        channels = {(e["payload"].get("channel"), e["payload"].get("delta")) for e in events_win["events"] if e["event"] == "message.delta"}
        assert ("reasoning", f"INTERNAL_THOUGHT_{agent_id.upper()}") in channels

        # 2) Stop targets exact child turn via prompt.stop -> ACP session/cancel
        sub_hold = auth.dispatch(
            "prompt.submit",
            {"session_id": sid, "input_id": f"in_stop_{agent_id}", "prompt": "[HOLD] wait for stop"},
            lambda _s, _c: None,
            caller=owner,
        )
        assert sub_hold["admitted"] is True

        active_gen = 0
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            ev_win = auth.dispatch("session.events.since", {"session_id": sid, "after_seq": 0}, lambda _s, _c: None, caller=owner)
            if any("streaming before stop" in str(e["payload"].get("delta") or "") for e in ev_win["events"] if e["event"] == "message.delta"):
                active_gen = rt.coordinator.active_generation(sid)
                if active_gen >= 1:
                    break
            time.sleep(0.05)
        assert active_gen >= 1

        stop_res = auth.dispatch(
            "prompt.stop",
            {"session_id": sid, "execution_generation": active_gen},
            lambda _s, _c: None,
            caller=owner,
        )
        assert stop_res["ok"] is True

        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            if cancel_marker.is_file() and rt.coordinator.active_generation(sid) == 0:
                break
            time.sleep(0.05)
        assert cancel_marker.is_file()
        assert cancel_marker.read_text(encoding="utf-8").startswith(f"CANCELLED:{agent_id}:")
    finally:
        rt.close()


def test_gemini_acp_vertical_slice_gateway_and_ws(tmp_path: Path) -> None:
    _run_vertical_slice(tmp_path, "gemini")


def test_codex_pinned_adapter_vertical_slice_gateway_and_ws(tmp_path: Path) -> None:
    _run_vertical_slice(tmp_path, "codex")


def test_acp_bot_fails_closed_when_worktree_unavailable(tmp_path: Path) -> None:
    non_git = tmp_path / "plain_dir"
    non_git.mkdir()
    script = tmp_path / "fake_gemini.py"
    script.write_text(_ACP_SLICE_AGENT, encoding="utf-8")

    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=non_git, portable_core=True)
    try:
        rt.bot_roster.upsert(
            bot_id="gemini",
            name="Gemini",
            specialty="External ACP coding specialist",
            backend="acp",
            acp_agent="gemini",
            use_worktree=True,
        )
        rt.acp_bridge._overrides["gemini"] = [sys.executable, str(script), "gemini"]
        rt.store.create_session(session_id="sess_bot_gemini", title="Direct Chat · @gemini")
        _rid, fut = rt.coordinator.submit("sess_bot_gemini", "write file")
        res = fut.result(timeout=10.0)
        assert res["ok"] is False
        assert res["code"] == "not_a_git_repo"
        assert not (non_git / "gemini_output.txt").exists()
    finally:
        rt.close()
