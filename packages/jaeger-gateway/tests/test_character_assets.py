"""Prove a named model actually makes it from the Gateway to the renderer."""
import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_cognition.characters import CharacterStore
from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app
from jaeger_gateway.auth import GatewayAuthPolicy


@pytest.mark.asyncio
async def test_card_urls_only_and_owner_scope(tmp_path):
    packs = tmp_path / "avatars" / "packs"
    folder = packs / "sample"
    assets = folder / "sources" / "local"
    assets.mkdir(parents=True)
    model = assets / "model.vrm"
    model.write_bytes(b"glTFfixture")
    (assets / "other.vrm").write_bytes(b"private")
    (folder / "avatar.yaml").write_text("""avatar: sample
default_profile: main
profiles:
  main:
    character:
      identity: {name: Sample}
default_representation: model
representations:
  model:
    root: sources/local
    presentation:
      render: {adapter: nori-vrm, asset: model.vrm}
""")
    cards = CharacterStore(tmp_path, pack_dirs=[packs])
    url = cards.list_cards()[0].model_url
    assert url == "/avatars/sample/sources/local/model.vrm"
    store = GatewayStore(tmp_path / "gateway.sqlite")
    hub = SessionEventHub()
    coord = RunCoordinator(store=store, hub=hub, executor=lambda *args: {})
    app = create_gateway_app(store=store, coordinator=coord, hub=hub,
                             character_asset=cards.resolve_avatar_file,
                             auth=GatewayAuthPolicy(tokens={"sample": "owner:loopback", "other": "agent:test"},
                                                    allow_loopback_unauthenticated=False))
    async with TestClient(TestServer(app)) as client:
        headers = {"Authorization": "Bearer sample"}
        response = await client.get(url, headers=headers)
        assert response.status == 200 and await response.read() == b"glTFfixture"
        assert (await client.get(url, headers={"Authorization": "Bearer other"})).status in (401, 403, 404)
        for rel in ("other.vrm", "../../avatar.yaml"):
            assert (await client.get(url.replace("model.vrm", rel), headers=headers)).status == 404
        model.unlink()
        model.symlink_to(assets / "other.vrm")
        assert (await client.get(url, headers=headers)).status == 404
