"""Keep the portable release probe independent of the developer machine."""

import sys

import pytest

from dev.tests import check_portable_core as smoke


def test_runtime_uses_only_the_disposable_home_and_providers(monkeypatch, tmp_path):
    for name in ("JAEGER_GATEWAY_TOKEN", "JAEGER_MODEL", "OMLX_BASE_URL", "OLLAMA_HOST",
                 "OPENAI_API_KEY", "PYTHONPATH", "HTTP_PROXY", "JAEGER_VENV", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(name, "DO-NOT-INHERIT")
    env = smoke.runtime_environment(tmp_path, 4567)
    assert "DO-NOT-INHERIT" not in env.values()
    assert env["HOME"] == env["USERPROFILE"] == str(tmp_path)
    assert env["OMLX_BASE_URL"] == env["OLLAMA_HOST"] == "http://127.0.0.1:4567"
    assert env["JAEGER_STATE_DIR"] == str(tmp_path / "state")
    assert env["JAEGER_GATEWAY_OLLAMA_MODEL"] == "portable-test"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows venv uses a launcher")
def test_explicit_python_keeps_the_virtual_environment_symlink(monkeypatch, tmp_path):
    python = tmp_path / "env/bin/python"
    python.parent.mkdir(parents=True)
    python.symlink_to(sys.executable)
    monkeypatch.chdir(tmp_path)
    calls = []
    monkeypatch.setattr(smoke, "check", lambda bundle, exe: calls.append((bundle, exe)))
    smoke.main(["core.zip", "--python", "env/bin/python"])
    assert calls == [(tmp_path / "core.zip", python)]


def test_smoke_requests_cannot_follow_a_nonlocal_url():
    with pytest.raises(ValueError, match="loopback"):
        smoke.request("file:///nonexistent/probe/health")
