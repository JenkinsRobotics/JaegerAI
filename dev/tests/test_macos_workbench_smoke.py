"""Failure cases for the Mac launch proof. No window, installer or model is needed."""

import json
import plistlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from dev.scripts import check_macos_workbench as smoke


def test_bundle_version_tracks_package_and_invalidates_cached_build(
    tmp_path, monkeypatch
):
    import jaeger_ai
    from jaeger_ai import macos_app
    from jaeger_ai.macos_app import MACOS_APP_VERSION

    compiled = []

    def build(command, **kwargs):
        if command[0] == "xcrun":
            compiled.append(command)
            Path(command[-1]).touch()

    monkeypatch.setattr(macos_app.subprocess, "run", build)
    url = "http://127.0.0.1:52777"
    apps = []
    for version in ("0.0.8", "0.0.9"):
        monkeypatch.setattr(jaeger_ai, "__version__", version)
        app = macos_app.build_app(url, tmp_path)
        info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
        # 0.0.9-dev stamps the bundle with MACOS_APP_VERSION; __version__ stays 0.0.8 until 0.0.9 is cut.
        assert info["CFBundleShortVersionString"] == MACOS_APP_VERSION
        assert app == macos_app.build_app(url, tmp_path)
        apps.append(app)
    # The bundle version is the fixed MACOS_APP_VERSION stamp, so changing __version__ reuses the cached build.
    assert len(compiled) == 1
    assert apps[0] == apps[-1]
    assert list(tmp_path.glob("*/JaegerAI.app")) == [apps[-1]]
    assert apps[0].exists()


def test_preflight_rejects_mislabeled_bundle(tmp_path, monkeypatch):
    env = smoke.environment(tmp_path, 52777, 52888)
    url = "http://127.0.0.1:52777"
    app = Path(env["HOME"]) / ".cache/jaeger/macos/test/JaegerAI.app/Contents"
    app.mkdir(parents=True)
    info = {
        "JaegerGatewayURL": url,
        "CFBundleIconFile": "AppIcon",
        "LSUIElement": False,
        "CFBundleShortVersionString": "9.9.9",
    }
    (app / "Info.plist").write_bytes(plistlib.dumps(info))
    monkeypatch.setattr(smoke.subprocess, "run", lambda *a, **kw: None)
    monkeypatch.setattr(smoke.subprocess, "check_output", lambda *a, **kw: "0.0.8\n")
    with pytest.raises(RuntimeError, match="version"):
        smoke.verify_native(env, url, False)


def test_isolation_drops_local_overrides(tmp_path, monkeypatch):
    for name in ("PYTHONPATH", "JAEGER_UI_DIST", "JAEGER_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.setenv(name, "ambient")
    env = smoke.environment(tmp_path, 52777, 52888)
    assert "ambient" not in env.values()
    for name in (
        "HOME",
        "JAEGER_VENV",
        "JAEGER_UI_CACHE",
        "JAEGER_STATE_DIR",
        "JAEGER_WORKSPACE",
    ):
        assert Path(env[name]).is_relative_to(tmp_path)
    assert env["JAEGER_GATEWAY_HOST"] == "127.0.0.1"
    assert env["OLLAMA_HOST"] == "http://127.0.0.1:52888"
    assert env["OMLX_BASE_URL"] == env["OLLAMA_HOST"]


def test_does_not_attach_to_an_existing_gateway(tmp_path):
    env = smoke.environment(tmp_path, 52777, 52888)
    health = {
        "ok": True,
        "pid": 1234,
        "profile": "full",
        "workspace": env["JAEGER_WORKSPACE"],
        "state_dir": env["JAEGER_STATE_DIR"],
        "checks": {"webui": {"ok": True}},
    }
    smoke.verify_owner(health, 1234, env)
    for key, value in (
        ("pid", 4321),
        ("state_dir", "/"),
        ("workspace", "/"),
        ("profile", "core"),
        ("ok", False),
        ("checks", {"webui": {"ok": False}}),
    ):
        with pytest.raises(RuntimeError):
            smoke.verify_owner({**health, key: value}, 1234, env)


def test_waits_for_cold_diagnostics_only_with_owned_pid(tmp_path, monkeypatch):
    env = smoke.environment(tmp_path, 52777, 52888)
    proc = SimpleNamespace(pid=1234, poll=lambda: None)
    cold = {"pid": 1234, "degraded_probe": True, "ok": True}
    ready = {
        "pid": 1234,
        "profile": "full",
        "ok": True,
        "workspace": env["JAEGER_WORKSPACE"],
        "state_dir": env["JAEGER_STATE_DIR"],
        "checks": {"webui": {"ok": True}},
    }
    replies = iter([cold, ready, {**cold, "pid": 4321}])
    monkeypatch.setattr(smoke, "get", lambda port, path: json.dumps(next(replies)))
    monkeypatch.setattr(smoke.time, "sleep", lambda seconds: None)
    smoke.wait_for_gateway(proc, env)
    with pytest.raises(RuntimeError, match="pid"):
        smoke.wait_for_gateway(proc, env)


def test_retry_cold_gateway_disconnect_and_timeout_without_accepting_a_foreign_pid(tmp_path, monkeypatch):
    env = smoke.environment(tmp_path, 52777, 52888)
    proc = SimpleNamespace(pid=1234, poll=lambda: None)
    responses = iter([ConnectionResetError(), TimeoutError(), {"pid": 9999, "degraded_probe": True}])

    def fetch(port, path):
        reply = next(responses)
        if isinstance(reply, Exception):
            raise reply
        return json.dumps(reply)

    monkeypatch.setattr(smoke, "get", fetch)
    monkeypatch.setattr(smoke.time, "sleep", lambda seconds: None)
    with pytest.raises(RuntimeError, match="pid"):
        smoke.wait_for_gateway(proc, env)


def test_requires_installed_js_bytes_even_when_html_matches(tmp_path, monkeypatch):
    dist = tmp_path / ("web-" + "a" * 32) / "dist"
    (dist / "assets").mkdir(parents=True)
    (tmp_path / "current").write_text(dist.parent.name)
    html = b'<script type="module" crossorigin src="./assets/index-123.js"></script>'
    (dist / "index.html").write_bytes(html)
    (dist / "assets/index-123.js").write_bytes(b"test")
    notices = b"2025 Nous Research 2026 Nous Research JetBrains Mono Mona Sans Oswald"
    (dist / "THIRD-PARTY-NOTICES.txt").write_bytes(notices)
    responses = {
        "/": html,
        "/assets/index-123.js": b"test",
        "/THIRD-PARTY-NOTICES.txt": notices,
    }
    monkeypatch.setattr(smoke, "get", lambda port, path: responses[path])
    assert smoke.verify_assets(tmp_path, 52777)
    responses["/THIRD-PARTY-NOTICES.txt"] = html
    with pytest.raises(RuntimeError, match="notices"):
        smoke.verify_assets(tmp_path, 52777)
    responses["/THIRD-PARTY-NOTICES.txt"] = notices
    responses["/assets/index-123.js"] = html  # SPA fallback also returns HTTP 200
    with pytest.raises(RuntimeError, match="index-123.js"):
        smoke.verify_assets(tmp_path, 52777)


def test_native_proof_requires_both_log_events_from_the_exact_app_and_origin(tmp_path):
    binary = tmp_path / "JaegerAI"
    base = "http://127.0.0.1:52777"
    menu = {
        "processID": 7,
        "processImagePath": str(binary),
        "eventMessage": "JaegerAI menu bar item installed",
    }
    loaded = {**menu, "eventMessage": "Gateway page loaded at " + base}

    def proof(*events):
        lines = "\n".join(map(json.dumps, events))
        return smoke.startup_seen(lines, binary, 7, base)

    assert proof(menu, loaded)
    assert not proof(menu)
    assert not proof(loaded)
    assert not proof(menu, {**loaded, "processID": 8})
    assert not proof({**menu, "processImagePath": "/other/JaegerAI"}, loaded)
    assert not proof(
        menu,
        {**loaded, "eventMessage": "Gateway page loaded at http://127.0.0.1:52778"},
    )


def test_cannot_launch_on_developer_desktop(monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("RUNNER_ENVIRONMENT", "self-hosted")
    with pytest.raises(SystemExit, match="GitHub-hosted"):
        smoke.main(["--launch"])


def test_browser_uses_the_verified_install_in_its_lifetime(tmp_path, monkeypatch):
    env = smoke.environment(tmp_path, 52777, 52888)
    calls = []
    monkeypatch.setattr(
        smoke.subprocess, "run", lambda argv, **opts: calls.append((argv, opts))
    )
    smoke.verify_browser(env)
    [(argv, opts)] = calls
    assert Path(argv[2]).name == "check_workbench_chat.py"
    assert argv[3:] == [
        "--switching",
        "--venv",
        env["JAEGER_VENV"],
        "--cache",
        env["JAEGER_UI_CACHE"],
    ]
    assert opts["check"] and opts["timeout"] == 300


def test_control_checks_use_isolated_clients_and_installed_mcp(tmp_path, monkeypatch):
    env = smoke.environment(tmp_path, 52777, 52888)
    calls = []
    monkeypatch.setattr(
        smoke.subprocess, "run", lambda argv, **opts: calls.append((argv, opts))
    )
    smoke.verify_controls(env)
    menu, awake, workers, extensions = [argv for argv, _ in calls]
    assert Path(menu[2]).name == "check_installed_menu.py"
    assert Path(awake[2]).name == "check_installed_awake.py"
    assert Path(workers[2]).name == "check_workbench_chat.py"
    assert "--workers" in workers
    for action in (menu, awake, workers):
        assert action[-4:] == [
            "--venv",
            env["JAEGER_VENV"],
            "--cache",
            env["JAEGER_UI_CACHE"],
        ]
    assert extensions[:3] == [str(Path(env["JAEGER_VENV"]) / "bin/python"), "-I", "-B"]
    assert Path(extensions[-1]).name == "check_workbench_extensions.py"
    assert all(opts["check"] and opts["timeout"] == 300 for _, opts in calls)
