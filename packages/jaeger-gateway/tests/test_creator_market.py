"""Exercise the same Market requests and tool dispatch used by Nexus and group chat."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway import GatewayAuthPolicy, GatewayStore, create_gateway_app
from jaeger_gateway.plugin_runtime import PluginRuntime
from jaeger_gateway.tools.tools_workspace_extensions import (
    register_workspace_extension_tools,
)
from jaeger_gateway.workspace_extensions import test_extension as validate_extension
from jaeger_loop.toolsets import DomainToolsetRouter
from jaeger_orchestration import PriorityTier, ResourceGovernor

VIDEO = "youtube-director"
STUDIO = "generative-studio"


@pytest.mark.asyncio
async def test_nexus_install_local_owner_only(tmp_path):
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    app = create_gateway_app(
        store=store,
        coordinator=Mock(),
        hub=Mock(),
        auth=GatewayAuthPolicy(
            tokens={"local": "owner:loopback", "remote": "owner:remote"}
        ),
    )
    async with TestClient(TestServer(app)) as client:
        headers = {"Authorization": "Bearer local"}
        url = "/v1/navigation/action"
        for pid in (VIDEO, STUDIO):
            body = {
                "id": "market",
                "action": "install",
                "input": {"kind": "plugins", "id": pid},
            }
            remote = await client.post(
                url, json=body, headers={"Authorization": "Bearer remote"}
            )
            assert remote.status == 403
            malformed = dict(body, input=dict(body["input"], enabled=True))
            assert (
                await client.post(url, json=malformed, headers=headers)
            ).status == 400
            response = await client.post(url, json=body, headers=headers)
            assert response.status in (200, 201)
            assert await response.json() == {"ok": True, "id": pid, "installed": True}
            assert (await client.post(url, json=body, headers=headers)).status == 409
        market = await client.post(
            "/v1/navigation/read",
            headers=headers,
            json={"id": "market", "params": {"kind": "plugins"}},
        )
        installed = {
            row["id"] for row in (await market.json())["items"] if row["installed"]
        }
        assert {VIDEO, STUDIO} <= installed
        plugins = (await (await client.get("/v1/plugins", headers=headers)).json())[
            "plugins"
        ]
        assert len(plugins) == 2 and all(
            not p["enabled"] and not p["loaded"] for p in plugins
        )


@pytest.mark.parametrize(
    "prompt",
    [
        "Composite the avatar over the screen recording",
        "Overlay a green screen performance",
        "Use composite_avatar",
        "Scan my Insta360 footage",
        "Export the stitched MP4",
        "Run camera_intake",
        "Prepare an upload for review",
        "Check channel analytics",
        "Schedule a video",
        "Edit my episode script",
        "Add narration to my video",
        "Finish the video for review",
        "Watch this YouTube video and learn its style",
        "Study https://youtu.be/abcdefghijk",
        "Copy the pacing of this reaction video",
        "Generate a thumbnail for the pilot",
        "Make a storyboard for our channel",
        "Use Open Generative AI to create an image",
    ],
)
def test_creator_tool_discovery(prompt):
    tools = [
        "extension_list",
        "extension_call",
        "youtube_watch_video",
        "tool_search",
        "send_chat_media",
    ]
    plan = DomainToolsetRouter().select(prompt, available_tools=tools)
    assert {"extension_list", "extension_call"} <= set(plan.active_tools)
    assert len(plan.active_tools) <= 24
    restricted = DomainToolsetRouter().select(
        prompt, available_tools=["extension_list"]
    )
    assert "extension_call" not in restricted.active_tools


def dispatch(pr):
    tools = {}

    def register(name, _description, _schema, fn, **kwargs):
        tools[name] = fn

    register_workspace_extension_tools(SimpleNamespace(plugin_runtime=pr), register)
    return tools


@pytest.fixture
def runtime(tmp_path):
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    governor = ResourceGovernor()
    pr = PluginRuntime(store, governor=governor)
    for pid in (VIDEO, STUDIO):
        pr.install(pid)
        assert validate_extension(pr, pid)["ok"]
        assert pr.set_enabled(pid, True)["loaded"]
    return pr, store, governor


def invoke(pr, pid, tool, **kwargs):
    return dispatch(pr)["extension_call"](
        {"plugin_id": pid, "tool_name": tool, "arguments": kwargs}
    )["output"]


def test_watch_resume_and_apply_after_restart(runtime, tmp_path, monkeypatch):
    from jaeger_youtube import av_analysis

    pr, store, governor = runtime
    intake = tmp_path / "video-intake"
    intake.mkdir()
    (intake / "pilot.mp4").write_bytes(b"test video")

    def observe(source, state_dir, *, start_seconds, seconds, **kwargs):
        assert governor.snapshot()["active_heavy_model"]
        return {
            "status": "analyzed",
            "observations": "The host pauses before the reveal.",
            "capture_interval_seconds": [start_seconds, start_seconds + seconds],
        }

    monkeypatch.setattr(av_analysis, "watch_recorded_video", observe)
    mod = pr._loaded[VIDEO].module
    monkeypatch.setattr(mod, "_measure", lambda *a: (26, [2, 5, 8], [[0, 2]]))
    one = invoke(pr, VIDEO, "study_video", source="pilot.mp4")
    assert one["next_start_s"] == 12 and one["covered_s"] == 12
    assert not governor.snapshot()["active_heavy_model"]
    later = PluginRuntime(store, governor=governor)
    monkeypatch.setattr(
        later._loaded[VIDEO].module, "_measure", lambda *a: (26, [2, 5, 8], [[0, 2]])
    )
    two = invoke(later, VIDEO, "study_video", source="pilot.mp4")
    assert two["covered_s"] == 24 and two["next_start_s"] == 24
    last = invoke(later, VIDEO, "study_video", source="pilot.mp4")
    assert last["covered_s"] == 26 and last["next_start_s"] is None
    plan = invoke(
        later, VIDEO, "remix_plan", source="pilot.mp4", topic="Testing a cardboard arm"
    )
    assert plan["shots"][0]["end_s"] == 2 and plan["shots"][1]["end_s"] == 5
    assert "pauses" in plan["evidence"][0]["unverified_model_notes"]
    assert "cardboard" in plan["shots"][0]["prompt"]
    assert "pauses" not in str(plan["shots"])
    later.set_enabled(VIDEO, False)
    with pytest.raises(RuntimeError, match="disabled"):
        invoke(later, VIDEO, "study_video", source="pilot.mp4")


def test_no_false_watch_or_generation(runtime, tmp_path, monkeypatch):
    import jaeger_youtube

    pr, _, governor = runtime

    def blocked(*args, **kwargs):
        raise RuntimeError("HTTP 403")

    monkeypatch.setattr(jaeger_youtube, "retrieve_video_to_intake", blocked)
    for source in ("../secret.mp4", "/tmp/movie.mov", "https://youtu.be/abcdefghijk"):
        result = invoke(pr, VIDEO, "study_video", source=source)
        assert not result["ok"] and result["hint"]
        assert not invoke(pr, VIDEO, "remix_plan", source=source, topic="Robots")["ok"]
    assert not invoke(pr, STUDIO, "generate_image", prompt="", seed=-1)["ok"]
    assert governor.acquire_heavy_model("other", tier=PriorityTier.OWNER_WORK)[0]
    result = invoke(pr, STUDIO, "generate_image", prompt="Test")
    assert not result["ok"] and result["hint"]
    assert governor.snapshot()["active_heavy_model"]["model_id"] == "other"


def test_render_and_recall(runtime, monkeypatch):
    pr, store, governor = runtime

    def fake_render(spec, output):
        from PIL import Image

        assert governor.snapshot()["active_heavy_model"]
        Image.new("RGB", (spec["width"], spec["height"]), "red").save(output)

    monkeypatch.setattr(pr._loaded[STUDIO].module, "_render", fake_render)
    receipt = invoke(
        pr, STUDIO, "generate_image", prompt="Workshop", seed=42, format="thumbnail"
    )
    assert receipt["ok"] and not governor.snapshot()["active_heavy_model"]
    history = invoke(PluginRuntime(store, governor=governor), STUDIO, "image_history")
    assert history["images"][0]["path"] == receipt["path"]
    assert history["images"][0]["seed"] == 42


def test_timed_cuts_and_audio_have_independent_evidence(tmp_path):
    import shutil
    import subprocess

    from jaeger_gateway.market_plugins.youtube_director import _measure

    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        pytest.skip("FFmpeg media tools unavailable")
    path = tmp_path / "fixture.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=red:s=160x90:d=2",
            "-f",
            "lavfi",
            "-i",
            "color=blue:s=160x90:d=2",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=2",
            "-filter_complex",
            "[0:v][1:v]concat=n=2:v=1:a=0[v];[2:a]adelay=2000[a]",
            "-map",
            "[v]",
            "-map",
            "[a]",
            "-c:v",
            "mpeg4",
            "-c:a",
            "aac",
            str(path),
        ],
        check=True,
    )
    duration, cuts, quiet = _measure(path, 1)
    assert duration == pytest.approx(4, abs=0.05)
    assert cuts == pytest.approx([1], abs=0.05)
    assert quiet[0] == pytest.approx([0, 1], abs=0.05)


def test_draft_matches_reference_cuts_using_only_originals(
    runtime, tmp_path, monkeypatch
):
    import shutil
    import subprocess

    from jaeger_youtube import av_analysis, measure_scene_pacing

    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        pytest.skip("FFmpeg media tools unavailable")
    pr, _, _ = runtime
    intake = tmp_path / "video-intake"
    footage = tmp_path / "creator-footage"
    intake.mkdir()
    footage.mkdir()
    (intake / "pilot.mp4").write_bytes(b"reference")
    shutil.copyfile(intake / "pilot.mp4", footage / "copy.mp4")
    for color in ["red", "blue"]:
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"color={color}:s=160x90:d=2",
                "-c:v",
                "mpeg4",
                str(footage / f"{color}.mp4"),
            ],
            check=True,
        )
    monkeypatch.setattr(
        pr._loaded[VIDEO].module, "_measure", lambda *a: (3.007, [1.25], [[0, 1.25]])
    )
    monkeypatch.setattr(
        av_analysis,
        "watch_recorded_video",
        lambda *a, **k: {
            "status": "analyzed",
            "capture_interval_seconds": [0, 3],
            "observations": "A reaction.",
        },
    )
    study = invoke(pr, VIDEO, "study_video", source="pilot.mp4")
    assert study["next_start_s"] is None and study["covered_s"] == 3
    args = {"source": "pilot.mp4", "topic": "A new build"}
    for bad in ["copy.mp4", "../video-intake/pilot.mp4", "missing.mp4"]:
        assert not invoke(pr, VIDEO, "cut_draft", **args, footage=["red.mp4", bad])[
            "ok"
        ]
    export = invoke(pr, VIDEO, "cut_draft", **args, footage=["red.mp4", "blue.mp4"])
    assert export["ok"], export
    from pathlib import Path

    pacing = measure_scene_pacing(Path(export["path"]))
    assert pacing["duration_s"] == pytest.approx(3, abs=0.05)
    assert pacing["sample_cut_timestamps_s"] == pytest.approx([1.25], abs=0.05)

    # Finish only from a local draft and separate original narration.
    episode = invoke(pr, VIDEO, "episode", action="create", title="Test build")[
        "episode"
    ]
    eid = episode["episode_id"]
    for name, seconds in [("voice", 2), ("long", 4)]:
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency=440:duration={seconds}",
                str(footage / f"{name}.wav"),
            ],
            check=True,
        )
    (footage / "link.wav").symlink_to(footage / "voice.wav")

    def finish(voice, draft=Path(export["path"]).name):
        return invoke(
            pr, VIDEO, "finish_video", episode_id=eid, draft=draft, narration=voice
        )

    for bad in ("../voice.wav", "link.wav", "long.wav", "missing.wav"):
        assert not finish(bad)["ok"]
    assert not finish("voice.wav", "../creator-footage/red.mp4")["ok"]
    assert not pr.service(VIDEO, "studio").archive.search(project_id=eid)
    final = finish("voice.wav")
    assert final["ok"] and final["duration_s"] == pytest.approx(3, abs=0.05)
    assert final["status"] == "ready_for_review"
    codecs = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_name",
            "-of",
            "csv=p=0",
            final["path"],
        ],
        text=True,
    ).splitlines()
    assert codecs == ["h264", "aac"]
    archived = pr.service(VIDEO, "studio").archive.search(project_id=eid)
    assert [item.source_path for item in archived] == [final["path"]]


def test_failed_plugin_is_failed_agent_receipt(runtime):
    from jaeger_gateway.tools import make_tool_registrar

    pr, _, _ = runtime
    registered = {}
    rt = SimpleNamespace(
        plugin_runtime=pr,
        portable_core=False,
        tools=SimpleNamespace(
            register=lambda spec: registered.update({spec.name: spec})
        ),
    )
    register_workspace_extension_tools(rt, make_tool_registrar(rt))
    result = registered["extension_call"].handler(
        {
            "plugin_id": VIDEO,
            "tool_name": "study_video",
            "arguments": {"source": "missing.mp4"},
        }
    )
    assert (
        not result.ok
        and "Missing local capture" in result.error
        and "hint" in result.error
    )


def test_overlaps_and_gaps_do_not_inflate_coverage():
    from jaeger_gateway.market_plugins.youtube_director import _coverage

    assert _coverage([(0, 12), (4, 16), (20, 32)]) == (28, 16)
    assert _coverage([(4, 16)]) == (12, 0)


def test_strict_model_extension_payload_reaches_director(runtime, tmp_path):
    """Group models that close untyped objects to {} need a typed JSON transport."""
    import json

    from jaeger_gateway.tools import make_tool_registrar
    from jaeger_models.providers import _to_openai_tools
    from jaeger_tools import ToolRegistry

    pr, _, _ = runtime
    rt = SimpleNamespace(
        plugin_runtime=pr, portable_core=False, tools=ToolRegistry(workspace=tmp_path)
    )
    register_workspace_extension_tools(rt, make_tool_registrar(rt))
    schemas = _to_openai_tools(rt.tools.list_tools())
    params = next(
        t["function"] for t in schemas if t["function"]["name"] == "extension_call"
    )["parameters"]
    assert params["properties"]["arguments_json"]["type"] == "string"
    call = {"plugin_id": VIDEO, "tool_name": "episode", "arguments": {}}
    for invalid in ("[1]", "bad", '{"action":"list","action":"create"}'):
        assert not rt.tools.execute(
            "extension_call", dict(call, arguments_json=invalid)
        ).ok
    encoded = json.dumps({"action": "create", "title": "Group test"})
    assert not rt.tools.execute(
        "extension_call",
        dict(call, arguments={"action": "list"}, arguments_json=encoded),
    ).ok
    result = rt.tools.execute("extension_call", dict(call, arguments_json=encoded))
    assert (
        result.ok
        and json.loads(result.output)["output"]["episode"]["title"] == "Group test"
    )
    missing = rt.tools.execute("extension_call", dict(call, tool_name="study_video"))
    assert (
        not missing.ok
        and "arguments_json" in missing.error
        and "source" in missing.error
    )
    assert len(pr.service(VIDEO, "studio").episodes.list_episodes()) == 1


def test_capture_validates_window_and_reuses_only_verified_media(runtime, tmp_path):
    import shutil
    import subprocess

    pr, _, _ = runtime
    for source, start in [
        ("file:///tmp/private.mp4", 0),
        ("abcdefghijk", -1),
        ("abcdefghijk", True),
    ]:
        assert not invoke(pr, VIDEO, "capture_window", source=source, start_s=start)[
            "ok"
        ]
    intake = tmp_path / "video-intake"
    intake.mkdir(exist_ok=True)
    path = intake / "abcdefghijk-12-24.mp4"
    path.write_text("invalid")
    assert not invoke(pr, VIDEO, "capture_window", source="abcdefghijk", start_s=12)[
        "ok"
    ]
    path.unlink()
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        pytest.skip("FFmpeg media tools unavailable")
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=red:s=160x90:d=12",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=d=12",
            "-c:v",
            "mpeg4",
            "-c:a",
            "aac",
            str(path),
        ],
        check=True,
    )
    result = invoke(
        pr, VIDEO, "capture_window", source="https://youtu.be/abcdefghijk", start_s=12
    )
    assert result["source"] == path.name
    assert result["status"] == "captured" and result["reference_start_s"] == 12
    assert result["clip_duration_s"] == pytest.approx(12, abs=0.05)
