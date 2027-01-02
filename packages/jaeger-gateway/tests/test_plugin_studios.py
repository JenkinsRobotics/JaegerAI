"""One plugin contract across the local owner UI, agent and lifecycle."""

import asyncio
import pytest
from jaeger_gateway import GatewayAuthPolicy, GatewayStore
from jaeger_gateway.plugin_runtime import PluginRuntime
from jaeger_gateway.plugin_runtime_catalog import PluginContext
from jaeger_gateway.workspace_extensions import call_extension_tool, scaffold_extension
from jaeger_tools.registry import bind_tool_session

SOURCE = """
def register(ctx):
    def run(args):
        import time
        from jaeger_tools.registry import tool_checkpoint
        while args.get("title") == "wait":
            tool_checkpoint("Working")
            time.sleep(.02)
        folder = ctx.state_dir / "creator-drafts"
        folder.mkdir(exist_ok=True)
        path = folder / "sample.mp4"
        path.write_bytes(b"sample")
        return {"ok": True, "path":str(path), "title": args.get("title")}
    ctx.register_tool("make",run,parameters={"type":"object","required":["title"],"properties":{"title":{"type":"string","maxLength":24}}})
    ctx.register_studio("make", title="Clip maker", action="Make clip", fields={"title":"Title"})
"""
PID = "clip-maker"


def enable(runtime):
    scaffold_extension(
        runtime,
        plugin_id=PID,
        name="Clip maker",
        description="A clip",
        entry_source=SOURCE,
        tools=["make"],
    )
    assert runtime.set_enabled(PID, True)["loaded"]


def test_bundled_studios_are_opt_in(tmp_path):
    runtime = PluginRuntime(GatewayStore(tmp_path / "gateway.db"))
    for pid, tool in [
        ("avatar-production", "render_presenter"),
        ("youtube-director", "study_video"),
        ("generative-studio", "generate_image"),
    ]:
        runtime.install(pid)
        assert not runtime.studios.snapshot()["studios"]
        runtime.set_enabled(pid, True)
        assert tool in [s["tool"] for s in runtime.studios.snapshot()["studios"]]
        runtime.set_enabled(pid, False)
        assert not runtime.studios.snapshot()["studios"]


def test_reject_undeclared_tools_and_fields():
    ctx = PluginContext("plain", {})
    with pytest.raises(ValueError):
        ctx.register_studio("absent", title="Test", action="Act", fields={})
    ctx.register_tool("run", lambda args: None)
    with pytest.raises(ValueError):
        ctx.register_studio(
            "run", title="Test", action="Act", fields={"unknown": "Other"}
        )


def test_agent_receipt_survives_disable_and_restart(tmp_path):
    store = GatewayStore(tmp_path / "gateway.db")
    runtime = PluginRuntime(store)
    enable(runtime)
    with bind_tool_session("owner-chat"):
        result = call_extension_tool(runtime, PID, "make", {"title": "Draft"})
    assert result["ok"]
    runtime.set_enabled(PID, False)
    jobs = PluginRuntime(store).studios.snapshot()["jobs"]
    assert jobs[0]["session"] == "owner-chat" and jobs[0]["file"] == "sample.mp4"
    assert jobs[0]["status"] == "completed"


@pytest.mark.asyncio
async def test_routes_and_cancellation(tmp_path):
    from aiohttp.test_utils import TestClient, TestServer
    from jaeger_gateway import ModularGatewayRuntime

    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    api = "/v1/studios"
    try:
        enable(rt.plugin_runtime)
        auth = GatewayAuthPolicy(
            tokens={"local": "owner:loopback", "remote": "owner:remote"}
        )
        async with TestClient(
            TestServer(rt.build_app(serve_ui=False, auth=auth)),
            headers={"Authorization": "Bearer local"},
        ) as c:
            assert (
                await c.get(api, headers={"Authorization": "Bearer remote"})
            ).status == 403
            spec = (await (await c.get(api)).json())["studios"][0]

            async def start(**args):
                return await c.post(
                    api + "/jobs", json={"studio": spec["id"], "arguments": args}
                )

            async def wait(status):
                for _ in range(100):
                    job = (await (await c.get(api)).json())["jobs"][0]
                    if job["status"] == status:
                        return job
                    await asyncio.sleep(0.02)
                pytest.fail(str(job))

            assert (await start(title="ok", approved=True)).status == 400
            assert (await start(title="a" * 25)).status == 400
            assert (await start(title="one")).status == 202
            job = await wait("completed")
            path = api + "/files/" + job["id"]
            assert await (await c.get(path)).read() == b"sample"
            assert (await start(title="wait")).status == 202
            busy = await wait("running")
            assert (await c.post(api + "/cancel/" + busy["id"], json={})).status == 200
            await wait("cancelled")
            assert (await start(title="wait")).status == 202
            await wait("running")
            rt.plugin_runtime.set_enabled(PID, False)
            await wait("cancelled")
            assert (await start(title="again")).status == 409
            assert await (await c.get(path)).read() == b"sample"
            draft = rt.state_dir / "creator-drafts" / "sample.mp4"
            draft.unlink()
            draft.symlink_to(rt.store.db_path)
            assert (await c.get(path)).status == 404
    finally:
        rt.close()


def test_authored_studio_validation_and_pagination(tmp_path):
    from pathlib import Path
    from jaeger_gateway.workspace_extensions import test_extension as validate_extension

    runtime = PluginRuntime(GatewayStore(tmp_path / "gateway.db"))
    source = Path(__file__).resolve().parents[3] / "examples/studios/reading_time.py"
    scaffold_extension(
        runtime,
        plugin_id="script-timer",
        name="Script timer",
        description="Estimate duration",
        entry_source=source.read_text(),
        tools=["reading_time"],
    )
    assert validate_extension(runtime, "script-timer")["ok"]
    assert not runtime.studios.snapshot()["studios"]
    runtime.set_enabled("script-timer", True)
    for i in range(51):
        result = call_extension_tool(
            runtime,
            "script-timer",
            "reading_time",
            {"script": f"Line {i}", "pace": 120},
        )
        assert result["output"]["seconds"] == 1
    page = runtime.studios.snapshot()
    assert len(page["jobs"]) == 50
    older = runtime.studios.snapshot(page["older"])
    assert len(older["jobs"]) == 1 and older["jobs"][0]["title"] == "Line 0"
    assert not older["older"]


def test_reject_credential_controls():
    ctx = PluginContext("plain", {})
    ctx.register_tool(
        "run",
        lambda args: None,
        parameters={"properties": {"api_key": {"type": "string"}}},
    )
    with pytest.raises(ValueError):
        ctx.register_studio(
            "run", title="Test", action="Act", fields={"api_key": "Key"}
        )
