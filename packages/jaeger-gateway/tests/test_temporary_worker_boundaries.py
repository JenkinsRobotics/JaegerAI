"""Exercise the owner and the temporary worker against real sibling folders."""

import sys

import pytest
from jaeger_contracts import AutonomyMode, SandboxProfile
from jaeger_gateway import ModularGatewayRuntime
from jaeger_gateway.runtime_modules.subagent_loop_builder import build_subagent_loop
from jaeger_gateway.runtime_modules.tool_dispatcher import tools_for_workspace
from jaeger_tools.registry import bind_direct_owner_order


@pytest.fixture
def folders(tmp_path, monkeypatch):
    monkeypatch.setenv("JAEGER_AUTONOMY_MODE", "full_access")
    monkeypatch.setenv("JAEGER_DISABLE_INTEGRATIONS", "1")
    monkeypatch.setenv("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", "1")
    monkeypatch.setenv("JAEGER_CACHE_DIR", str(tmp_path / "cache"))
    root, project, sibling = (tmp_path / n for n in ("base", "selected", "other"))
    for folder in (root, project, sibling):
        folder.mkdir()
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=root)
    try:
        yield rt, project, sibling
    finally:
        rt.close()


def test_full_owner_uses_selected_folder_as_default_not_as_a_ceiling(folders):
    rt, project, sibling = folders
    owner = tools_for_workspace(rt, project)
    assert owner._autonomy_mode == AutonomyMode.FULL_ACCESS
    target = sibling / "note.txt"
    assert owner.execute("write_file", {"path": str(target), "content": "owner"}).ok
    assert target.read_text() == "owner"
    assert owner.execute("read_file", {"path": str(target)}).ok
    assert owner.execute("shell", {"cwd": str(sibling), "command": "pwd"}).ok


@pytest.mark.parametrize("autonomous", [False, True])
def test_temporary_worker_cannot_inherit_owner_order(folders, autonomous):
    rt, project, sibling = folders
    target = sibling / "note.txt"
    target.write_text("private")
    profile = SandboxProfile(workspace=project, allow_network=False, read_only_default=False)
    worker = build_subagent_loop(
        rt, child_id="tmp_worker", role="worker", effective_profile=profile, is_autonomous=autonomous,
    )._tools
    worker._approval_handler = lambda *_: True
    with bind_direct_owner_order(True):
        assert worker.execute("write_file", {"path": "own.txt", "content": "yes"}).ok
        assert not worker.execute("read_file", {"path": str(target)}).ok
        assert not worker.execute("write_file", {"path": str(target), "content": "wrong"}).ok
        assert not worker.execute("shell", {"cwd": str(sibling), "command": "pwd"}).ok
        assert not worker.execute("shell", {"command": "pwd", "unsandboxed": True}).ok
        if sys.platform == "darwin":
            assert not worker.execute("shell", {"command": "cat ../other/note.txt"}).ok
            assert worker.execute("shell", {"command": "cat own.txt"}).ok
    assert target.read_text() == "private"
    assert (project / "own.txt").read_text() == "yes"


def test_unrelated_temporary_workers_do_not_share_scratch(folders):
    rt, project, _ = folders
    profile = SandboxProfile(workspace=project, allow_network=False, read_only_default=False)
    roots = []
    for child_id in ("tmp_a", "tmp_b"):
        rt._subagent_meta[child_id] = {"implicit_role": True}
        worker = build_subagent_loop(
            rt, child_id=child_id, role="worker", effective_profile=profile, is_autonomous=False,
        )._tools
        roots.append(worker._extra_writable_roots[0])
    assert roots[0] != roots[1]
    private = roots[0] / "note.txt"
    private.write_text("first worker")
    assert not worker.execute("read_file", {"path": str(private)}).ok
