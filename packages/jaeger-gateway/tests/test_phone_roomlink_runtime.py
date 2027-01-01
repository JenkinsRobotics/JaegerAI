"""Tests for RoomLink rolling history, artifact text-link preservation, and YouTube tool registration."""

from __future__ import annotations

import base64
from pathlib import Path

from jaeger_gateway.phone_api_state import PhoneBridgeState
from jaeger_gateway.phone_roomlink_runtime import (
    build_room_prompt_with_history,
    extract_artifact_text_links,
    record_room_turn,
    register_roomlink_extra_tools,
)
from jaeger_tools import ToolRegistry

_TINY_PNG_B64 = base64.b64encode(
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
).decode("ascii")


def test_roomlink_history_preserves_context_on_retry(tmp_path: Path) -> None:
    state = PhoneBridgeState(tmp_path)
    room_id = "room-abc"
    record_room_turn(state, room_id, "room", "Build the best on-device VTuber studio.")
    record_room_turn(state, room_id, "jaeger", "Starting build in Jaeger Workspace/Jaeger Stage.")

    prompt = build_room_prompt_with_history(
        state,
        room_id,
        "@jaeger try again",
        body={},
        artifact_links=[],
    )
    assert "[Recent Group Chat History]" in prompt
    assert "Build the best on-device VTuber studio." in prompt
    assert "[Current Turn]\n@jaeger try again" in prompt


def test_roomlink_attachments_become_clickable_text_links(tmp_path: Path) -> None:
    body = {
        "attachments": [
            {"name": "shot.png", "mime": "image/png", "data": _TINY_PNG_B64},
            {"name": "demo.mp4", "url": "https://example.com/demo.mp4"},
        ]
    }
    links = extract_artifact_text_links(body, state_dir=tmp_path, room_id="room-media")
    assert len(links) == 2
    assert links[0].startswith("[shot.png](file://")
    assert links[1] == "[demo.mp4](https://example.com/demo.mp4)"
    saved_files = list((tmp_path / "roomlink-artifacts" / "room-media").glob("*shot.png"))
    assert len(saved_files) == 1
    assert saved_files[0].read_bytes().startswith(b"\x89PNG")


def test_roomlink_registers_youtube_tools(tmp_path: Path) -> None:
    registry = ToolRegistry(workspace=tmp_path, name="test_roomlink")
    from jaeger_gateway import ModularGatewayRuntime

    register_roomlink_extra_tools(registry, state_dir=tmp_path)
    assert registry.get_spec("youtube_latest_playlist_video") is None
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        rt.plugin_runtime.install("youtube-director")
        assert rt.plugin_runtime.set_enabled("youtube-director", True)["loaded"]
        register_roomlink_extra_tools(registry, state_dir=rt.state_dir, runtime=rt)
        assert registry.get_spec("youtube_latest_playlist_video") is not None
        assert registry.get_spec("youtube_search") is not None
        rt.plugin_runtime.set_enabled("youtube-director", False)
        assert registry.get_spec("youtube_latest_playlist_video") is None
    finally:
        rt.close()
