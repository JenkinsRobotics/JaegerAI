from __future__ import annotations

from pathlib import Path
import subprocess

from jaeger_macos import home as apple_home


def test_run_shortcut_blocks_security_sensitive_names_without_approval(monkeypatch) -> None:
    monkeypatch.setattr(apple_home, "_is_macos", lambda: True)
    monkeypatch.setattr(apple_home.shutil, "which", lambda name: "/usr/bin/shortcuts" if name == "shortcuts" else None)

    res = apple_home.run_shortcut("Unlock Front Door")
    assert res["ok"] is False
    assert res["approval_required"] is True


def test_run_homeclaw_cli_blocks_destructive_and_lock_actions_without_approval(monkeypatch) -> None:
    monkeypatch.setattr(apple_home, "_is_macos", lambda: True)
    monkeypatch.setattr(apple_home, "find_homeclaw_cli", lambda _app=None: "/usr/local/bin/homeclaw-cli")

    res_del = apple_home.run_homeclaw_cli(["manage", "remove_room", "Garage"])
    assert res_del["ok"] is False
    assert res_del["approval_required"] is True

    res_lock = apple_home.run_homeclaw_cli(["set", "Front Door Lock", "unlocked"])
    assert res_lock["ok"] is False
    assert res_lock["approval_required"] is True


def test_home_bridge_status_detects_stdio_and_shortcuts(monkeypatch, tmp_path: Path) -> None:
    fake_app = tmp_path / "HomeClaw.app"
    mcp_js = fake_app / "Contents/Resources/mcp-server.js"
    mcp_js.parent.mkdir(parents=True)
    mcp_js.write_text("// stub", encoding="utf-8")

    monkeypatch.setattr(apple_home, "_is_macos", lambda: True)
    monkeypatch.setattr(apple_home, "find_homeclaw_app", lambda: fake_app)
    monkeypatch.setattr(apple_home, "is_homeclaw_running", lambda: True)
    monkeypatch.setattr(apple_home, "probe_homeclaw_http_mcp", lambda: False)
    monkeypatch.setattr(apple_home, "list_shortcuts", lambda timeout_s=4.0: {"ok": True, "shortcuts": ["Start The Vacuum"]})
    monkeypatch.setattr(apple_home.shutil, "which", lambda name: "/usr/local/bin/node" if name == "node" else None)

    st = apple_home.home_bridge_status()
    assert st["ok"] is True
    assert st["homeclaw_installed"] is True
    assert st["homeclaw_running"] is True
    assert st["homeclaw_mcp_script"] == str(mcp_js)
    assert st["recommended_transport"] == "stdio"
    assert st["shortcuts_available"] is True
    assert st["shortcuts_count"] == 1


def test_homeclaw_mcp_preset_supports_stdio_and_streamable_http() -> None:
    from jaeger_mcp import build_preset_config, list_mcp_presets

    ids = {p["preset_id"] for p in list_mcp_presets()}
    assert "homeclaw" in ids

    stdio_cfg = build_preset_config("homeclaw")
    assert stdio_cfg.transport == "stdio"
    assert stdio_cfg.command == "node"
    assert stdio_cfg.args == ("/Applications/HomeClaw.app/Contents/Resources/mcp-server.js",)

    http_cfg = build_preset_config("homeclaw", transport="streamable_http", url="http://127.0.0.1:9090/mcp")
    assert http_cfg.transport == "streamable_http"
    assert http_cfg.url == "http://127.0.0.1:9090/mcp"


def test_run_shortcut_executes_safe_shortcut(monkeypatch) -> None:
    monkeypatch.setattr(apple_home, "_is_macos", lambda: True)
    monkeypatch.setattr(apple_home.shutil, "which", lambda name: "/usr/bin/shortcuts" if name == "shortcuts" else None)
    calls: list[list[str]] = []

    def fake_run(cmd, **_kw):
        calls.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout="started", stderr="")

    monkeypatch.setattr(apple_home.subprocess, "run", fake_run)
    res = apple_home.run_shortcut("Start The Vacuum")
    assert res["ok"] is True
    assert res["output"] == "started"
    assert calls == [["/usr/bin/shortcuts", "run", "Start The Vacuum"]]
