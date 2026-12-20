"""Unit tests for Hermes-parity Mobile, Git, Local-Models, Providers, Profiles, and Webhooks APIs."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.routes_helpers import ACTOR_KEY, SCOPES_KEY
from jaeger_gateway.routes_hermes_mobile import register_hermes_mobile_routes
from jaeger_gateway.routes_hermes_parity import register_hermes_parity_routes


def _make_app(tmp_path: Path, repo_dir: Path, *, owner: bool = True) -> web.Application:
    @web.middleware
    async def auth_mw(request: web.Request, handler):
        if owner:
            request[ACTOR_KEY] = "owner:loopback"
            request[SCOPES_KEY] = frozenset({"*"})
        return await handler(request)

    def board_handler(action: str, payload: dict) -> dict:
        if action == "board_list":
            return {"ok": True, "items": [{"state": "working"}, {"state": "ready"}]}
        if action == "board_create":
            return {"ok": True, "created": payload}
        return {"ok": False}

    app = web.Application(middlewares=[auth_mw])
    register_hermes_mobile_routes(app, state_dir=tmp_path, autonomy_subagents_handler=board_handler)
    register_hermes_parity_routes(
        app, state_dir=tmp_path, default_repo=repo_dir, autonomy_subagents_handler=board_handler
    )
    return app


def _init_temp_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "dev"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@jaeger.local"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Jaeger Test"], cwd=repo, check=True)
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


@pytest.mark.asyncio
async def test_mobile_pair_queue_and_live_activity(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_temp_repo(repo)
    app = _make_app(tmp_path / "state", repo)
    async with TestClient(TestServer(app)) as client:
        r_pair = await client.post("/v1/mobile/pair", json={"name": "Matthew iPhone", "platform": "ios"})
        assert r_pair.status == 200
        dev_id = (await r_pair.json())["device"]["device_id"]

        r_enq = await client.post(
            f"/v1/mobile/devices/{dev_id}/requests",
            json={"tool": "mobile_location", "args": {"accuracy": "city"}},
        )
        assert r_enq.status == 200
        req_id = (await r_enq.json())["request"]["request_id"]

        r_pend = await client.get(f"/v1/mobile/devices/{dev_id}/pending")
        assert len((await r_pend.json())["requests"]) == 1

        r_res = await client.post(
            f"/v1/mobile/devices/{dev_id}/results/{req_id}",
            json={"result": {"city": "San Francisco"}},
        )
        assert r_res.status == 200
        assert (await r_res.json())["request"]["status"] == "completed"

        r_la = await client.get("/v1/mobile/live-activity")
        snap = (await r_la.json())["snapshot"]
        assert snap["active_bots"] == 1
        assert snap["queued_tasks"] == 1


@pytest.mark.asyncio
async def test_git_profiles_webhooks_and_hardware(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_temp_repo(repo)
    app = _make_app(tmp_path / "state", repo)
    async with TestClient(TestServer(app)) as client:
        r_st = await client.get("/v1/git/status")
        assert r_st.status == 200
        assert (await r_st.json())["branch"] == "dev"

        r_br = await client.get("/v1/git/branches")
        assert any(b["name"] == "dev" and b["current"] for b in (await r_br.json())["branches"])

        r_hw = await client.get("/v1/local-models/hardware")
        assert (await r_hw.json())["recommended_engine"] == "omlx"

        r_prof = await client.post("/v1/profiles/import", json={"name": "YouTube Editor", "specialty": "360 video"})
        assert r_prof.status == 200
        bid = (await r_prof.json())["profile"]["bot_id"]

        r_exp = await client.get(f"/v1/profiles/{bid}/export")
        assert r_exp.status == 200
        assert (await r_exp.json())["profile"]["name"] == "YouTube Editor"

        r_wh = await client.post("/v1/webhooks", json={"name": "youtube-upload-hook", "target_bot": bid})
        wh = (await r_wh.json())["webhook"]

        r_bad = await client.post(f"/v1/webhooks/{wh['webhook_id']}/trigger", headers={"X-Jaeger-Webhook-Secret": "wrong"})
        assert r_bad.status == 403

        r_ok = await client.post(
            f"/v1/webhooks/{wh['webhook_id']}/trigger",
            headers={"X-Jaeger-Webhook-Secret": wh["secret"]},
            json={"title": "Process new 360 clip"},
        )
        assert r_ok.status == 200
        assert (await r_ok.json())["trigger"]["trigger_count"] == 1
