"""The Settings switch owns every YouTube production entry point."""

import pytest
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway import ModularGatewayRuntime
from jaeger_gateway.runtime_modules.tool_dispatcher import tools_for_workspace
from jaeger_gateway.workspace_extensions import call_extension_tool

PID = "youtube-director"
NAMES = {
    "youtube_studio",
    "youtube_watch_video",
    "youtube_analyze_video",
    "youtube_search",
    "youtube_research",
    "youtube_latest_playlist_video",
    "youtube_browse",
    "media_archive",
}


@pytest.mark.asyncio
async def test_settings_one_switch_for_studio(tmp_path, monkeypatch):
    from jaeger_gateway.runtime_modules.tool_browser_remote import (
        youtube_browse_session,
    )

    state = tmp_path / "state"
    ws = tmp_path / "second"
    ws.mkdir()
    rt = ModularGatewayRuntime(state_dir=state, workspace=tmp_path)
    try:
        app = rt.build_app(serve_ui=False)
        scoped = tools_for_workspace(rt, ws)

        def visible():
            return [
                {item["name"] for item in reg.list_tools()} & NAMES
                for reg in (rt.tools, scoped)
            ]

        async with TestClient(TestServer(app)) as client:

            async def status():
                response = await client.post(
                    "/v1/settings/read", json={"tab": "plugins"}
                )
                assert response.status == 200
                rows = (await response.json())["result"]["plugins"]
                return next((row for row in rows if row["key"] == PID), None)

            assert await status() is None
            assert visible() == [set(), set()]
            assert "youtube_studio" not in rt.modules.snapshot()["modules"]
            with pytest.raises(ValueError):
                rt.modules.set_module("youtube_studio", True)
            with pytest.raises(ValueError):
                rt.modules.update_many({"youtube_studio": True})
            assert (
                await client.post("/v1/plugins/install", json={"plugin_id": PID})
            ).status == 201
            assert (await status())["enabled"] is False
            assert visible() == [set(), set()]
            assert not rt.tools.execute(
                "extension_manage",
                {"action": "enable", "plugin_id": PID, "owner_approved": True},
            ).ok
            for method, url in [
                ("GET", "/v1/youtube/episodes"),
                ("GET", "/v1/youtube/tools"),
                ("POST", "/v1/youtube/research/plan"),
                ("POST", "/v1/youtube/playlist-kb/ingest"),
                ("POST", "/v1/youtube/playlist-kb/cleanup"),
                ("GET", "/v1/youtube/playlist-kb/status"),
                ("POST", "/v1/feed/items/x/promote"),
                ("GET", "/v1/media/archive"),
                ("POST", "/v1/media/archive"),
            ]:
                response = await client.request(method, url, json={})
                assert response.status == 403, (url, await response.text())
            assert (await client.get("/v1/feed")).status == 200
            for db in [
                "youtube_references",
                "youtube_studio",
                "media_archive",
                "director",
            ]:
                assert not (state / f"{db}.sqlite3").exists()
            enabled = await client.put(f"/v1/plugins/{PID}", json={"enabled": True})
            assert (await enabled.json())["plugin"]["loaded"]
            assert visible() == [NAMES, NAMES]
            assert (await status())["loaded"] is True
            assert set((await status())["tools"]) == {
                "episode",
                "capture_window",
                "study_video",
                "remix_plan",
                "cut_draft",
                "finish_video",
            }
            assert rt.modules.is_enabled("youtube_studio")
            created = await client.post(
                "/v1/youtube/episodes", json={"title": "Sorting robot"}
            )
            assert created.status == 201
            eid = (await created.json())["episode"]["episode_id"]
            url = f"/v1/youtube/episodes/{eid}/advance"
            assert (
                await client.post(
                    url, json={"stage": "ready_to_publish", "owner_approved": "false"}
                )
            ).status == 400
            assert (
                await client.post(
                    url, json={"stage": "ready_to_publish", "owner_approved": True}
                )
            ).status == 200
            saved = call_extension_tool(
                rt.plugin_runtime,
                PID,
                "episode",
                {
                    "action": "edit",
                    "episode_id": eid,
                    "script_md": "A new experiment",
                    "hook": "Can it sort paper?",
                    "title": "Sorting paper",
                },
            )
            assert saved["output"]["episode"]["owner_approved"] is False
            assert saved["output"]["episode"]["script_md"] == "A new experiment"
            assert (await client.get(f"/v1/youtube/episodes/{eid}/otio")).status == 200
            assert not call_extension_tool(
                rt.plugin_runtime,
                PID,
                "episode",
                {
                    "action": "advance",
                    "episode_id": eid,
                    "stage": "ready_to_publish",
                    "owner_approved": True,
                },
            )["ok"]
            assert rt.tools.execute("youtube_research", {"action": "library"}).ok
            monkeypatch.setattr(rt.youtube_browser_manager, "ensure_client", object)
            browser = youtube_browse_session(rt)
            assert not browser.stopped
            stale = scoped.get_spec("youtube_studio")
            assert stale is not None
            disabled = await client.put(f"/v1/plugins/{PID}", json={"enabled": False})
            assert not (await disabled.json())["plugin"]["loaded"]
            assert visible() == [set(), set()]
            assert not (await status())["enabled"]
            assert browser.stopped
            with pytest.raises(RuntimeError):
                rt._youtube_research_tool({"action": "library"})
            assert not stale.handler({"mode": "list"}).ok
            assert not scoped.execute("youtube_studio", {"mode": "list"}).ok
            assert (await client.get(f"/v1/youtube/episodes/{eid}/otio")).status == 403
            assert (await client.get("/v1/media/archive")).status == 403
            assert (await client.get("/v1/feed")).status == 200
            assert not rt.modules.is_enabled("youtube_studio")
            assert (
                await client.put(f"/v1/plugins/{PID}", json={"enabled": True})
            ).status == 200
            assert youtube_browse_session(rt) is not browser
            assert (await (await client.get("/v1/youtube/episodes")).json())[
                "episodes"
            ][0]["title"] == "Sorting paper"
            assert (await client.delete(f"/v1/plugins/{PID}")).status == 200
            assert await status() is None
            assert visible() == [set(), set()]
            assert (await client.get("/v1/youtube/episodes")).status == 403
    finally:
        rt.close()


@pytest.mark.asyncio
async def test_settings_missing_director_dependency_does_not_enable(
    tmp_path, monkeypatch
):
    import sys

    monkeypatch.setitem(sys.modules, "jaeger_youtube.director", None)
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        async with TestClient(TestServer(rt.build_app(serve_ui=False))) as client:
            assert (
                await client.post("/v1/plugins/install", json={"plugin_id": PID})
            ).status == 201
            result = await client.put(f"/v1/plugins/{PID}", json={"enabled": True})
            assert result.status == 400
            assert "jaeger-youtube" in (await result.json())["error"]
            plugin = rt.plugin_runtime.get_plugin(PID)
            assert not plugin["enabled"] and not plugin["loaded"]
            assert rt.tools.get_spec("youtube_studio") is None
            assert (await client.get("/v1/youtube/episodes")).status == 403
    finally:
        rt.close()
