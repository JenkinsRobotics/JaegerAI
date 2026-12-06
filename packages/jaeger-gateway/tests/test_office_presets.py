import json
import struct

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import GatewayAuthPolicy, GatewayStore, ModularGatewayRuntime, RunCoordinator, SessionEventHub
from jaeger_gateway.office_presets import inspect_office_asset, parse_preset
from jaeger_gateway.server import create_gateway_app
from jaeger_models import ReplayModel


def design():
    return {
        "version": 1, "name": "Coding lab", "default_view": "3d",
        "views": {
            "2d": {
                "layout": {"cols": 2, "rows": 1, "tiles": [0, 1], "furniture": [
                    {"id": "desk", "asset": "wood-desk", "col": 1, "row": 0},
                ]},
                "seats": {"coder": "desk"},
            },
            "3d": {
                "theme": "warm", "layout": {"scene": "coding-lab", "camera": {
                    "position": [1, 2, 3], "target": [0, 0, 0],
                }},
                "motion": {"working": "type"},
                "agent_motion": {"coder": {"idle": "stay-seated"}},
            },
        },
    }


def glb(scene):
    chunk = json.dumps(scene).encode()
    chunk += b" " * (-len(chunk) % 4)
    return struct.pack("<4sIII4s", b"glTF", 2, 20 + len(chunk), len(chunk), b"JSON") + chunk


def test_asset_loader_rejects_external_refs_and_symlinks(tmp_path):
    assets = tmp_path / "office-assets"
    assets.mkdir()
    (assets / "remote.glb").write_bytes(glb({"asset": {"version": "2.0"}, "images": [{"uri": "texture.png"}]}))
    with pytest.raises(ValueError, match="URI"):
        inspect_office_asset(tmp_path, "remote.glb")
    outside = tmp_path / "outside.glb"
    outside.write_bytes(glb({"asset": {"version": "2.0"}}))
    (assets / "symlink.glb").symlink_to(outside)
    with pytest.raises(ValueError, match="inside"):
        inspect_office_asset(tmp_path, "symlink.glb")


@pytest.mark.parametrize("change", [
    {"version": True}, {"default_view": "other"}, {"scripts": ["render()"]},
    {"views": {"3d": {"layout": {"scene": "../external.glb"}}}},
    {"views": {"3d": {"layout": {"scene": "office", "camera": {
        "position": [float("nan"), 0, 0], "target": [0, 0, 0],
    }}}}},
])
def test_preset_rejects_invalid_or_executable_data(change):
    with pytest.raises(ValueError):
        parse_preset({**design(), **change})


def test_shared_rules_preserve_legacy_defaults_but_can_be_overridden():
    legacy = parse_preset(design())
    assert legacy["motion"] == legacy["views"]["3d"]["motion"]
    assert legacy["agent_motion"] == legacy["views"]["3d"]["agent_motion"]
    shared = parse_preset({**legacy, "motion": {"queued": "wait-at-front"}, "agent_motion": {}})
    assert shared["motion"] == {"queued": "wait-at-front"}
    assert shared["agent_motion"] == {}
    assert shared["views"] == legacy["views"]


@pytest.mark.asyncio
async def test_owner_can_save_activate_and_reset_a_persistent_preset(tmp_path):
    database = tmp_path / "gateway.sqlite3"
    store, hub = GatewayStore(database), SessionEventHub()
    coord = RunCoordinator(store=store, hub=hub, executor=lambda *_: {"verdict": "complete"})
    auth = GatewayAuthPolicy(tokens={"owner-secret": "owner:test", "viewer-secret": "agent:test"})
    app = create_gateway_app(store=store, coordinator=coord, hub=hub, auth=auth)
    owner = {"Authorization": "Bearer owner-secret"}
    viewer = {"Authorization": "Bearer viewer-secret"}
    url = "/v1/office/presets"
    try:
        async with TestClient(TestServer(app)) as client:
            assert (await client.put(url + "/lab", headers=viewer, json=design())).status == 403
            assert (await client.put(url + "/lab", headers=owner, json=design())).status == 200
            response = await client.post(url + "/activate", headers=owner, json={"id": "lab"})
            assert (await response.json())["active_id"] == "lab"
            assert (await client.post(url + "/undo-activation", headers=viewer, json={})).status == 403
            undone = await client.post(url + "/undo-activation", headers=owner, json={})
            assert undone.status == 200 and (await undone.json())["active_id"] is None
            assert (await client.post(url + "/activate", headers=owner, json={"id": "lab"})).status == 200
            assert (await client.post(url + "/activate", headers=owner, json={"id": "missing"})).status == 404
            state = await (await client.get("/v1/office/state", headers=owner)).json()
            assert state["agents"] == [] and state["activePresetId"] == "lab"
    finally:
        coord.close()

    store, hub = GatewayStore(database), SessionEventHub()
    coord = RunCoordinator(store=store, hub=hub, executor=lambda *_: {"verdict": "complete"})
    restarted = create_gateway_app(store=store, coordinator=coord, hub=hub, auth=auth)
    try:
        async with TestClient(TestServer(restarted)) as client:
            presets = await (await client.get(url, headers=owner)).json()
            assert presets["active_id"] == "lab"
            assert presets["presets"][0]["agent_motion"]["coder"]["idle"] == "stay-seated"
            assert (await client.post(url + "/activate", headers=owner, json={"id": None})).status == 200
            presets = await (await client.get(url, headers=owner)).json()
            assert presets["active_id"] is None and presets["presets"][0]["name"] == "Coding lab"
    finally:
        coord.close()


def test_chat_tools_stage_changes_but_cannot_edit_active_preset(tmp_path):
    runtime = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        tool = runtime.tools.get_spec("office_preset_draft")
        assert tool is not None and not tool.read_only
        args = {"id": "lab", "preset": design()}
        assert tool.handler(args).ok
        assert runtime.store.active_office_preset_id() is None
        assert runtime.store.select_office_preset("lab")
        assert not tool.handler(args).ok
        assert tool.handler({**args, "id": "lab-draft"}).ok
        assert runtime.store.active_office_preset_id() == "lab"
    finally:
        runtime.close()


@pytest.mark.asyncio
async def test_chat_run_creates_a_draft_visible_to_office_clients(tmp_path):
    runtime = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    assets = tmp_path / "office-assets"
    assets.mkdir()
    model_bytes = glb({"asset": {"version": "2.0"}, "scene": 0, "scenes": [{}]})
    (assets / "lab.glb").write_bytes(model_bytes)
    preset = {**design(), "assets": {"coding-lab": "lab.glb"}}
    runtime.model = ReplayModel([
        {"content": "", "tool_calls": [{"id": "draft-1", "name": "office_preset_draft",
                                       "arguments": {"id": "lab", "preset": preset}}]},
        {"content": "I saved the Coding lab draft."},
    ])
    headers = {"Authorization": "Bearer owner-secret"}
    auth = GatewayAuthPolicy(tokens={"owner-secret": "owner:test"})
    try:
        async with TestClient(TestServer(runtime.build_app(serve_ui=False, auth=auth))) as client:
            session = await (await client.post("/v1/sessions", headers=headers, json={"title": "Office design"})).json()
            sid = session["session"]["session_id"]
            response = await client.post(f"/v1/sessions/{sid}/runs", headers=headers, json={
                "prompt": "Draft a warm coding lab where Coder stays seated when idle.",
                "wait": True,
            })
            assert response.status == 200
            presets = await (await client.get("/v1/office/presets", headers=headers)).json()
            assert presets["active_id"] is None
            assert presets["presets"][0]["views"]["3d"]["agent_motion"]["coder"]["idle"] == "stay-seated"
            asset = await client.get("/v1/office/presets/lab/assets/coding-lab", headers=headers)
            assert asset.status == 200 and asset.content_type == "model/gltf-binary"
            assert await asset.read() == model_bytes
    finally:
        runtime.close()


def test_office_undo_restores_previous_preset_without_losing_draft(tmp_path):
    db = tmp_path / "office.sqlite3"
    store = GatewayStore(db)
    store.save_office_preset("lab", design(), draft_only=True)
    store.save_office_preset("studio", design(), draft_only=True)
    assert store.active_office_preset_id() is None
    assert store.select_office_preset("lab")
    assert store.select_office_preset("studio")
    assert store.select_office_preset("studio")  # no-op preserves undo
    reopened = GatewayStore(db)
    assert reopened.office_presets()["can_undo_activation"]
    assert reopened.undo_office_activation() == {"active_id": "lab"}
    assert reopened.office_preset("studio") is not None
    assert reopened.undo_office_activation() is None
