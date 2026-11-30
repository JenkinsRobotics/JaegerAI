"""Regression tests for chat photo vision (no ResourceGovernor deadlock), disk persistence, and re-inspection."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any
from unittest.mock import patch

import aiohttp.test_utils
import pytest

from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.stream import SessionEventHub
from jaeger_models.router import ReplayModel
from jaeger_orchestration.governor import PriorityTier

# Minimal valid 1x1 PNG bytes
_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8/5+hHgAHggJ/PchI7wAAAABJRU5ErkJggg=="
)
_TINY_PNG_B64 = base64.b64encode(_TINY_PNG).decode("ascii")


def _make_local_model(n_turns: int = 3) -> ReplayModel:
    return ReplayModel(
        [{"content": "I saw the screenshot clearly.", "tool_calls": []} for _ in range(n_turns)],
        model_id="qwen3.5:9b",
    )


def test_execute_turn_describes_images_before_acquiring_local_chat_slot(tmp_path: Path) -> None:
    """Vision must run BEFORE local chat acquires the heavy slot so local & Jev routing never self-deadlock."""
    model = _make_local_model()
    rt = ModularGatewayRuntime(workspace=tmp_path, state_dir=tmp_path / "state")
    rt.model = model
    try:
        rt.store.create_session(session_id="sess_vision_test", title="Vision test")
        hub = SessionEventHub()
        gen = hub.open_generation("sess_vision_test")

        seen_calls: list[dict[str, Any]] = []

        def _fake_vision(*, b64_image: str, prompt: str, keep_alive: Any = 0, num_predict: int = 360, timeout_s: int = 90):
            # At the moment vision runs, the heavy slot must be owned by chat-images, NOT the chat model!
            snap = rt.governor.snapshot()["active_heavy_model"]
            assert snap is not None
            assert snap["owner_tag"] == "chat-images"
            seen_calls.append({"keep_alive": keep_alive, "prompt": prompt, "b64_len": len(b64_image)})
            return ("qwen3-vl:8b-instruct", "A dark mobile screen showing a small Pill-Bot avatar above chat bubbles.")

        with patch.object(rt, "_call_ollama_vision", side_effect=_fake_vision):
            res = rt._execute_turn(
                "sess_vision_test",
                "Can you see what is wrong with the avatar size?",
                gen,
                hub,
                images=[_TINY_PNG_B64],
            )

        assert res["verdict"] == "complete"
        assert len(seen_calls) == 1
        assert seen_calls[0]["keep_alive"] == 0  # must immediately unload vision model before local chat loads
        assert "avatar size" in seen_calls[0]["prompt"]
        # Chat model received the real vision description, NEVER "vision slot busy"
        user_msgs = [m["content"] for m in model.calls[-1]["messages"] if m["role"] == "user"]
        joined = "\n".join(str(x) for x in user_msgs)
        assert "small Pill-Bot avatar" in joined
        assert "vision slot busy" not in joined
        # Heavy slot must be cleanly released after the turn
        assert rt.governor.snapshot()["active_heavy_model"] is None
    finally:
        rt.close()


def test_inspect_saved_image_allows_uploads_and_yields_own_session_slot(tmp_path: Path) -> None:
    """`inspect_image` can re-read saved chat uploads even mid-turn while the session holds the chat heavy slot."""
    model = _make_local_model()
    rt = ModularGatewayRuntime(workspace=tmp_path, state_dir=tmp_path / "state")
    rt.model = model
    try:
        uploads_dir = rt.state_dir / "uploads" / "sess_retry"
        uploads_dir.mkdir(parents=True, exist_ok=True)
        img_path = uploads_dir / "1796030000_img_1.png"
        img_path.write_bytes(_TINY_PNG)

        # Simulate an active local chat turn holding the heavy slot for sess_retry
        ok, _ = rt.governor.acquire_heavy_model("qwen3.5:9b", tier=PriorityTier.OWNER_WORK, owner_tag="sess_retry")
        assert ok

        from jaeger_gateway.coordinator import ACTIVE_RUN_CONTEXT

        token = ACTIVE_RUN_CONTEXT.set({"session_id": "sess_retry"})
        try:
            with patch.object(
                rt,
                "_call_ollama_vision",
                return_value=("qwen3-vl:8b-instruct", "Verified saved upload: 1x1 pixel test PNG."),
            ) as mocked:
                out = rt._inspect_saved_image(path=str(img_path), prompt="Look closely at the uploaded screenshot")
                assert out["ok"] is True
                assert "Verified saved upload" in out["observation"]
                assert mocked.call_args.kwargs["keep_alive"] == 0
        finally:
            ACTIVE_RUN_CONTEXT.reset(token)

        # After inspect_image completes, the session's chat lease must be cleanly restored
        snap = rt.governor.snapshot()["active_heavy_model"]
        assert snap is not None
        assert snap["model_id"] == "qwen3.5:9b"
        assert snap["owner_tag"] == "sess_retry"
        rt.governor.release_heavy_model("qwen3.5:9b")
    finally:
        rt.close()


@pytest.mark.asyncio
async def test_submit_run_persists_images_to_disk_and_exposes_paths_for_retry(tmp_path: Path) -> None:
    """Attached images submitted over HTTP are persisted under uploads/<sid>/, stored on message metadata,
    formatted as Nexus thumbnail URLs, and referenced in subsequent turns so 'try again' works."""
    model = _make_local_model()
    rt = ModularGatewayRuntime(workspace=tmp_path, state_dir=tmp_path / "state")
    rt.model = model
    try:
        rt.store.create_session(session_id="sess_persist", title="Persist test")
        app = rt.build_app()

        async with aiohttp.test_utils.TestClient(aiohttp.test_utils.TestServer(app)) as client:
            with patch.object(
                rt,
                "_call_ollama_vision",
                return_value=("qwen3-vl:8b-instruct", "A blue square test image."),
            ):
                resp = await client.post(
                    "/v1/sessions/sess_persist/runs",
                    json={"prompt": "", "images": [f"data:image/png;base64,{_TINY_PNG_B64}"], "wait": True},
                )
                assert resp.status == 200
                data = await resp.json()
                assert data["ok"] is True
                assert len(data["images"]) == 1
                saved_path = Path(data["images"][0]["path"])
                assert saved_path.is_file()
                assert (rt.state_dir / "uploads").resolve() in saved_path.resolve().parents
                assert saved_path.read_bytes() == _TINY_PNG

                # Verify stored message metadata carries the persisted image record
                msgs = rt.store.list_messages("sess_persist", latest=True, limit=10)
                user_rows = [m for m in msgs if m["role"] == "user"]
                assert len(user_rows) == 1
                meta_imgs = user_rows[0]["metadata"].get("images") or []
                assert len(meta_imgs) == 1
                assert meta_imgs[0]["path"] == str(saved_path)

                # Verify Nexus history formatter turns metadata.images into renderable /agent/upload/... thumbnails
                from jaeger_ai.interfaces.nexus.gateway import Bridge

                formatted = Bridge._format_rows(user_rows)
                assert formatted[0]["pics"] == [f"/agent/upload/sess_persist/{saved_path.name}"]

                # Now send a follow-up turn ("try again") with NO new images and verify the chat model sees the saved path!
                resp2 = await client.post(
                    "/v1/sessions/sess_persist/runs",
                    json={"prompt": "try again and look at that picture", "wait": True},
                )
                assert resp2.status == 200

                followup_msgs = model.calls[-1]["messages"]
                history_text = "\n".join(str(m.get("content") or "") for m in followup_msgs)
                assert str(saved_path) in history_text
                assert "inspect_image" in history_text
    finally:
        rt.close()
