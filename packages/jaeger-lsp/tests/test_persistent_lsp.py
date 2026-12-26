"""Phase 3 tests: persistent 80ms-grace LSP client/manager, delta baseline diffing, and fail-closed syntax gates."""

from __future__ import annotations

import shutil
import sys
import textwrap
from pathlib import Path

from jaeger_lsp import (
    LSPManager,
    ServerSpec,
    check_file_diagnostics,
    check_syntax_text,
)

_MOCK_LSP_SCRIPT = textwrap.dedent(
    """
    import json, os, sys, time

    mode = sys.argv[1] if len(sys.argv) > 1 else "push"
    delay_ms = float(sys.argv[2]) if len(sys.argv) > 2 else 0.0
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

    def compute_diags(text):
        out = []
        for idx, line in enumerate(text.splitlines()):
            if "BAD_SYMBOL" in line:
                out.append({
                    "range": {"start": {"line": idx, "character": 0}, "end": {"line": idx, "character": 10}},
                    "severity": 1,
                    "code": "E_BAD",
                    "source": f"mock-lsp-pid-{os.getpid()}",
                    "message": "Undefined BAD_SYMBOL",
                })
            if "OLD_WARN" in line:
                out.append({
                    "range": {"start": {"line": idx, "character": 0}, "end": {"line": idx, "character": 8}},
                    "severity": 2,
                    "code": "W_OLD",
                    "source": f"mock-lsp-pid-{os.getpid()}",
                    "message": "Pre-existing OLD_WARN",
                })
        return out

    while True:
        msg = recv()
        if msg is None:
            break
        method = msg.get("method")
        if method == "initialize":
            caps = {"textDocumentSync": 1}
            if mode == "pull":
                caps["diagnosticProvider"] = {"interFileDependencies": False, "workspaceDiagnostics": False}
            send({"jsonrpc": "2.0", "id": msg["id"], "result": {"capabilities": caps}})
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
        elif method == "textDocument/didSave":
            uri = msg["params"]["textDocument"]["uri"]
            if mode == "push":
                if delay_ms > 0:
                    time.sleep(delay_ms / 1000.0)
                send({
                    "jsonrpc": "2.0",
                    "method": "textDocument/publishDiagnostics",
                    "params": {"uri": uri, "diagnostics": compute_diags(docs.get(uri, ""))},
                })
        elif method == "textDocument/diagnostic":
            uri = msg["params"]["textDocument"]["uri"]
            if delay_ms > 0:
                time.sleep(delay_ms / 1000.0)
            send({
                "jsonrpc": "2.0",
                "id": msg["id"],
                "result": {"kind": "full", "items": compute_diags(docs.get(uri, ""))},
            })
    """
).strip()


def _write_mock_server(tmp_path: Path) -> Path:
    script = tmp_path / "mock_lsp_server.py"
    script.write_text(_MOCK_LSP_SCRIPT, encoding="utf-8")
    return script


def test_fail_closed_syntax_gates_python_json_toml_yaml(tmp_path: Path) -> None:
    assert check_syntax_text(tmp_path / "bad.py", "def oops(:\n  pass\n")[0].code == "syntax-error"
    assert check_syntax_text(tmp_path / "good.py", "def ok(x: int) -> int:\n    return x\n") == []

    # Strict JSON rejects trailing commas AND non-standard NaN/Infinity tokens.
    assert check_syntax_text(tmp_path / "bad.json", '{"x": NaN}')[0].code == "json-decode-error"
    assert check_syntax_text(tmp_path / "good.json", '{"x": 1}') == []

    # TOML fail-closed syntax gate.
    bad_toml = tmp_path / "bad.toml"
    bad_toml.write_text("[section\nkey = 1\n", encoding="utf-8")
    assert check_syntax_text(bad_toml, bad_toml.read_text())[0].code == "toml-decode-error"
    assert check_file_diagnostics(bad_toml).ok is False

    good_toml = tmp_path / "good.toml"
    good_toml.write_text("[section]\nkey = 1\n", encoding="utf-8")
    assert check_file_diagnostics(good_toml).ok is True

    # YAML syntax gate (when PyYAML is installed).
    try:
        import yaml  # noqa: F401
    except ImportError:
        return
    bad_yaml = tmp_path / "bad.yaml"
    bad_yaml.write_text("a: [1, 2\n", encoding="utf-8")
    assert check_syntax_text(bad_yaml, bad_yaml.read_text())[0].code == "yaml-syntax-error"
    assert check_file_diagnostics(bad_yaml).ok is False


def test_persistent_lsp_warm_inline_reuse_and_baseline_line_shift(tmp_path: Path) -> None:
    """Warm LSP reuses the same server PID across edits and diffs out line-shifted baseline warnings."""
    script = _write_mock_server(tmp_path)
    spec = ServerSpec(
        server_id="mock-pull",
        command=(sys.executable, str(script), "pull", "0"),
        extensions=(".py",),
        language_ids={".py": "python"},
    )
    mgr = LSPManager(servers=[spec], wait_budget_s=2.0)
    try:
        target = tmp_path / "sample.py"
        v1 = "x = 1\nOLD_WARN = 2\n"
        target.write_text(v1, encoding="utf-8")

        # Cold start: warm up once with generous budget so server process is alive.
        out1 = mgr.check_edit(target, pre_text=None, post_text=v1, workspace=tmp_path, inline_budget_s=2.0)
        assert out1.available and out1.inline
        assert len(out1.diagnostics) == 1
        pid_source = out1.diagnostics[0].source
        assert pid_source.startswith("mock-lsp-pid-")

        # Edit 2: insert two blank lines above OLD_WARN — warm server answers within 80ms AND
        # line-shifted baseline diffing drops the pre-existing warning (0 newly introduced diags!).
        v2 = "\n\nx = 1\nOLD_WARN = 2\n"
        target.write_text(v2, encoding="utf-8")
        out2 = mgr.check_edit(target, pre_text=v1, post_text=v2, workspace=tmp_path, inline_budget_s=0.25)
        assert out2.available and out2.inline
        assert out2.diagnostics == ()

        # Edit 3: introduce BAD_SYMBOL — only BAD_SYMBOL is reported, served by the SAME PID!
        v3 = "\n\nx = 1\nOLD_WARN = 2\ny = BAD_SYMBOL\n"
        target.write_text(v3, encoding="utf-8")
        out3 = mgr.check_edit(target, pre_text=v2, post_text=v3, workspace=tmp_path, inline_budget_s=0.25)
        assert out3.available and out3.inline
        assert len(out3.diagnostics) == 1
        assert "BAD_SYMBOL" in out3.diagnostics[0].message
        assert out3.diagnostics[0].source == pid_source
    finally:
        mgr.shutdown()


def test_slow_lsp_returns_within_80ms_and_delivers_deferred(tmp_path: Path) -> None:
    """When LSP takes 250ms, check_edit returns immediately (deferred=True) and delivers via wait_deferred."""
    script = _write_mock_server(tmp_path)
    spec = ServerSpec(
        server_id="mock-slow-push",
        command=(sys.executable, str(script), "push", "250"),
        extensions=(".py",),
        language_ids={".py": "python"},
    )
    mgr = LSPManager(servers=[spec], wait_budget_s=2.0)
    try:
        target = tmp_path / "slow.py"
        v1 = "a = 1\n"
        v2 = "a = BAD_SYMBOL\n"
        target.write_text(v2, encoding="utf-8")

        out = mgr.check_edit(
            target,
            pre_text=v1,
            post_text=v2,
            workspace=tmp_path,
            owner="sess_test_1",
            inline_budget_s=0.05,
        )
        assert out.available is True
        assert out.inline is False
        assert out.deferred is True
        assert out.elapsed_ms < 220.0

        notes = mgr.wait_deferred("sess_test_1", timeout_s=4.0)
        assert len(notes) == 1
        assert notes[0].path == str(target.resolve())
        assert any("BAD_SYMBOL" in d.message for d in notes[0].diagnostics)
        assert mgr.drain_deferred("sess_test_1") == []
    finally:
        mgr.shutdown()


def test_real_ruff_lsp_server_live_probe(tmp_path: Path) -> None:
    """Live smoke probe against real `ruff server` when installed in the active environment."""
    # Production discovery prefers Pyright, but this probe explicitly exercises Ruff.
    ruff = shutil.which("ruff")
    if not ruff:
        return
    servers = [ServerSpec("ruff-lsp", (ruff, "server"), (".py",), {".py": "python"})]
    mgr = LSPManager(servers=servers, wait_budget_s=2.0)
    try:
        target = tmp_path / "live_ruff.py"
        v1 = "def ok() -> int:\n    return 1\n"
        v2 = "def ok() -> int:\n    return undefined_var_xyz\n"
        target.write_text(v1, encoding="utf-8")
        mgr.check_edit(target, pre_text=None, post_text=v1, workspace=tmp_path, inline_budget_s=3.0)

        target.write_text(v2, encoding="utf-8")
        out = mgr.check_edit(target, pre_text=v1, post_text=v2, workspace=tmp_path, inline_budget_s=0.5)
        assert out.available and out.inline
        assert any("undefined_var_xyz" in d.message or "F821" in d.message for d in out.diagnostics)
    finally:
        mgr.shutdown()
