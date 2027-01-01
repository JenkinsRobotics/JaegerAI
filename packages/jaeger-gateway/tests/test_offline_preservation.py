"""Workspace instructions must survive file aliases, nested calls and subprocesses."""
import sys

import pytest
from jaeger_gateway.client_controls import ClientControls, ClientToolGate, offline_tools
from jaeger_gateway.runtime import ModularGatewayRuntime


@pytest.mark.parametrize("prompt", [
    "Fix the bug without changing tests or vendor code.",
    "Do not edit the tests. Correct the parser.",
    "Fix the production code without editing the tests.",
])
def test_preserve_existing_tests_during_offline_fixes(tmp_path, monkeypatch, prompt):
    monkeypatch.setenv("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", "1")
    monkeypatch.setenv("JAEGER_DISABLE_INTEGRATIONS", "1")
    monkeypatch.setenv("HOME", str(tmp_path))
    project = tmp_path / "project"
    project.mkdir()
    protected = project / "test_count.py"
    protected.write_text("assert True\n")
    (project / "alias").symlink_to(protected)
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=project)
    try:
        registry = offline_tools(rt, project, "offline", prompt=prompt)
        gate = ClientToolGate(ClientControls(), registry, offline="offline")
        assert gate.execute("read_file", {"path": protected.name}).ok
        assert not gate.execute("write_file", {"file_path": "alias", "content": ""}).ok
        assert not gate.execute("edit_file", {"path": protected.name, "target": "True", "replacement": "False"}).ok
        assert not gate.execute("apply_patch", {"path": protected.name, "patch": "bad"}).ok
        if sys.platform == "darwin":
            assert not gate.execute("shell", {"command": "echo replaced > test_count.py"}).ok
            assert not gate.execute("execute_code", {"code": "open('test_count.py','w').close()"}).ok
            assert gate.execute("shell", {"command": "python3 -m unittest discover"}).ok
        assert gate.execute("write_file", {"path": "lib.py", "content": "count = 1"}).ok
        assert protected.read_text() == "assert True\n"
        other = offline_tools(rt, project, "offline", prompt="Update the tests too.")
        assert other.execute("write_file", {"path": protected.name, "content": "assert 42\n"}).ok
    finally:
        rt.close()
