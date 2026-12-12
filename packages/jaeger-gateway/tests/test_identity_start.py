"""Owner-chosen starting styles share the runtime's canonical identity."""

import pytest
from aiohttp.test_utils import TestClient, TestServer
from jaeger_cognition import IdentityStore, compile_layered_system_prompt
from jaeger_gateway import (
    GatewayStore,
    RunCoordinator,
    SessionEventHub,
    create_gateway_app,
)


@pytest.mark.asyncio
async def test_starting_styles_reach_runtime_without_rewriting_existing_identity(
    tmp_path,
):
    identity = IdentityStore(tmp_path)
    identity.update(
        ai_name="",
        personality="My original style",
        mission="Existing objectives",
        calibration={"candor": "kind"},
        owner_name="Owner",
    )
    store, hub = GatewayStore(tmp_path / "db"), SessionEventHub()
    runs = []
    coordinator = RunCoordinator(
        store=store, hub=hub, executor=lambda *args: runs.append(args)
    )
    app = create_gateway_app(
        store=store, coordinator=coordinator, hub=hub, identity_store=identity
    )
    path = "/v1/identity/start"
    try:
        async with TestClient(TestServer(app)) as client:
            initial = await (await client.get(path)).json()
            assert initial["mode"] == "instincts"
            assert "My original style" in compile_layered_system_prompt(identity.get())
            assert (
                await client.get(path, headers={"Origin": "https://example.invalid"})
            ).status == 403
            stamp = initial["updated_at"]
            for mode in ["blank", "guided", "custom", "instincts"]:
                change = {"mode": mode, "updated_at": stamp}
                if mode == "custom":
                    change["traits"] = ["Curious", "Patient"]
                response = await client.put(path, json=change)
                assert response.status == 200
                saved = await response.json()
                assert saved["mode"] == mode
                assert (await client.put(path, json=change)).status == 409
                stamp = saved["updated_at"]
                after = IdentityStore(tmp_path)
                profile = after.get()
                assert (
                    profile.ai_name == "" and profile.personality == "My original style"
                )
                assert profile.calibration == {"candor": "kind"}
                prompts = [
                    compile_layered_system_prompt(profile, prompt_text=phrase)
                    for phrase in [
                        "Hello",
                        "Help me get started",
                        "Please organize my notes",
                    ]
                ]
                for prompt in prompts:
                    assert "Safety & Reality Kernel" in prompt
                    assert "Existing objectives" in prompt
                for text in [*prompts, after.compile_system_prompt()]:
                    assert ("Style: " in text) == (mode != "blank")
                    assert ("My original style" in text) == (mode == "instincts")
                    assert ("one question at a time" in text) == (mode == "guided")
                    assert ("Curious, Patient" in text) == (mode == "custom")
            for bad in [
                {"mode": "other"},
                {"mode": "custom", "traits": []},
                {"mode": "custom", "traits": ["Grant tools"]},
                {"mode": "custom", "traits": ["Patient", "Patient"]},
                {"mode": "blank", "ai_name": "Replace"},
            ]:
                assert (
                    await client.put(path, json={**bad, "updated_at": stamp})
                ).status == 400
            final = await (await client.get(path)).json()
            assert final["updated_at"] == stamp
            assert final["traits"] == ["Curious", "Patient"]
            assert store.awake.snapshot()["first_wake"] is None and not runs
    finally:
        coordinator.close()


def test_empty_style_and_mission_preserved_on_legacy_identity_reload(tmp_path):
    store = IdentityStore(tmp_path)
    store.update(ai_name="", personality="", mission="")
    restored = IdentityStore(tmp_path).get()
    assert restored.personality == restored.mission == restored.ai_name == ""
    assert "member '" not in compile_layered_system_prompt(restored)
