"""Source-install recovery checks. Never use the owner's venv, Gateway or model."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import doctor

ROOT = Path(__file__).resolve().parents[2]
posix = pytest.mark.skipif(sys.platform == "win32", reason="POSIX installer")


@pytest.fixture
def isolated_tools(tmp_path):
    tools = tmp_path / "bin"
    tools.mkdir()
    for name in ("bash", "dirname", "mktemp", "mkdir", "rm"):
        (tools / name).symlink_to(shutil.which(name))
    return {
        "HOME": str(tmp_path),
        "PATH": str(tools),
        "TMPDIR": str(tmp_path),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PIP_NO_INDEX": "1",
    }


def install(env, *args):
    return subprocess.run(
        ["./install.sh", "--profile", "full", *args],
        check=False,
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=25,
    )


@posix
def test_missing_python_has_recovery_before_reading_manifest(isolated_tools):
    missing = install(isolated_tools, "--dry-run")
    assert missing.returncode != 0
    assert (
        "3.11 or 3.12" in missing.stderr and "JAEGER_BOOTSTRAP_PYTHON" in missing.stderr
    )
    retry = install(
        {**isolated_tools, "JAEGER_BOOTSTRAP_PYTHON": sys.executable}, "--dry-run"
    )
    assert retry.returncode == 0 and "jaeger-gateway" in retry.stdout


@posix
def test_missing_npm_does_not_create_partial_venv(tmp_path, isolated_tools):
    env = {**isolated_tools, "JAEGER_BOOTSTRAP_PYTHON": sys.executable}
    for command in (["./install.sh"], [sys.executable, "-B", "scripts/setup.py"]):
        failed = subprocess.run(
            [*command, "--profile", "full"],
            check=False,
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=25,
        )
        assert failed.returncode != 0
        assert "npm" in failed.stderr and "--skip-ui" in failed.stderr
        assert not (tmp_path / ".jaeger").exists()


@posix
def test_retry_after_interrupted_venv_and_build(tmp_path, isolated_tools):
    # Simulate package and build commands only. Run real shell selection, the Python
    # manifest, install control flow and retry in the same home with preserved state.
    venv = tmp_path / ".jaeger/venv/bin"
    venv.mkdir(parents=True)
    (tmp_path / ".jaeger/identity.json").write_text("{}")
    (tmp_path / "bin/npm").symlink_to(sys.executable)
    py = venv / "python"
    py.write_text(
        """#!/bin/bash
case "$*" in
  '-m pip --version') test -f "$HOME/pip-ready" ;;
  '-m ensurepip --upgrade') echo repaired > "$HOME/pip-ready" ;;
  '-m pip install '*) test -f "$HOME/pip-ready" ;;
  *install-packages.py*) exit 0 ;;
  *build-webui.py*) echo "$*" > "$HOME/build-args"; test -f "$HOME/allow-build" || exit 130 ;;
  *doctor.py*|*ensure_starter_skills*) exit 0 ;;
  *) exec "$REAL_PYTHON" "$@" ;;
esac
"""
    )
    py.chmod(0o755)
    env = {**isolated_tools, "REAL_PYTHON": sys.executable}
    interrupted = install(env)
    assert interrupted.returncode == 130
    assert "retry" in interrupted.stderr.lower()
    assert (tmp_path / "pip-ready").is_file()
    (tmp_path / "allow-build").touch()
    retry = install(env)
    assert retry.returncode == 0, retry.stderr
    assert "--cache-only" in (tmp_path / "build-args").read_text().split()
    assert (tmp_path / ".jaeger/identity.json").read_text() == "{}"


def test_foreign_listener_and_missing_model_have_distinct_recovery(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.setenv("JAEGER_UI_CACHE", str(tmp_path))
    monkeypatch.delenv("JAEGER_UI_DIST", raising=False)
    monkeypatch.setenv("JAEGER_GATEWAY_PORT", "52777")
    monkeypatch.setattr(doctor, "REQUIRED_MODULES", ())
    monkeypatch.setattr(doctor, "OPTIONAL_MODULES", ())
    calls = []
    health = {"ok": True, "service": "other", "checks": {"ollama": {"ok": False}}}

    def probe(port, path):
        calls.append((port, path))
        return {"ok": True, "data": health if path == "/health" else {}}

    monkeypatch.setattr(doctor, "_probe_http", probe)
    monkeypatch.setattr(doctor, "mac_toolchain_recovery", lambda: "")

    def report():
        doctor.run_doctor(json_output=True)
        return json.loads(capsys.readouterr().out)

    occupied = report()
    assert not occupied["gateway_live"]
    assert "JAEGER_GATEWAY_PORT" in occupied["recovery"]["gateway"]
    assert "model" not in occupied["recovery"]
    assert calls == [(52777, "/health")]
    health.update(service="jaeger-gateway", pid=17, checks={"ollama": {"ok": False}})
    offline = report()
    assert offline["gateway_live"] and "gateway" not in offline["recovery"]
    assert "ollama serve" in offline["recovery"]["model"]
    health["checks"]["ollama"]["ok"] = True
    assert "model" not in report()["recovery"]


def test_missing_apple_tools_keeps_webui_available(monkeypatch):
    monkeypatch.setattr(doctor.sys, "platform", "darwin")
    monkeypatch.setattr(doctor.shutil, "which", lambda name: None)
    assert "xcode-select --install" in doctor.mac_toolchain_recovery()
    monkeypatch.setattr(doctor.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(
        doctor.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a, 0)
    )
    assert not doctor.mac_toolchain_recovery()


def test_native_launcher_missing_npm_has_nonrecursive_recovery(tmp_path, monkeypatch, capsys):
    from jaeger_ai import macos_app

    monkeypatch.setattr(macos_app.sys, "platform", "darwin")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(macos_app, "installed_webui", lambda: None)
    monkeypatch.setattr(macos_app.shutil, "which", lambda name: None)
    assert macos_app.launch("http://127.0.0.1:52777") == 1
    error = capsys.readouterr().err
    assert "https://nodejs.org" in error and "./jaeger app" in error


def test_portable_upgrade_refuses_an_existing_non_venv_python(tmp_path):
    wheelhouse = tmp_path / "wheelhouse"
    wheelhouse.mkdir()
    (wheelhouse / "jaeger_ai-0.0.8-py3-none-any.whl").touch()
    script = tmp_path / "install-core.py"
    shutil.copyfile(ROOT / "scripts" / "install-core.py", script)
    target = tmp_path / "other"
    python = target / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    python.parent.mkdir(parents=True)
    python.write_bytes(b"unrelated interpreter")
    result = subprocess.run(
        [sys.executable, "-B", str(script), "--venv", str(target)],
        cwd=tmp_path, capture_output=True, text=True, timeout=10, check=False,
    )
    assert result.returncode == 2 and "virtual environment" in result.stderr
    assert python.read_bytes() == b"unrelated interpreter"
