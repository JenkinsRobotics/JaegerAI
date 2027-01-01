"""Market acceptance through the live HTTP contract and existing workspace registries."""

import pytest
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway import ModularGatewayRuntime
from jaeger_gateway.runtime_modules.tool_dispatcher import tools_for_workspace
from jaeger_gateway.workspace_extensions import list_extension_tools

PACKS = {
    "avatar-production": ("avatar_perform", "/v1/avatar/perform"),
    "camera-production": ("camera_intake", None),
    "youtube-publisher": ("prepare_upload", None),
    "fitness-coach": ("workout_status", "/v1/presence/workouts"),
    "personal-finance": ("finance_overview", "/v1/life/finance/overview"),
    "shopping-travel": ("travel_itinerary", "/v1/life/travel/trips"),
    "smart-home": ("apple_home", "/v1/integrations/apple-home/status"),
    "mail-manager": ("mail_steward", "/v1/addons/mail-steward/status"),
    "minecraft": ("minecraft_status", "/v1/embodiment/minecraft/radar"),
    "worldview": ("worldview_list_events", "/v1/worldview/state"),
}


@pytest.mark.asyncio
async def test_workflow_isolation(tmp_path, monkeypatch):
    monkeypatch.delenv("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", raising=False)
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        other = tmp_path / "other"
        other.mkdir()
        scoped = tools_for_workspace(rt, other)
        async with TestClient(TestServer(rt.build_app(serve_ui=False))) as client:

            async def catalog():
                r = await client.post(
                    "/v1/navigation/read",
                    json={"id": "market", "params": {"kind": "plugins"}},
                )
                return (await r.json())["items"]

            ids = [row["id"] for row in await catalog()]
            assert set(PACKS) <= set(ids)
            assert len(ids) == len(set(ids))
            for pid, (name, url) in PACKS.items():

                def visible(name=name, pid=pid):
                    return scoped.get_spec(name) is not None or any(
                        item["name"] == name
                        for item in list_extension_tools(
                            rt.plugin_runtime, plugin_id=pid
                        )
                    )

                assert not visible(), pid
                if url:
                    r = await client.request("POST" if "perform" in url else "GET", url)
                    assert (
                        r.status == 403
                        and (await r.json())["code"] == "plugin_disabled"
                    ), pid
                r = await client.post(
                    "/v1/navigation/action",
                    json={
                        "id": "market",
                        "action": "install",
                        "input": {"kind": "plugins", "id": pid},
                    },
                )
                assert r.status == 200 and not visible()
                assert not rt.tools.execute(
                    "extension_manage",
                    {"action": "enable", "plugin_id": pid, "owner_approved": True},
                ).ok

                async def switch(on, pid=pid):
                    resp = await client.put("/v1/plugins/" + pid, json={"enabled": on})
                    result = await resp.json()
                    assert result["ok"] and result["plugin"]["loaded"] == on, result
                    return result["plugin"]["tools"]

                names = await switch(True)
                assert name in names and visible(), pid
                stale = scoped.get_spec(name)
                if pid == "fitness-coach":
                    assert url
                    assert (await client.get(url)).status == 200
                    assert scoped.execute(name, {}).ok
                if pid == "personal-finance":
                    assert scoped.get_spec("shopping_watchlist") is None
                if pid == "shopping-travel":
                    assert (
                        scoped.get_spec("shopping_watchlist")
                        and scoped.get_spec("finance_overview") is None
                    )
                if pid == "minecraft":
                    assert rt.minecraft is not None
                    assert rt.modules.is_enabled("minecraft")
                if pid == "worldview":
                    assert url
                    sid = rt.store.create_session(title="World")["session_id"]
                    assert (
                        await client.get(url, params={"session_id": sid})
                    ).status == 200
                    assert rt.worldview is not None
                await switch(False)
                assert not visible()
                if stale:
                    assert not stale.handler({}).ok
                assert rt.minecraft is None and rt.worldview is None
                await switch(True)
                assert (await client.delete("/v1/plugins/" + pid)).status == 200
                assert not visible()
            assert (await client.get("/v1/embodiment/status")).status == 200
            assert (
                await client.post(
                    "/v1/embodiment/minecraft/act", json={"action": "connect"}
                )
            ).status == 403
            assert (await client.get("/v1/life/shopping/watchlist")).status == 403
    finally:
        rt.close()


def test_restart_and_mail_revocation(tmp_path):
    from jaeger_gateway.runtime_modules.scheduler_service import (
        poll_apple_mail_once,
        run_mail_steward_tick,
    )

    state = tmp_path / "state"
    rt = ModularGatewayRuntime(state_dir=state, workspace=tmp_path)
    try:
        for key in (
            "mail-manager",
            "fitness-coach",
            "shopping-travel",
            "personal-finance",
        ):
            rt.plugin_runtime.install(key)
            assert rt.plugin_runtime.set_enabled(key, True)["loaded"]
    finally:
        rt.close()
    rt = ModularGatewayRuntime(state_dir=state, workspace=tmp_path)
    try:
        assert all(
            rt.tools.get_spec(name)
            for name in (
                "move_mail",
                "mail_list",
                "workout_status",
                "shopping_watchlist",
                "finance_overview",
            )
        )
        rt.plugin_runtime.set_enabled("mail-manager", False)
        assert all(
            not rt.tools.get_spec(name)
            for name in ("read_mail", "move_mail", "mail_steward", "mail_list")
        )
        assert poll_apple_mail_once(rt)["reason"] == "plugin_disabled"
        assert run_mail_steward_tick(rt) is None
        rt.plugin_runtime.uninstall("personal-finance")
        assert rt.tools.get_spec("shopping_watchlist") and not rt.tools.get_spec(
            "finance_overview"
        )
    finally:
        rt.close()


@pytest.mark.asyncio
async def test_local_production_and_publisher_consent(tmp_path, monkeypatch):
    import shutil
    import subprocess
    import wave
    from pathlib import Path
    from jaeger_gateway.market_plugins import publisher
    from jaeger_gateway.workspace_extensions import call_extension_tool

    if not all(shutil.which(binary) for binary in ("ffmpeg", "ffprobe")):
        pytest.skip("Media integration requires FFmpeg and ffprobe")
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    pr = rt.plugin_runtime

    def call(pid, tool, **kw):
        return call_extension_tool(pr, pid, tool, kw)["output"]

    try:
        for key in ("camera-production", "avatar-production", "youtube-publisher"):
            pr.install(key)
            assert pr.set_enabled(key, True)["loaded"]
        footage = rt.state_dir / "creator-footage"
        footage.mkdir(exist_ok=True)
        for name, source in (("screen", "blue"), ("avatar", "green")):
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    f"color=c={source}:s=320x180:d=1",
                    "-vf",
                    "drawbox=x=100:y=50:w=100:h=100:color=red:t=fill"
                    if name == "avatar"
                    else "null",
                    "-c:v",
                    "libx264",
                    str(footage / (name + ".mp4")),
                ],
                check=True,
            )
        with wave.open(str(footage / "voice.wav"), "wb") as track:
            track.setparams((1, 2, 16000, 0, "NONE", ""))
            track.writeframes(bytes(32000))
        (footage / "linked.mp4").symlink_to(footage / "screen.mp4")
        assert sorted(
            call("camera-production", "camera_intake")["stitched_mp4_files"]
        ) == ["avatar.mp4", "screen.mp4"]
        for name in ("linked.mp4", "../screen.mp4"):
            assert not call("camera-production", "camera_export", source=name)["ok"]
        video = call("camera-production", "camera_export", source="screen.mp4")
        assert video["ok"], video
        out = call(
            "avatar-production",
            "composite_avatar",
            screen=video["file"],
            draft=True,
            avatar="avatar.mp4",
            narration="voice.wav",
        )
        assert (
            out["ok"]
            and out["width"] == 320
            and out["duration_s"] == pytest.approx(1, abs=0.1)
        ), out
        pixels = subprocess.check_output(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                out["path"],
                "-frames:v",
                "1",
                "-pix_fmt",
                "rgb24",
                "-f",
                "rawvideo",
                "-",
            ]
        )
        assert (
            pixels[(320 * 144 + 259) * 3] > 180
            and pixels[(320 * 127 + 223) * 3 + 2] > 180
        )
        assert b"audio" in subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type",
                out["path"],
            ]
        )
        pid = "youtube-publisher"
        base = "/v1/plugins/" + pid
        assert {row["name"] for row in list_extension_tools(pr, plugin_id=pid)} == {
            "prepare_upload",
            "channel_analytics",
        }
        args = {"file": out["file"], "title": "My original review"}
        assert not call(
            pid, "prepare_upload", **args, publish_at="2000-01-01T00:00:00Z"
        )["ok"]
        assert not call(pid, "prepare_upload", **args, owner_approved=True)["ok"]
        sent = []
        monkeypatch.setattr(publisher.Publisher, "_token", lambda self: "isolated")

        def fake(host, path, token, **kwargs):
            if path.startswith("/youtube/v3/channels?"):
                return {
                    "items": [{"id": "isolated-channel", "snippet": {"title": "Test"}}]
                }
            sent.append((host, path))
            if kwargs.get("location"):
                return "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=sample"
            if kwargs.get("method") == "PUT":
                assert b"".join(kwargs["body"]) == Path(out["path"]).read_bytes()
                return {"id": "test-receipt"}
            return {"rows": [[12, 7]]}

        monkeypatch.setattr(publisher, "_request", fake)
        async with TestClient(TestServer(rt.build_app(serve_ui=False))) as client:
            item = call(pid, "prepare_upload", **args)
            key = item["review_id"]
            plan = await (await client.get(base + "/review/" + key)).json()
            plan["channel"]["id"] = "different-channel"
            denied = await client.post(
                base + "/confirm/" + key, json={"confirm_upload": True, "review": plan}
            )
            assert denied.status == 400 and not sent
            for mutate in (False, True):
                item = call(
                    pid, "prepare_upload", **args, publish_at="2099-01-01T00:00:00Z"
                )
                review = item["review_id"]
                plan = await (await client.get(base + "/review/" + review)).json()
                assert plan["metadata"]["status"]["privacyStatus"] == "private"
                url = base + "/confirm/" + review
                assert (
                    await client.post(url, json={"confirm_upload": True})
                ).status == 400
                assert not sent
                if mutate:
                    with Path(out["path"]).open("ab") as f:
                        f.write(b"changed")
                body = {"review": plan, "confirm_upload": True}
                r = await client.post(url, json=body)
                assert r.status == (400 if mutate else 200), await r.text()
                assert (await client.post(url, json=body)).status == 400
                assert len(sent) == (0 if mutate else 2)
                sent.clear()
            assert call(pid, "channel_analytics", start="2026-01-01", end="2026-01-02")[
                "rows"
            ] == [[12, 7]]
            pr.set_enabled(pid, False)
            assert (await client.post(url, json=body)).status == 403
    finally:
        rt.close()


@pytest.mark.asyncio
async def test_home_voice_loop_is_core_while_avatar_production_stays_optional(tmp_path):
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        async with TestClient(TestServer(rt.build_app(serve_ui=False))) as client:
            production = await client.post("/v1/avatar/perform", json={})
            assert production.status == 403 and (await production.json())["code"] == "plugin_disabled"
            started = await client.post("/v1/avatar/loop/start", json={"character_id": "jaeger"})
            assert started.status == 200
            loop_id = (await started.json())["loop_id"]
            stopped = await client.post(f"/v1/avatar/loop/{loop_id}/stop")
            assert stopped.status == 200 and (await stopped.json())["state"] == "off"
    finally:
        rt.close()
