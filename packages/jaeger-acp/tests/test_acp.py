"""Standalone unit & offline stdio-subprocess E2E tests for packages/jaeger-acp."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from jaeger_acp import AcpAgentBridge, AcpSession, AcpWorktreeManager, discover_acp_agents, hydrate_login_path

_FAKE_ACP_SERVER = """
import json, sys

mode = sys.argv[1] if len(sys.argv) > 1 else "ok"
sid = "sess_fake_001"
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    method = msg.get("method")
    rid = msg.get("id")
    if method == "initialize":
        print(json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": 1, "agentInfo": {"name": "fake-acp"}}}), flush=True)
    elif method == "session/new":
        print(json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"sessionId": sid}}), flush=True)
    elif method == "session/load":
        sid = msg["params"]["sessionId"]
        print(json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"sessionId": sid}}), flush=True)
    elif method == "session/prompt":
        if mode == "usage_limit":
            print(json.dumps({"jsonrpc": "2.0", "id": rid, "error": {"code": -32001, "message": "You hit your usage limit"}}), flush=True)
        else:
            txt = msg["params"]["prompt"][0]["text"]
            print(json.dumps({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {"content": {"type": "text", "text": "ACP reply: " + txt}}}}), flush=True)
            print(json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}}), flush=True)
    elif method == "session/close":
        break
"""


def test_hydrate_login_path_and_discovery() -> None:
    p = hydrate_login_path(probe_shell=False)
    assert "/opt/homebrew/bin" in p or "/usr/local/bin" in p
    agents = discover_acp_agents(path_override="", probe_shell=False)
    ids = {a["agent_id"] for a in agents}
    assert {"claude", "codex", "gemini", "opencode", "cursor", "hermes"} <= ids
    assert all(a["available"] is False for a in agents)


def test_acp_stdio_session_lifecycle_and_clean_close(tmp_path: Path) -> None:
    script = tmp_path / "fake_acp.py"
    script.write_text(_FAKE_ACP_SERVER, encoding="utf-8")

    with AcpSession([sys.executable, str(script), "ok"], cwd=tmp_path) as sess:
        assert sess.server_info["agentInfo"]["name"] == "fake-acp"
        sid = sess.new_session(cwd=tmp_path)
        assert sid == "sess_fake_001"
        out = sess.prompt("fix auth test")
        assert out["ok"] is True
        assert out["content"] == "ACP reply: fix auth test"
        assert out["stop_reason"] == "end_turn"


def test_acp_worktree_isolation_and_release(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@jaeger.local"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Jaeger Test"], cwd=repo, check=True)
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)

    mgr = AcpWorktreeManager(base_dir=tmp_path / "wt_cache")
    wt_path, isolated = mgr.acquire(repo, "thread-42")
    assert isolated is True
    assert wt_path.is_dir()
    assert (wt_path / "README.md").read_text(encoding="utf-8") == "hello\n"
    assert len(mgr.list_worktrees()) == 1

    assert mgr.release(repo, wt_path) is True
    assert not wt_path.exists()


def test_acp_bridge_cross_agent_fallback_with_shared_rests(tmp_path: Path) -> None:
    from jaeger_models import SharedProviderRestRegistry

    script = tmp_path / "fake_acp.py"
    script.write_text(_FAKE_ACP_SERVER, encoding="utf-8")
    rests = SharedProviderRestRegistry()
    bridge = AcpAgentBridge(
        workspace=tmp_path,
        rests=rests,
        worktree_dir=tmp_path / "wts",
        command_overrides={
            "claude": [sys.executable, str(script), "usage_limit"],
            "codex": [sys.executable, str(script), "ok"],
        },
        network_probe=lambda: True,
    )
    res = bridge.run_prompt(agent_ids=["claude", "codex"], prompt="refactor parser", thread_id="thr_1")
    assert res["ok"] is True
    assert res["switched"] is True
    assert res["step"]["model_id"] == "codex"
    assert res["result"]["content"] == "ACP reply: refactor parser"
    assert rests.is_resting("anthropic") is not None
