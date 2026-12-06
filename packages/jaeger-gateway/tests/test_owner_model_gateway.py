import json

import pytest

from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_models import ReplayModel


@pytest.mark.asyncio
async def test_owner_profile_access_and_main_chat_context(tmp_path):
    from aiohttp.test_utils import TestClient, TestServer

    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    owner = {"Authorization": "Bearer fixture-owner"}
    agent = {"Authorization": "Bearer fixture-agent"}
    auth = GatewayAuthPolicy(tokens={"fixture-owner": "owner:loopback", "fixture-agent": "agent:reader"})
    profile = "/v1/identity/owner-profile"
    main_chat = rt.store.main_chat_session()["session_id"]

    try:
        async with TestClient(TestServer(rt.build_app(auth=auth))) as client:
            identity = await client.get("/v1/identity", headers=owner)
            assert identity.status == 200
            assert (await client.get(profile, headers=agent)).status == 403
            assert (await client.put(profile, headers=agent, json={"learning": True})).status == 403
            assert (await client.delete(profile + "?all=true", headers=agent)).status == 403
            assert (await client.put(profile, headers=owner, json={"learning": True})).status == 200
            for key, marker, share in (("hidden", "private-fixture-marker", False), ("shared", "shared-fixture-marker", True)):
                res = await client.put(profile, headers=owner, json={
                    "key": key, "category": "preferences", "value": marker, "use_in_chat": share,
                })
                assert res.status == 200, await res.text()
            rt.model = ReplayModel([{"content": "Noted."}])
            res = await client.post(f"/v1/sessions/{main_chat}/runs", headers=owner, json={
                "prompt": "I prefer examples with numbers.", "wait": True, "request_id": "owner-reported",
            })
            assert res.status == 200
            sent = json.dumps(rt.model.calls[0]["messages"])
            assert "shared-fixture-marker" in sent and "private-fixture-marker" not in sent
            assert "Owner modeling:" in sent
            review = await client.get(profile, headers=owner)
            data = await review.json()
            assert review.headers["Cache-Control"] == "no-store"
            assert data["forecast"]["sample_size"] == 0
            assert all(b["probability"] is None for b in data["forecast"]["branches"])
            report = next(p for p in data["profile"]["entries"] if p["status"] == "reported")
            assert report["source"]["session_id"] == main_chat
            assert report["value"] == "I prefer examples with numbers."
            generic = await client.get("/v1/identity", headers=owner)
            assert "-fixture-marker" not in await generic.text()
            rt.governor.begin_owner_work("fixture")
            try:
                assert rt._owner_plan_forecast()["budget_units"] == 0
            finally:
                rt.governor.end_owner_work()
            res = await client.delete(profile + "?all=true", headers=owner)
            assert res.status == 200
            assert (await res.json())["profile"] == {"learning": False, "entries": []}
    finally:
        rt.close()


@pytest.mark.parametrize("pressure, budget", [("nominal", 2), ("elevated", 1), ("high", 0), ("unknown", 0)])
def test_forecast_reads_host_pressure_and_keeps_owner_priority(tmp_path, monkeypatch, pressure, budget):
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    rt.initiative.update_config(enabled=True, auto_goal_mode="balanced")
    monkeypatch.setattr(rt.sysmon, "snapshot_payload", lambda **kw: {"current": {"pressure_level": pressure}})
    monkeypatch.setattr(rt.governor, "snapshot", lambda: {"idle_life_allowed_now": True, "estop_active": False})
    try:
        assert rt._owner_plan_forecast()["budget_units"] == budget
        monkeypatch.setattr(rt.governor, "snapshot", lambda: {
            "idle_life_allowed_now": True, "estop_active": True, "active_heavy_model": {"tier": "OWNER_WORK"},
        })
        assert rt._owner_plan_forecast()["budget_units"] == 0
    finally:
        rt.close()


@pytest.mark.asyncio
async def test_owner_timeline_and_location_telemetry_endpoints(tmp_path):
    from aiohttp.test_utils import TestClient, TestServer

    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    owner = {"Authorization": "Bearer fixture-owner"}
    agent = {"Authorization": "Bearer fixture-agent"}
    auth = GatewayAuthPolicy(tokens={"fixture-owner": "owner:loopback", "fixture-agent": "agent:reader"})

    try:
        async with TestClient(TestServer(rt.build_app(auth=auth))) as client:
            # Fail closed for non-owner tokens
            assert (await client.get("/v1/identity/timeline", headers=agent)).status == 403
            assert (await client.post("/v1/identity/telemetry/location", headers=agent, json={"place": "Office", "event": "enter"})).status == 403

            # OwnTracks-compatible transition ingest + timeline query + routine synthesis
            r_in = await client.post(
                "/v1/identity/telemetry/location",
                headers=owner,
                json={"_type": "transition", "desc": "Office", "event": "enter", "lat": 34.05, "lon": -118.25},
            )
            assert r_in.status == 200
            assert (await r_in.json())["place"] == "Office"

            tl = await client.get("/v1/identity/timeline?hours=24", headers=owner)
            assert tl.status == 200
            tl_body = await tl.json()
            assert tl_body["ok"] is True
            assert any(t["place"] == "Office" for t in tl_body["place_transitions"])

            synth = await client.post("/v1/identity/routines/synthesize", headers=owner, json={"days": 14})
            assert synth.status == 200
            assert (await synth.json())["ok"] is True

            # Built-in owner_timeline agent tool is registered and works
            tool_res = rt._owner_timeline_tool({"action": "routines"})
            assert tool_res["ok"] is True
    finally:
        rt.close()
