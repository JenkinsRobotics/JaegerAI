"""Phase 6D tests: 1-shot pre-finish self-critique gate and live headless browser_verify_local."""

from __future__ import annotations

import http.server
import socketserver
import threading
from pathlib import Path

import pytest
from jaeger_loop import TaskConvergenceController
from jaeger_tools import validate_local_verify_target, verify_local_page


def test_self_critique_gate_skips_single_file_and_fires_once_on_multifile(tmp_path: Path) -> None:
    # 0 edits -> no critic nudge
    c0 = TaskConvergenceController("Answer a question", workspace=tmp_path)
    assert c0.maybe_finish_nudge(has_verify_tool=True, verify_edits=True) is None

    # 1 edited code file + passing test -> no critic nudge (zero friction on simple fixes)
    c1 = TaskConvergenceController("Fix bug in app.py", workspace=tmp_path)
    c1.record_tool_result("edit_file", {"path": "app.py"}, ok=True)
    c1.record_tool_result("shell", {"command": "pytest test_app.py"}, ok=True, returncode=0)
    assert c1.maybe_finish_nudge(has_verify_tool=True, verify_edits=True) is None

    # >= 2 edited code files + passing test -> fires PRE-FINISH CRITIQUE exactly ONCE
    c2 = TaskConvergenceController("Build feature across app.py and cli.py", workspace=tmp_path)
    c2.record_tool_result("edit_file", {"path": "app.py"}, ok=True)
    c2.record_tool_result("edit_file", {"path": "cli.py"}, ok=True)
    c2.record_tool_result("shell", {"command": "pytest"}, ok=True, returncode=0)
    first = c2.maybe_finish_nudge(has_verify_tool=True, verify_edits=True)
    assert first is not None and "PRE-FINISH CRITIQUE" in first
    # Bounded 1-shot: second call returns None
    assert c2.maybe_finish_nudge(has_verify_tool=True, verify_edits=True) is None


def test_self_critique_gate_prompts_browser_verify_on_unverified_ui_edit(tmp_path: Path) -> None:
    c = TaskConvergenceController("Fix layout in index.html", workspace=tmp_path)
    c.record_tool_result("write_file", {"path": "index.html"}, ok=True)
    # Without browser_verify_local registered, no UI nudge fires
    assert c.maybe_finish_nudge(has_verify_tool=True, verify_edits=True, has_browser_verify=False) is None

    # With browser_verify_local available, UI critic nudge fires once
    nudge = c.maybe_finish_nudge(has_verify_tool=True, verify_edits=True, has_browser_verify=True)
    assert nudge is not None and "browser_verify_local" in nudge
    assert c.maybe_finish_nudge(has_verify_tool=True, verify_edits=True, has_browser_verify=True) is None

    # If browser_verify_local already ran cleanly after the UI edit, no UI nudge fires
    c_clean = TaskConvergenceController("Fix layout in index.html", workspace=tmp_path)
    c_clean.record_tool_result("write_file", {"path": "index.html"}, ok=True)
    c_clean.record_tool_result("browser_verify_local", {"url": "index.html"}, ok=True)
    assert c_clean.maybe_finish_nudge(has_verify_tool=True, verify_edits=True, has_browser_verify=True) is None


def test_browser_verify_local_fail_closed_url_validation(tmp_path: Path) -> None:
    html = tmp_path / "index.html"
    html.write_text("<h1>Hello</h1>", encoding="utf-8")

    # Allowed targets
    assert validate_local_verify_target("http://127.0.0.1:8790/", tmp_path) == "http://127.0.0.1:8790/"
    assert validate_local_verify_target("http://localhost:3000/app", tmp_path) == "http://localhost:3000/app"
    assert validate_local_verify_target("index.html", tmp_path).startswith("file://")

    # Blocked targets (fail-closed)
    for bad in (
        "https://example.com/",
        "http://169.254.169.254/latest/meta-data/",
        "http://192.168.1.1/",
        "http://user:pass@127.0.0.1:8080/",
        "javascript:alert(1)",
        "data:text/html,<h1>x</h1>",
        "file:///etc/hosts",
        "../outside.html",
    ):
        with pytest.raises(ValueError):
            validate_local_verify_target(bad, tmp_path)


def test_browser_verify_local_detects_live_js_error_and_mobile_overflow(tmp_path: Path) -> None:
    pytest.importorskip("playwright.sync_api")
    broken_html = tmp_path / "broken.html"
    broken_html.write_text(
        "<!doctype html><html><head><title>Broken Demo</title>"
        "<style>body{margin:0}.wide{width:900px;height:40px;background:#333}</style></head>"
        "<body><div class='wide'>Overflow box</div>"
        "<script>console.error('synthetic console failure'); missingFnCall();</script>"
        "</body></html>",
        encoding="utf-8",
    )
    clean_html = tmp_path / "clean.html"
    clean_html.write_text(
        "<!doctype html><html><head><title>Clean Demo</title>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<style>body{margin:0;max-width:100vw;overflow-x:hidden}</style></head>"
        "<body><main><h1>Dashboard Ready</h1><button>Launch</button></main></body></html>",
        encoding="utf-8",
    )

    class _QuietHandler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(tmp_path), **kwargs)

        def log_message(self, format, *args):
            return

    server = socketserver.TCPServer(("127.0.0.1", 0), _QuietHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        bad_res = verify_local_page(
            f"http://127.0.0.1:{port}/broken.html",
            workspace=tmp_path,
            viewports=["desktop", "mobile"],
            wait_ms=150,
            timeout_s=20.0,
        )
        assert bad_res["ok"] is False
        defects_joined = " | ".join(bad_res["defects"])
        assert "synthetic console failure" in defects_joined
        assert "missingFnCall" in defects_joined or "pageerror" in defects_joined
        assert "horizontal overflow" in defects_joined

        ok_res = verify_local_page(
            f"http://127.0.0.1:{port}/clean.html",
            workspace=tmp_path,
            viewports=["desktop", "mobile"],
            assert_text="Dashboard Ready",
            wait_ms=100,
            timeout_s=20.0,
        )
        assert ok_res["ok"] is True, ok_res
        assert ok_res["defect_count"] == 0
        assert ok_res["viewports"][0]["title"] == "Clean Demo"
        assert ok_res["viewports"][0]["interactive_elements_count"] == 1
    finally:
        server.shutdown()
        server.server_close()
