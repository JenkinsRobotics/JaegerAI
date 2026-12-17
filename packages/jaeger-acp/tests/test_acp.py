"""Standalone unit & offline stdio-subprocess E2E tests for packages/jaeger-acp."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

from jaeger_acp import (
    BUILTIN_ACP_AGENTS,
    PINNED_CODEX_ACP_PACKAGE,
    AcpAgentBridge,
    AcpClientError,
    AcpSession,
    AcpWorktreeError,
    AcpWorktreeManager,
    build_provider_subprocess_env,
    discover_acp_agents,
    hydrate_login_path,
)

_FAKE_ACP_SERVER = r"""
import json, os, sys, time
from pathlib import Path

mode = sys.argv[1] if len(sys.argv) > 1 else "ok"
marker_path = sys.argv[2] if len(sys.argv) > 2 else ""
sid = "sess_fake_001"
req_counter = 1000
init_seen = {}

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
        init_seen = msg.get("params") or {}
        if marker_path and mode == "check_init":
            Path(marker_path).write_text(json.dumps(init_seen), encoding="utf-8")
        send({"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": 1, "agentInfo": {"name": "fake-acp"}}})
    elif method == "session/new":
        send({"jsonrpc": "2.0", "id": rid, "result": {"sessionId": sid}})
    elif method == "session/load":
        sid = msg["params"]["sessionId"]
        if mode == "record_load":
            Path(marker_path).write_text(json.dumps(msg["params"]), encoding="utf-8")
        send({"jsonrpc": "2.0", "id": rid, "result": {"sessionId": sid}})
    elif method == "session/prompt":
        txt = msg["params"]["prompt"][0]["text"]
        if mode == "usage_limit":
            send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32001, "message": "You hit your usage limit"}})
        elif mode == "thought_and_answer":
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "agent_thought_chunk",
                "content": {"type": "text", "text": "SECRET_THOUGHT_DO_NOT_SHOW"},
            }}})
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "Clean answer: " + txt},
            }}})
            send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}})
        elif mode == "env_dump":
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": json.dumps(dict(os.environ))},
            }}})
            send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}})
        elif mode == "noisy_stderr":
            # Emit >256 KB of stderr noise to prove bounded draining prevents pipe deadlock
            for i in range(600):
                sys.stderr.write(f"stderr-noise-line-{i:04d}-" + ("x" * 450) + "\n")
            sys.stderr.flush()
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "survived-stderr"},
            }}})
            send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}})
        elif mode == "permission_and_fs":
            # 1) Send unknown server->client request (must get -32601, not deadlock)
            req_counter += 1
            send({"jsonrpc": "2.0", "id": req_counter, "method": "vendor/unknown_cb", "params": {}})
            unknown_reply = read_next()
            # 2) Attempt out-of-cwd write (must be rejected with -32602)
            req_counter += 1
            escape_path = str(Path.cwd().parent / "escaped_file.txt")
            send({"jsonrpc": "2.0", "id": req_counter, "method": "fs/write_text_file", "params": {"path": escape_path, "content": "bad"}})
            escape_reply = read_next()
            # 3) Request permission for in-cwd write
            req_counter += 1
            send({"jsonrpc": "2.0", "id": req_counter, "method": "session/request_permission", "params": {
                "sessionId": sid,
                "toolCall": {"toolCallId": "tc_1", "title": "Write approved file", "kind": "edit", "rawInput": {"path": "approved.txt"}},
                "options": [
                    {"optionId": "allow_once", "name": "Allow once", "kind": "allow_once"},
                    {"optionId": "deny", "name": "Deny", "kind": "reject_once"},
                ],
            }})
            perm_reply = read_next()
            outcome = ((perm_reply or {}).get("result") or {}).get("outcome") or {}
            wrote = False
            read_back = ""
            if outcome.get("outcome") == "selected" and outcome.get("optionId") == "allow_once":
                target = str(Path.cwd() / "approved.txt")
                req_counter += 1
                send({"jsonrpc": "2.0", "id": req_counter, "method": "fs/write_text_file", "params": {"path": target, "content": "hello-from-acp\n"}})
                wrep = read_next()
                wrote = "error" not in (wrep or {})
                req_counter += 1
                send({"jsonrpc": "2.0", "id": req_counter, "method": "fs/read_text_file", "params": {"path": target}})
                rrep = read_next()
                read_back = ((rrep or {}).get("result") or {}).get("content", "").strip()
            payload = {
                "unknown_code": ((unknown_reply or {}).get("error") or {}).get("code"),
                "escape_code": ((escape_reply or {}).get("error") or {}).get("code"),
                "perm": outcome,
                "wrote": wrote,
                "read_back": read_back,
            }
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": json.dumps(payload)},
            }}})
            send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}})
        elif mode == "cancel_wait":
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "started-turn"},
            }}})
            while True:
                nxt = read_next()
                if nxt is None:
                    break
                if nxt.get("method") == "session/cancel":
                    if marker_path:
                        Path(marker_path).write_text("CANCELLED:" + str((nxt.get("params") or {}).get("sessionId")), encoding="utf-8")
                    send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "cancelled"}})
                    break
        elif mode == "crash_mid_turn":
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "partial-side-effect"},
            }}})
            sys.stderr.write("fatal crash after side effect\n")
            sys.stderr.flush()
            sys.exit(2)
        elif mode == "record_call":
            if marker_path:
                Path(marker_path).write_text("INVOKED:" + txt, encoding="utf-8")
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "ACP reply: " + txt},
            }}})
            send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}})
        else:
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "ACP reply: " + txt},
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
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def test_registry_uses_native_gemini_acp_and_pinned_codex_adapter() -> None:
    by_id = {s.agent_id: s for s in BUILTIN_ACP_AGENTS}
    assert by_id["gemini"].binary == "gemini"
    assert by_id["gemini"].args == ("--acp",)
    assert by_id["codex"].binary == "codex-acp"
    assert by_id["codex"].args == ()
    assert by_id["codex"].pinned_package == PINNED_CODEX_ACP_PACKAGE
    assert "--acp" not in by_id["codex"].args


def test_hydrate_login_path_and_discovery() -> None:
    p = hydrate_login_path(probe_shell=False)
    assert "/opt/homebrew/bin" in p or "/usr/local/bin" in p
    agents = discover_acp_agents(path_override="", probe_shell=False)
    ids = {a["agent_id"] for a in agents}
    assert {"claude", "codex", "gemini", "opencode", "cursor"} <= ids
    # Jaeger is independent of Hermes at runtime: no "hermes" ACP adapter may be registered.
    assert "hermes" not in ids
    assert all(a["available"] is False for a in agents)


def test_initialize_client_capabilities_and_thought_separation(tmp_path: Path) -> None:
    script = tmp_path / "fake_acp.py"
    script.write_text(_FAKE_ACP_SERVER, encoding="utf-8")
    init_marker = tmp_path / "init.json"

    with AcpSession([sys.executable, str(script), "check_init", str(init_marker)], cwd=tmp_path) as sess:
        assert sess.server_info["agentInfo"]["name"] == "fake-acp"
        init_payload = json.loads(init_marker.read_text(encoding="utf-8"))
        assert "clientCapabilities" in init_payload
        assert "capabilities" not in init_payload
        assert init_payload["clientCapabilities"]["fs"]["readTextFile"] is True
        assert init_payload["clientCapabilities"]["fs"]["writeTextFile"] is True

    deltas: list[tuple[str, str]] = []
    with AcpSession([sys.executable, str(script), "thought_and_answer"], cwd=tmp_path) as sess:
        out = sess.prompt("fix auth", on_delta=lambda text, ch: deltas.append((ch, text)))
        assert out["ok"] is True
        assert out["content"] == "Clean answer: fix auth"
        assert "SECRET_THOUGHT_DO_NOT_SHOW" not in out["content"]
        assert out["thoughts"] == "SECRET_THOUGHT_DO_NOT_SHOW"
        assert ("reasoning", "SECRET_THOUGHT_DO_NOT_SHOW") in deltas
        assert ("answer", "Clean answer: fix auth") in deltas


def test_bidirectional_permission_and_fs_callbacks_and_fail_closed(tmp_path: Path) -> None:
    script = tmp_path / "fake_acp.py"
    script.write_text(_FAKE_ACP_SERVER, encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()

    # 1. Without a permission handler: fails closed (cancelled) instead of hanging or approving
    with AcpSession([sys.executable, str(script), "permission_and_fs"], cwd=work) as sess:
        out = sess.prompt("try write")
        data = json.loads(out["content"])
        assert data["unknown_code"] == -32601
        assert data["escape_code"] == -32602
        assert data["perm"] == {"outcome": "cancelled"}
        assert data["wrote"] is False
        assert not (work / "approved.txt").exists()
        assert not (tmp_path / "escaped_file.txt").exists()

    # 2. With an explicit approval handler: approves allow_once, writes & reads inside cwd, still blocks escape
    seen_perms: list[dict] = []

    def approve_once(req: dict, _cancel=None) -> dict:
        seen_perms.append(req)
        return {"outcome": {"outcome": "selected", "optionId": "allow_once"}}

    with AcpSession(
        [sys.executable, str(script), "permission_and_fs"],
        cwd=work,
        on_permission_request=approve_once,
    ) as sess:
        out = sess.prompt("write approved file")
        data = json.loads(out["content"])
        assert len(seen_perms) == 1
        assert data["perm"] == {"outcome": "selected", "optionId": "allow_once"}
        assert data["wrote"] is True
        assert data["read_back"] == "hello-from-acp"
        assert (work / "approved.txt").read_text(encoding="utf-8").strip() == "hello-from-acp"
        assert not (tmp_path / "escaped_file.txt").exists()


def test_strict_env_allowlist_strips_gateway_and_cross_provider_secrets(tmp_path: Path, monkeypatch) -> None:
    script = tmp_path / "fake_acp.py"
    script.write_text(_FAKE_ACP_SERVER, encoding="utf-8")
    monkeypatch.setenv("JAEGER_GATEWAY_TOKEN", "gw-secret-token")
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "discord-secret")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-only")
    monkeypatch.setenv("GEMINI_API_KEY", "gm-gemini-only")

    # Direct helper check
    gem_env = build_provider_subprocess_env(("GEMINI_API_KEY",))
    assert gem_env["GEMINI_API_KEY"] == "gm-gemini-only"
    assert "JAEGER_GATEWAY_TOKEN" not in gem_env
    assert "DISCORD_BOT_TOKEN" not in gem_env
    assert "OPENAI_API_KEY" not in gem_env

    # End-to-end subprocess check through AcpAgentBridge
    bridge = AcpAgentBridge(
        workspace=tmp_path,
        worktree_dir=tmp_path / "wts",
        command_overrides={"gemini": [sys.executable, str(script), "env_dump"]},
    )
    res = bridge.run_prompt(agent_ids=["gemini"], prompt="dump env", thread_id="t_env")
    assert res["ok"] is True
    child_env = json.loads(res["result"]["content"])
    assert child_env.get("GEMINI_API_KEY") == "gm-gemini-only"
    assert "JAEGER_GATEWAY_TOKEN" not in child_env
    assert "DISCORD_BOT_TOKEN" not in child_env
    assert "OPENAI_API_KEY" not in child_env


def test_bounded_stderr_drain_does_not_deadlock(tmp_path: Path) -> None:
    script = tmp_path / "fake_acp.py"
    script.write_text(_FAKE_ACP_SERVER, encoding="utf-8")

    with AcpSession([sys.executable, str(script), "noisy_stderr"], cwd=tmp_path) as sess:
        out = sess.prompt("noise test", timeout_s=10.0)
        assert out["ok"] is True
        assert out["content"] == "survived-stderr"
        assert len(sess.stderr_tail.splitlines()) <= 80


def test_acp_flag_probe_fast_fails_unsupported_cli(tmp_path: Path) -> None:
    fake_cli = tmp_path / "fake-codex"
    fake_cli.write_text("#!/bin/sh\necho 'Usage: fake-codex app-server'\nexit 0\n", encoding="utf-8")
    fake_cli.chmod(fake_cli.stat().st_mode | stat.S_IXUSR)

    sess = AcpSession([str(fake_cli), "--acp"], cwd=tmp_path, probe_acp_flag=True)
    t0 = time.monotonic()
    try:
        sess.initialize()
        raise AssertionError("Expected AcpClientError for unsupported --acp")
    except AcpClientError as exc:
        assert exc.code == "acp_unsupported"
        assert exc.dispatched is False
        assert exc.replay_safe is True
        assert (time.monotonic() - t0) < 3.0


def test_cancel_event_sends_session_cancel_to_exact_child_turn(tmp_path: Path) -> None:
    script = tmp_path / "fake_acp.py"
    script.write_text(_FAKE_ACP_SERVER, encoding="utf-8")
    marker = tmp_path / "cancel_marker.txt"
    started = threading.Event()
    cancel_ev = threading.Event()

    def _on_delta(text: str, _ch: str) -> None:
        if "started-turn" in text:
            started.set()

    def _trigger_stop() -> None:
        started.wait(timeout=5.0)
        cancel_ev.set()

    stopper = threading.Thread(target=_trigger_stop, daemon=True)
    stopper.start()
    with AcpSession([sys.executable, str(script), "cancel_wait", str(marker)], cwd=tmp_path) as sess:
        out = sess.prompt("long task", timeout_s=15.0, on_delta=_on_delta, cancel_event=cancel_ev)
        assert out["ok"] is False
        assert out["verdict"] == "cancelled"
        assert out["stop_reason"] == "cancelled"
    assert marker.read_text(encoding="utf-8") == "CANCELLED:sess_fake_001"


def test_new_acp_bridge_loads_saved_session_in_original_worktree(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    script = tmp_path / "peer.py"
    marker = tmp_path / "load.json"
    script.write_text(_FAKE_ACP_SERVER, encoding="utf-8")
    settings = {"workspace": repo, "worktree_dir": tmp_path / "wt",
                "command_overrides": {"gemini": [sys.executable, str(script), "record_load", str(marker)]}}
    receipts = []
    turn = {"agent_ids": ["gemini"], "thread_id": "thread", "use_worktree": True}
    first = AcpAgentBridge(**settings).run_prompt(
        **turn, prompt="First", on_dispatch=lambda sid, path, isolated: receipts.append({
            "agent_id": "gemini", "provider_session_id": sid, "path": str(path), "workspace": str(repo), "isolated": isolated,
        }),
    )
    assert first["ok"] and not marker.exists()
    continuation = receipts[0]
    draft = Path(continuation["path"]) / "draft.txt"
    draft.write_text("preserved", encoding="utf-8")
    second = AcpAgentBridge(**settings).run_prompt(**turn, prompt="Continue", continuation=continuation)
    assert second["ok"]
    assert json.loads(marker.read_text(encoding="utf-8")) == {
        "sessionId": continuation["provider_session_id"], "cwd": continuation["path"], "mcpServers": [],
    }
    assert draft.read_text(encoding="utf-8") == "preserved"


def test_acp_worktree_fail_closed_and_dirty_preservation(tmp_path: Path) -> None:
    mgr = AcpWorktreeManager(base_dir=tmp_path / "wt_cache")

    # 1. Fail closed when directory is NOT a git repo
    non_git = tmp_path / "not_a_repo"
    non_git.mkdir()
    try:
        mgr.acquire(non_git, "thread-fail", require_isolation=True)
        raise AssertionError("Expected AcpWorktreeError for non-git dir")
    except AcpWorktreeError as exc:
        assert exc.code == "not_a_git_repo"

    script = tmp_path / "fake_acp.py"
    script.write_text(_FAKE_ACP_SERVER, encoding="utf-8")
    marker = tmp_path / "should_not_run.txt"
    bridge = AcpAgentBridge(
        workspace=non_git,
        worktree_dir=tmp_path / "wt_cache",
        command_overrides={"gemini": [sys.executable, str(script), "record_call", str(marker)]},
    )
    res = bridge.run_prompt(agent_ids=["gemini"], prompt="edit file", cwd=non_git, thread_id="t_fail", use_worktree=True)
    assert res["ok"] is False
    assert res["code"] == "not_a_git_repo"
    assert res["worktree_isolated"] is False
    assert not marker.exists()

    # 2. Real git repo: dirty worktree is PRESERVED on release; clean worktree removes cleanly
    repo = tmp_path / "repo"
    _init_git_repo(repo)
    wt_dirty, isolated = mgr.acquire(repo, "thread-dirty", require_isolation=True)
    assert isolated is True
    (wt_dirty / "WIP.txt").write_text("important draft\n", encoding="utf-8")
    assert mgr.release(repo, wt_dirty) is False  # MUST NOT force-delete dirty work!
    assert (wt_dirty / "WIP.txt").read_text(encoding="utf-8") == "important draft\n"
    assert not (repo / "WIP.txt").exists()  # Original checkout untouched

    wt_clean, isolated_clean = mgr.acquire(repo, "thread-clean", require_isolation=True)
    assert isolated_clean is True
    assert mgr.release(repo, wt_clean) is True
    assert not wt_clean.exists()


def test_acp_bridge_cross_agent_fallback_and_no_replay_on_unknown_outcome(tmp_path: Path) -> None:
    from jaeger_models import SharedProviderRestRegistry

    script = tmp_path / "fake_acp.py"
    script.write_text(_FAKE_ACP_SERVER, encoding="utf-8")
    rests = SharedProviderRestRegistry()

    # 1. Pure pre-execution usage_limit refusal (zero chunks/tools/callbacks) MAY fall over cleanly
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

    # 2. Mid-turn crash after dispatch (unknown outcome) MUST NOT replay onto the second agent!
    second_marker = tmp_path / "second_agent_invoked.txt"
    bridge2 = AcpAgentBridge(
        workspace=tmp_path,
        rests=SharedProviderRestRegistry(),
        worktree_dir=tmp_path / "wts2",
        command_overrides={
            "gemini": [sys.executable, str(script), "crash_mid_turn"],
            "codex": [sys.executable, str(script), "record_call", str(second_marker)],
        },
        network_probe=lambda: True,
    )
    res2 = bridge2.run_prompt(agent_ids=["gemini", "codex"], prompt="apply migration", thread_id="thr_2")
    assert res2["ok"] is False
    assert res2["replay_blocked"] is True
    assert res2["reason"] == "unknown_outcome_no_replay"
    assert not second_marker.exists()
