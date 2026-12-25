"""Phase 4A tests: owner-isolated concurrent LSP queues, atomic pre-commit syntax gates, and AgentLoop deferred drain."""

from __future__ import annotations

import sys
import textwrap
from pathlib import Path
from typing import Any

from jaeger_loop import AgentLoop
from jaeger_lsp import LSPManager, ServerSpec, bind_lsp_owner
from jaeger_tools import (
    SearchReplaceEditor,
    ToolRegistry,
    lint_guarded_edit,
    register_builtin_tools,
)

_CONCURRENT_MOCK_LSP = textwrap.dedent(
    """
    import json, sys, time

    delay_ms = float(sys.argv[1]) if len(sys.argv) > 1 else 140.0
    docs = {}

    def send(obj):
        body = json.dumps(obj).encode("utf-8")
        sys.stdout.buffer.write(f"Content-Length: {len(body)}\\r\\n\\r\\n".encode("ascii") + body)
        sys.stdout.buffer.flush()

    def recv():
        headers = {}
        while True:
            line = sys.stdin.buffer.readline()
            if not line:
                return None
            if line in (b"\\r\\n", b"\\n"):
                break
            k, _, v = line.decode("ascii").partition(":")
            headers[k.strip().lower()] = v.strip()
        n = int(headers.get("content-length", "0"))
        return json.loads(sys.stdin.buffer.read(n).decode("utf-8"))

    def diags_for(text):
        out = []
        for idx, line in enumerate(text.splitlines()):
            for marker in ("ERR_WORKER_A", "ERR_WORKER_B", "ERR_DEFERRED_LOOP"):
                if marker in line:
                    out.append({
                        "range": {"start": {"line": idx, "character": 0}, "end": {"line": idx, "character": len(marker)}},
                        "severity": 1,
                        "code": "E_MOCK",
                        "source": "mock-lsp",
                        "message": f"Undefined {marker}",
                    })
        return out

    while True:
        msg = recv()
        if msg is None:
            break
        method = msg.get("method")
        if method == "initialize":
            send({"jsonrpc": "2.0", "id": msg["id"], "result": {"capabilities": {"textDocumentSync": 1, "diagnosticProvider": {"interFileDependencies": False}}}})
        elif method == "shutdown":
            send({"jsonrpc": "2.0", "id": msg["id"], "result": None})
        elif method == "exit":
            break
        elif method == "textDocument/didOpen":
            td = msg["params"]["textDocument"]
            docs[td["uri"]] = td["text"]
        elif method == "textDocument/didChange":
            uri = msg["params"]["textDocument"]["uri"]
            docs[uri] = msg["params"]["contentChanges"][-1]["text"]
        elif method == "textDocument/diagnostic":
            uri = msg["params"]["textDocument"]["uri"]
            if "ERR_DEFERRED_LOOP" in docs.get(uri, ""):
                # Hold this diagnostic until the scripted model attempts to finish.
                # Otherwise a busy runner can drain it before step two begins.
                from pathlib import Path
                release = Path(__file__).with_name("release-turn-end")
                deadline = time.monotonic() + 2.0
                while not release.exists() and time.monotonic() < deadline:
                    time.sleep(0.005)
            elif delay_ms > 0:
                time.sleep(delay_ms / 1000.0)
            send({"jsonrpc": "2.0", "id": msg["id"], "result": {"kind": "full", "items": diags_for(docs.get(uri, ""))}})
    """
).strip()


def _make_mock_mgr(tmp_path: Path, *, delay_ms: float = 160.0) -> LSPManager:
    script = tmp_path / "mock_concurrent_lsp.py"
    script.write_text(_CONCURRENT_MOCK_LSP, encoding="utf-8")
    spec = ServerSpec(
        server_id="mock-pull",
        command=(sys.executable, str(script), str(delay_ms)),
        extensions=(".py",),
        language_ids={".py": "python"},
    )
    return LSPManager(servers=[spec], wait_budget_s=2.0)


def test_two_concurrent_workers_editing_same_file_have_isolated_deferred_queues(tmp_path: Path) -> None:
    """Two autonomous workers editing the same file never receive each other's deferred diagnostics."""
    mgr = _make_mock_mgr(tmp_path, delay_ms=150.0)
    try:
        target = tmp_path / "shared.py"
        base = "x = 1\n"
        target.write_text(base, encoding="utf-8")
        # Warm the server once.
        mgr.check_edit(target, pre_text=None, post_text=base, workspace=tmp_path, inline_budget_s=2.0)

        # Worker A introduces ERR_WORKER_A; Worker B concurrently edits clean text on the same file.
        out_a = mgr.check_edit(
            target,
            pre_text=base,
            post_text="x = ERR_WORKER_A\n",
            workspace=tmp_path,
            owner="worker_a",
            inline_budget_s=0.03,
        )
        out_b = mgr.check_edit(
            target,
            pre_text=base,
            post_text="x = 2\n",
            workspace=tmp_path,
            owner="worker_b",
            inline_budget_s=0.03,
        )
        assert out_a.deferred is True
        assert out_b.deferred is True

        notes_a = mgr.wait_deferred("worker_a", timeout_s=4.0)
        notes_b = mgr.wait_deferred("worker_b", timeout_s=4.0)
        assert len(notes_a) == 1
        assert any("ERR_WORKER_A" in d.message for d in notes_a[0].diagnostics)
        assert notes_b == []
    finally:
        mgr.shutdown()


def test_same_owner_rapid_supersede_cancels_stale_ghost_error(tmp_path: Path) -> None:
    """When one owner fixes an error in edit 2 while edit 1 is still in flight, edit 1's ghost error is suppressed."""
    mgr = _make_mock_mgr(tmp_path, delay_ms=160.0)
    try:
        target = tmp_path / "rapid.py"
        base = "x = 1\n"
        target.write_text(base, encoding="utf-8")
        mgr.check_edit(target, pre_text=None, post_text=base, workspace=tmp_path, inline_budget_s=2.0)

        # Edit 1 introduces ERR_WORKER_A (slow, deferred); Edit 2 immediately fixes it to clean code.
        out1 = mgr.check_edit(
            target,
            pre_text=base,
            post_text="x = ERR_WORKER_A\n",
            workspace=tmp_path,
            owner="worker_rapid",
            inline_budget_s=0.02,
        )
        out2 = mgr.check_edit(
            target,
            pre_text="x = ERR_WORKER_A\n",
            post_text="x = 42\n",
            workspace=tmp_path,
            owner="worker_rapid",
            inline_budget_s=0.02,
        )
        assert out1.deferred and out2.deferred
        # Because edit 2 superseded edit 1 and inherits base ("x = 1"), final net introduced errors == [].
        notes = mgr.wait_deferred("worker_rapid", timeout_s=4.0)
        assert notes == []
    finally:
        mgr.shutdown()


def test_atomic_precommit_syntax_gate_rejects_different_syntax_error_with_same_count(tmp_path: Path) -> None:
    """Replacing syntax error A with a DIFFERENT syntax error B (count 1 == 1) is rejected without touching disk."""
    target = tmp_path / "broken.py"
    original = "def broken(:\n    return 1\n"
    target.write_text(original, encoding="utf-8")
    before_stat = target.stat()

    outcome = lint_guarded_edit(
        target,
        SearchReplaceEditor(),
        {"target": "def broken(:\n    return 1\n", "replacement": 'def broken():\n    return "unterminated\n'},
        workspace=tmp_path,
        use_persistent_lsp=False,
    )
    assert outcome.ok is False
    assert "rejected before commit" in outcome.message.lower()
    assert target.read_text(encoding="utf-8") == original
    # Pre-commit staging means the original target inode was never modified or replaced!
    assert target.stat().st_ino == before_stat.st_ino


def test_write_file_precommit_syntax_gate_blocks_new_broken_files(tmp_path: Path) -> None:
    """write_file rejects syntactically invalid Python/JSON/TOML before creating or overwriting files on disk."""
    tools = ToolRegistry(workspace=tmp_path)
    register_builtin_tools(tools, workspace=tmp_path, include_macos=False, include_process_tools=False)

    bad_py = tools.execute("write_file", {"path": "new_bad.py", "content": "def bad(:\n  pass\n"}, session_id="sess_w")
    assert bad_py.ok is False and "syntax error" in (bad_py.error or "").lower()
    assert not (tmp_path / "new_bad.py").exists()

    bad_json = tools.execute("write_file", {"path": "bad.json", "content": '{"v": NaN}'}, session_id="sess_w")
    assert bad_json.ok is False and not (tmp_path / "bad.json").exists()

    bad_toml = tools.execute("write_file", {"path": "bad.toml", "content": "[broken\na = 1\n"}, session_id="sess_w")
    assert bad_toml.ok is False and not (tmp_path / "bad.toml").exists()

    good_py = tools.execute("write_file", {"path": "good.py", "content": "x = 1\n"}, session_id="sess_w")
    assert good_py.ok is True and (tmp_path / "good.py").read_text(encoding="utf-8") == "x = 1\n"


def test_agent_loop_propagates_session_owner_and_drains_deferred_lsp_at_turn_end(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """End-to-end chain: AgentLoop -> bind_tool_session -> edit_file -> LSPManager(owner) -> turn.py turn-end gate."""
    mgr = _make_mock_mgr(tmp_path, delay_ms=140.0)
    monkeypatch.setattr("jaeger_lsp.get_lsp_manager", lambda: mgr)
    try:
        target = tmp_path / "app.py"
        target.write_text("value = 1\n", encoding="utf-8")
        # Warm server so cold-start latency doesn't skew timing.
        mgr.check_edit(target, pre_text=None, post_text="value = 1\n", workspace=tmp_path, inline_budget_s=2.0)

        tools = ToolRegistry(workspace=tmp_path)
        register_builtin_tools(tools, workspace=tmp_path, include_macos=False, include_process_tools=False)

        seen_prompts: list[str] = []
        turn_idx = [0]

        class _ScriptedModel:
            name = "scripted"
            model_id = "scripted"

            def complete(self, messages: list[dict[str, Any]], **_kw: Any) -> dict[str, Any]:
                turn_idx[0] += 1
                if turn_idx[0] == 1:
                    # Step 1: the server defers this diagnostic until step two.
                    return {
                        "content": "",
                        "tool_calls": [{
                            "id": "call_1",
                            "name": "edit_file",
                            "arguments": {"path": "app.py", "target": "value = 1", "replacement": "value = ERR_DEFERRED_LOOP"},
                        }],
                    }
                if turn_idx[0] == 2:
                    # Step 2: model attempts to finish immediately without fixing the deferred LSP error.
                    (tmp_path / "release-turn-end").touch()
                    return {"content": "Finished editing app.py.", "tool_calls": []}
                # Step 3: turn.py turn-end stop gate MUST have injected the deferred LSP diagnostic!
                joined = "\n".join(str(m.get("content") or "") for m in messages)
                seen_prompts.append(joined)
                return {
                    "content": "Caught deferred LSP error and fixed app.py.",
                    "tool_calls": [{
                        "id": "call_2",
                        "name": "edit_file",
                        "arguments": {"path": "app.py", "target": "value = ERR_DEFERRED_LOOP", "replacement": "value = 2"},
                    }],
                } if turn_idx[0] == 3 else {"content": "Fixed and verified app.py.", "tool_calls": []}

        loop = AgentLoop(
            model=_ScriptedModel(),
            tools=tools,
            session_id="sess_phase4a_e2e",
            workspace=tmp_path,
            verify_after_edit=False,
        )
        res = loop.run_turn("Update value in app.py", max_steps=6)
        assert res["verdict"] == "complete"
        assert seen_prompts, "Expected turn-end LSP gate to trigger a follow-up step"
        assert "ERR_DEFERRED_LOOP" in seen_prompts[0]
        assert "[LSP deferred diagnostics]" in seen_prompts[0]
        assert target.read_text(encoding="utf-8") == "value = 2\n"
    finally:
        with bind_lsp_owner(None):
            mgr.shutdown()
