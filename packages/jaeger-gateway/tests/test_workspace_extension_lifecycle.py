"""End-to-end tests for modular Python workspace extension lifecycle.

Verifies that Jaeger can create, test, gate activation on owner approval,
operate callable tools, upgrade with automatic snapshotting, reject broken
upgrades without harming live state, disable (unbinding tools), and roll back
to a prior known-good version — all inside the user's workspace plugins
directory without modifying Jaeger AI core.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway import GatewayAuthPolicy, GatewayStore, create_gateway_app
from jaeger_gateway.plugin_runtime import PluginRuntime
from jaeger_gateway.tools import make_tool_registrar
from jaeger_gateway.tools.tools_workspace_extensions import (
    register_workspace_extension_tools,
)
from jaeger_gateway.workspace_extensions import (
    call_extension_tool,
    list_extension_tools,
    list_snapshots,
    rollback_extension,
    scaffold_extension,
    upgrade_extension,
)
from jaeger_gateway.workspace_extensions import (
    test_extension as run_extension_tests,
)
from jaeger_tools import ToolRegistry

V1_SOURCE = '''"""Exercise coaching starter workspace extension v0.1.0."""

def register(ctx):
    ctx.register_tool(
        "coach_cue",
        _coach_cue,
        description="Return a form cue for an exercise.",
        parameters={"type": "object", "properties": {"exercise": {"type": "string"}}},
        read_only=True,
    )

def _coach_cue(args):
    ex = str((args or {}).get("exercise") or "squat").strip().lower()
    return {"version": "0.1.0", "exercise": ex, "cue": f"Keep a neutral spine during {ex}."}

def teardown():
    pass
'''

V1_TEST = '''import importlib.util
from pathlib import Path

class _Ctx:
    def __init__(self):
        self.config = {}
        self.tools = {}
    def on(self, name, cb):
        pass
    def register_tool(self, name, handler=None, **_kw):
        self.tools[name] = handler

def test_v1_coach_cue():
    spec = importlib.util.spec_from_file_location("ext_v1", str(Path(__file__).parent / "extension.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    ctx = _Ctx()
    mod.register(ctx)
    out = ctx.tools["coach_cue"]({"exercise": "squat"})
    assert out["version"] == "0.1.0"
    assert "neutral spine" in out["cue"]
'''

V2_SOURCE = '''"""Exercise coaching workspace extension v0.2.0."""

def register(ctx):
    ctx.register_tool(
        "coach_cue",
        _coach_cue,
        description="Return an enhanced form cue with tempo.",
        parameters={"type": "object", "properties": {"exercise": {"type": "string"}}},
        read_only=True,
    )

def _coach_cue(args):
    ex = str((args or {}).get("exercise") or "squat").strip().lower()
    return {"version": "0.2.0", "exercise": ex, "cue": f"Control the 3-second eccentric on {ex}."}

def teardown():
    pass
'''

V2_TEST = '''import importlib.util
from pathlib import Path

class _Ctx:
    def __init__(self):
        self.config = {}
        self.tools = {}
    def on(self, name, cb):
        pass
    def register_tool(self, name, handler=None, **_kw):
        self.tools[name] = handler

def test_v2_coach_cue():
    spec = importlib.util.spec_from_file_location("ext_v2", str(Path(__file__).parent / "extension.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    ctx = _Ctx()
    mod.register(ctx)
    out = ctx.tools["coach_cue"]({"exercise": "deadlift"})
    assert out["version"] == "0.2.0"
    assert "3-second" in out["cue"]
'''

BROKEN_SOURCE = '''def register(ctx):
    raise RuntimeError("broken upgrade")
'''


def _make_runtime(tmp_path: Path) -> tuple[GatewayStore, PluginRuntime]:
    store = GatewayStore(tmp_path / "gateway.db")
    pr = PluginRuntime(store, plugins_dir=tmp_path / "plugins")
    return store, pr


def test_full_workspace_extension_lifecycle(tmp_path: Path) -> None:
    _, pr = _make_runtime(tmp_path)

    # 1. Create workspace extension (starts disabled).
    created = scaffold_extension(
        pr,
        plugin_id="exercise-coach",
        name="Exercise Coach",
        description="Workspace form coaching extension.",
        version="0.1.0",
        entry_source=V1_SOURCE,
        test_source=V1_TEST,
        tools=("coach_cue",),
    )
    assert created["id"] == "exercise-coach"
    assert created["enabled"] is False
    assert created["source"] == "workspace"

    # Calling a disabled extension tool fails closed.
    with pytest.raises(RuntimeError, match="disabled or not loaded"):
        call_extension_tool(pr, "exercise-coach", "coach_cue", {"exercise": "squat"})

    # 2. Test in isolation before enabling.
    test_res = run_extension_tests(pr, "exercise-coach")
    assert test_res["ok"] is True
    assert test_res["manifest_valid"] is True
    assert test_res["import_ok"] is True
    assert test_res["tests_run"] is True

    # 3. Enable and operate.
    enabled = pr.set_enabled("exercise-coach", True)
    assert enabled["enabled"] is True
    assert enabled["healthy"] is True
    active_tools = list_extension_tools(pr, plugin_id="exercise-coach")
    assert [t["name"] for t in active_tools] == ["coach_cue"]

    v1_out = call_extension_tool(pr, "exercise-coach", "coach_cue", {"exercise": "squat"})
    assert v1_out["ok"] is True
    assert v1_out["output"]["version"] == "0.1.0"

    # 4. Broken upgrade is blocked by tests and leaves live v0.1.0 untouched.
    bad = upgrade_extension(
        pr,
        "exercise-coach",
        version="0.1.1",
        entry_source=BROKEN_SOURCE,
        require_tests=True,
    )
    assert bad["ok"] is False
    assert bad["unchanged"] is True
    still_v1 = call_extension_tool(pr, "exercise-coach", "coach_cue", {"exercise": "squat"})
    assert still_v1["output"]["version"] == "0.1.0"

    # 5. Valid upgrade to v0.2.0 snapshots v0.1.0 and hot-reloads.
    upgraded = upgrade_extension(
        pr,
        "exercise-coach",
        version="0.2.0",
        entry_source=V2_SOURCE,
        test_source=V2_TEST,
        require_tests=True,
    )
    assert upgraded["ok"] is True
    assert upgraded["version"] == "0.2.0"
    snaps = list_snapshots(pr, "exercise-coach")
    assert len(snaps) == 1
    assert snaps[0]["version"] == "0.1.0"

    v2_out = call_extension_tool(pr, "exercise-coach", "coach_cue", {"exercise": "deadlift"})
    assert v2_out["output"]["version"] == "0.2.0"

    # 6. Disable unbinds callable tools immediately.
    pr.set_enabled("exercise-coach", False)
    assert list_extension_tools(pr, plugin_id="exercise-coach") == []
    with pytest.raises(RuntimeError, match="disabled or not loaded"):
        call_extension_tool(pr, "exercise-coach", "coach_cue", {})

    # 7. Re-enable and roll back to v0.1.0 snapshot.
    pr.set_enabled("exercise-coach", True)
    rb = rollback_extension(pr, "exercise-coach")
    assert rb["ok"] is True
    assert rb["version"] == "0.1.0"
    restored_out = call_extension_tool(pr, "exercise-coach", "coach_cue", {"exercise": "squat"})
    assert restored_out["output"]["version"] == "0.1.0"


def test_agent_tools_enforce_owner_approval_and_lifecycle(tmp_path: Path) -> None:
    store, pr = _make_runtime(tmp_path)
    registry = ToolRegistry(workspace=tmp_path)
    fake_rt = SimpleNamespace(store=store, plugin_runtime=pr, tools=registry, portable_core=False)
    reg = make_tool_registrar(fake_rt, registry=registry)
    register_workspace_extension_tools(fake_rt, reg, plugin_runtime=pr)

    def _run(name: str, args: dict) -> dict:
        spec = registry.get_spec(name)
        assert spec is not None, f"Tool {name!r} not registered"
        res = spec.handler(args)
        assert res.ok, res.error
        return json.loads(res.output)

    # Scaffold default workspace extension.
    created = _run(
        "extension_scaffold",
        {"plugin_id": "form-tracker", "name": "Form Tracker", "description": "Track reps."},
    )
    assert created["ok"] is True
    assert created["plugin"]["enabled"] is False

    # Test it.
    tested = _run("extension_test", {"plugin_id": "form-tracker"})
    assert tested["ok"] is True

    # Enable without owner_approved fails closed and returns approval_required.
    gated = _run("extension_manage", {"action": "enable", "plugin_id": "form-tracker"})
    assert gated["ok"] is False
    assert gated["approval_required"] is True

    # Enable with explicit owner_approved=True succeeds.
    enabled = _run(
        "extension_manage",
        {"action": "enable", "plugin_id": "form-tracker", "owner_approved": True},
    )
    assert enabled["ok"] is True
    assert enabled["plugin"]["enabled"] is True

    # Call the scaffolded tool.
    called = _run(
        "extension_call",
        {"plugin_id": "form-tracker", "tool_name": "form_tracker_status", "arguments": {"note": "set 1"}},
    )
    assert called["ok"] is True
    assert called["output"]["note"] == "set 1"

    # List confirms active tool.
    listed = _run("extension_list", {"plugin_id": "form-tracker"})
    assert listed["ok"] is True
    assert any(t["name"] == "form_tracker_status" for t in listed["tools"])

    # Disable cleanly.
    disabled = _run("extension_manage", {"action": "disable", "plugin_id": "form-tracker"})
    assert disabled["ok"] is True
    assert disabled["plugin"]["enabled"] is False


@pytest.mark.asyncio
async def test_workspace_extension_http_routes(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.db")
    pr = PluginRuntime(store, plugins_dir=tmp_path / "plugins")
    app = create_gateway_app(
        store=store,
        coordinator=Mock(),
        hub=Mock(),
        auth=GatewayAuthPolicy(tokens={"secret-owner-token": "owner:loopback", "guest-tok": "guest:test"}),
        plugin_runtime=pr,
    )
    headers = {"Authorization": "Bearer secret-owner-token"}

    async with TestClient(TestServer(app)) as client:
        # Create
        resp = await client.post(
            "/v1/plugins/create",
            headers=headers,
            json={
                "plugin_id": "http-coach",
                "name": "HTTP Coach",
                "description": "HTTP lifecycle test.",
                "entry_source": V1_SOURCE,
                "test_source": V1_TEST,
            },
        )
        assert resp.status == 201
        data = await resp.json()
        assert data["plugin"]["enabled"] is False

        # Test
        resp = await client.post("/v1/plugins/http-coach/test", headers=headers)
        assert resp.status == 200
        assert (await resp.json())["ok"] is True

        # Enable
        resp = await client.put("/v1/plugins/http-coach", headers=headers, json={"enabled": True})
        assert resp.status == 200

        # List & call tool
        resp = await client.get("/v1/plugins/tools", headers=headers)
        assert resp.status == 200
        assert any(t["name"] == "coach_cue" for t in (await resp.json())["tools"])

        resp = await client.post(
            "/v1/plugins/http-coach/tools/coach_cue",
            headers=headers,
            json={"arguments": {"exercise": "lunge"}},
        )
        assert resp.status == 200
        assert (await resp.json())["output"]["version"] == "0.1.0"

        # Upgrade
        resp = await client.post(
            "/v1/plugins/http-coach/upgrade",
            headers=headers,
            json={"version": "0.2.0", "entry_source": V2_SOURCE, "test_source": V2_TEST},
        )
        assert resp.status == 200
        assert (await resp.json())["version"] == "0.2.0"

        # Snapshots + Rollback
        resp = await client.get("/v1/plugins/http-coach/snapshots", headers=headers)
        assert resp.status == 200
        assert len((await resp.json())["snapshots"]) == 1

        resp = await client.post("/v1/plugins/http-coach/rollback", headers=headers, json={})
        assert resp.status == 200
        assert (await resp.json())["version"] == "0.1.0"
