"""Regression checks for turning a new script into a local Market draft."""

import pytest
from jaeger_gateway import GatewayAuthPolicy, GatewayStore
from jaeger_gateway.plugin_runtime import PluginRuntime
from jaeger_gateway.workspace_extensions import (
    list_extension_tools,
    call_extension_tool,
)
from jaeger_loop.toolsets import DomainToolsetRouter

PID = "avatar-production"


@pytest.mark.parametrize(
    "prompt",
    [
        "Make me a video about the moon",
        "Render a narrated MP4 with our presenter",
        "Build a video from this script",
        "Animate my presenter and export the episode",
        "Make an avatar short",
    ],
)
def test_scripts_reach_authorized_tools(prompt):
    available = [
        "extension_list",
        "extension_call",
        "send_chat_media",
        "extension_manage",
    ]
    plan = DomainToolsetRouter().select(prompt, available_tools=available)
    assert set(available[:3]) <= set(plan.active_tools)
    assert "extension_manage" not in plan.active_tools
    assert (
        "extension_call"
        not in DomainToolsetRouter().select(prompt, available_tools=[]).active_tools
    )


def test_market_render_lifecycle(tmp_path):
    runtime = PluginRuntime(GatewayStore(tmp_path / "gateway.sqlite3"))
    runtime.install(PID)
    assert not list_extension_tools(runtime, plugin_id=PID)
    runtime.set_enabled(PID, True)
    tools = {t["name"]: t for t in list_extension_tools(runtime, plugin_id=PID)}
    assert not tools["render_presenter"]["read_only"]
    assert "script" in tools["render_presenter"]["parameters"]["properties"]
    for bad in (
        {"script": ""},
        {"script": "Speak", "avatar": "../../secret"},
        {"script": "x", "command": "x"},
        {"script": "ok", "scenes": [{"text": "also"}]},
    ):
        res = call_extension_tool(runtime, PID, "render_presenter", bad)
        assert not res["ok"] and res["output"]["hint"]
    runtime.set_enabled(PID, False)
    with pytest.raises(RuntimeError, match="disabled"):
        call_extension_tool(
            runtime, PID, "render_presenter", {"script": "Never render."}
        )


def test_scenes_are_timed_from_speech():
    from jaeger_gateway.market_plugins.presenter import plan, timelines

    scenes = plan({"script": "Ready? Watch the arm. It worked!"})
    assert [s["text"] for s in scenes] == ["Ready?", "Watch the arm.", "It worked!"]
    assert len({s["emotion"] for s in scenes}) >= 2
    schedule = timelines(scenes, [0.77, 1.35, 0.82])
    assert [s["end"] for s in schedule] == pytest.approx([0.77, 2.12, 2.94])
    assert (
        plan({"scenes": [{"text": "Hello.", "gesture": "wave", "emotion": "joy"}]})[0][
            "gesture"
        ]
        == "wave"
    )
    with pytest.raises(ValueError):
        plan({"scenes": [{"text": "Hi", "image": "../private.png"}]})


@pytest.mark.asyncio
async def test_local_studio_owner_review_and_revocation(tmp_path, monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer
    from jaeger_gateway import ModularGatewayRuntime

    monkeypatch.setenv("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", "1")
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    pid = "/v1/plugins/avatar-production"
    drafts = rt.state_dir / "creator-drafts"
    drafts.mkdir(exist_ok=True)
    file = "presenter-" + "f" * 32 + ".mp4"
    (drafts / file).write_bytes(b"review draft")
    (drafts / "private.mp4").write_bytes(b"other")
    try:
        auth = GatewayAuthPolicy(
            tokens={"local": "owner:loopback", "remote": "owner:remote"}
        )
        async with TestClient(
            TestServer(rt.build_app(serve_ui=False, auth=auth)),
            headers={"Authorization": "Bearer local"},
        ) as client:
            rt.plugin_runtime.install(PID)
            assert (await client.get(pid + "/drafts/" + file)).status == 403
            assert rt.plugin_runtime.set_enabled(PID, True)["loaded"]
            assert (
                await client.get(
                    pid + "/drafts/" + file, headers={"Authorization": "Bearer remote"}
                )
            ).status == 403
            assert "Render draft" in await (await client.get(pid + "/record")).text()
            assert (await client.get(pid + "/drafts/private.mp4")).status == 404
            assert (
                await (await client.get(pid + "/drafts/" + file)).read()
                == b"review draft"
            )
            rt.plugin_runtime.set_enabled(PID, False)
            assert (await client.get(pid + "/drafts/" + file)).status == 403
            assert (
                await client.post(
                    pid + "/tools/render_presenter",
                    json={"arguments": {"script": "Hello"}},
                )
            ).status == 409
    finally:
        rt.close()


def test_cancelled_work_cannot_start_a_new_take():
    import threading
    from jaeger_tools.registry import bind_tool_execution_controls, tool_checkpoint

    stop = threading.Event()
    progress = []
    with bind_tool_execution_controls(cancel_event=stop, heartbeat=progress.append):
        tool_checkpoint("Drawing")
        stop.set()
        with pytest.raises(InterruptedError):
            tool_checkpoint()
    assert progress == ["Drawing"]


def test_real_agent_render_with_local_asset(tmp_path, monkeypatch):
    """Opt in on a workstation with the built WebUI, Chromium and a user-supplied VRM."""
    import json
    import os
    from pathlib import Path
    from jaeger_gateway import ModularGatewayRuntime
    from jaeger_gateway.market_plugins.presenter_render import verify

    model = os.getenv("JAEGER_TEST_PRESENTER_VRM")
    if not model:
        pytest.skip(
            "Set JAEGER_TEST_PRESENTER_VRM to a local model and JAEGER_WEBUI_DIR to the built UI"
        )
    monkeypatch.setenv("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", "1")
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        rt.avatars.add_asset(Path(model).read_bytes(), "Presenter.vrm")
        rt.plugin_runtime.install(PID)
        assert rt.plugin_runtime.set_enabled(PID, True)["loaded"]
        payload = {"script": "Ready? Watch the robot!", "title": "Studio test"}
        call = {
            "plugin_id": PID,
            "tool_name": "render_presenter",
            "arguments_json": json.dumps(payload),
        }
        result = rt.tools.execute("extension_call", call)
        assert result.ok, result.error
        draft = json.loads(result.output)["output"]
        assert draft["scenes"] == 2
        assert Path(draft["path"]).parent == rt.state_dir / "creator-drafts"
        verify(draft["path"], draft["duration_s"], draft["frames"])
        rt.plugin_runtime.set_enabled(PID, False)
        assert not rt.tools.execute("extension_call", call).ok
    finally:
        rt.close()


@pytest.mark.parametrize(
    "key,cue,expected",
    [
        ("gesture", "point", "move"),
        ("move", "wave", "gesture"),
        ("gesture", "clap", "move"),
    ],
)
def test_direction_accepts_gesture_and_move_names_like_the_live_performer(
    key, cue, expected
):
    from jaeger_gateway.market_plugins.presenter import plan

    row = plan({"scenes": [{"text": "This one.", key: cue}]})[0]
    assert row[expected] == cue
    assert not row.get(key)
    with pytest.raises(ValueError):
        plan({"scenes": [{"text": "Stop.", "gesture": "unknown"}]})
