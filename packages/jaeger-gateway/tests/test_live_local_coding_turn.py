"""Live end-to-end: an offline agent turn on a local Ollama model edits files and runs tests.

Drives the real Gateway turn path (offline scope, offline tool registry, client tool gate,
client-selected local model) against a real local model. Skipped unless
JAEGER_LIVE_LOCAL_MODEL names an installed Ollama model, e.g. qwen3:14b.

Regression for JRAEF A1 pilot 1 (team-e10628): local_model_required on a cloud default,
then eight unnamed tool_call errors on qwen3:14b with no file ever written.
"""

import json
import os
import subprocess
import sys
import urllib.request

import pytest

MODEL = os.environ.get("JAEGER_LIVE_LOCAL_MODEL", "").strip()


def _installed(model):
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=3) as r:
            return model in {m["name"] for m in json.load(r)["models"]}
    except OSError:
        return False


pytestmark = [
    pytest.mark.skipif(not MODEL, reason="set JAEGER_LIVE_LOCAL_MODEL to run against a local model"),
    pytest.mark.skipif(sys.platform != "darwin", reason="offline shell uses Seatbelt"),
]

BUGGY = '''def clamp(value, low, high):
    """Return value limited to the inclusive range [low, high]."""
    if value < low:
        return high
    if value > high:
        return low
    return value
'''

TESTS = '''import unittest

from clamp import clamp


class ClampTests(unittest.TestCase):
    def test_inside(self):
        self.assertEqual(clamp(5, 0, 10), 5)

    def test_below(self):
        self.assertEqual(clamp(-3, 0, 10), 0)

    def test_above(self):
        self.assertEqual(clamp(42, 0, 10), 10)


if __name__ == "__main__":
    unittest.main()
'''

PROMPT = (
    "Work offline; the code must make no network calls. In this project, clamp.py has a bug and "
    "test_clamp.py fails. Steps: 1) run python3 -m unittest -v to see the failure, 2) fix clamp.py, "
    "3) create test_edges.py with a unittest test that clamp(0, 0, 10) == 0 and clamp(10, 0, 10) == 10, "
    "4) run python3 -m unittest -v again and report the result. Work only in this project directory."
)


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    from jaeger_gateway import ModularGatewayRuntime

    if not _installed(MODEL):
        pytest.skip(f"{MODEL} is not installed in the local Ollama")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", "1")
    monkeypatch.setenv("JAEGER_DISABLE_INTEGRATIONS", "1")
    monkeypatch.setenv("JAEGER_APPROVAL_TIMEOUT_S", "1")
    monkeypatch.setenv("JAEGER_AUTONOMY_MODE", "full_access")
    monkeypatch.setenv("JAEGER_AUTO_RECOVERY_CYCLES", "0")
    monkeypatch.setenv("JAEGER_OLLAMA_TIMEOUT_S", "300")
    root = tmp_path / "root"
    (root / "project").mkdir(parents=True)
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=root)
    try:
        yield rt
    finally:
        rt.close()


def test_local_model_fixes_code_and_runs_tests(runtime):
    project = runtime.workspace / "project"
    (project / "clamp.py").write_text(BUGGY)
    (project / "test_clamp.py").write_text(TESTS)
    sid = runtime.store.create_session(workspace=str(project))["session_id"]
    _, future = runtime.coordinator.submit(sid, PROMPT, client_controls={"model": MODEL})
    result = future.result(timeout=1500)
    calls = result.get("tool_calls") or []
    print(json.dumps({"verdict": result.get("verdict"), "steps": result.get("steps"),
                      "calls": [(c.get("tool"), c.get("ok")) for c in calls]}, indent=1))
    assert result.get("error_code") != "local_model_required"
    assert not any("Missing required" in str(c) for c in calls)
    assert (project / "clamp.py").read_text() != BUGGY
    assert (project / "test_edges.py").exists()
    ran_tests = [c for c in calls if c.get("tool") in ("shell", "execute_code", "pty_start", "tool_call")
                 and "unittest" in json.dumps(c.get("arguments"))]
    assert ran_tests, "the agent never ran the tests"
    check = subprocess.run([sys.executable, "-m", "unittest", "-v"], cwd=project, capture_output=True, text=True, timeout=120)
    print(check.stderr[-2000:])
    assert check.returncode == 0
    assert "test_edges" in check.stderr
