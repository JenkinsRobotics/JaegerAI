"""Tests for iOS image/attachment submission and live YouTube/web link resolution."""

from __future__ import annotations

import base64
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from jaeger_gateway.canonical_ws_helpers import _decode_validated_image
from jaeger_gateway.contracts import ContractValidationError
from jaeger_gateway.link_context import _is_public_url, enrich_prompt_with_links, extract_http_urls
from jaeger_gateway.phone_protocol import phone_params

_TINY_PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 24).decode("ascii")
_TINY_WEBP = base64.b64encode(b"RIFF\x18\x00\x00\x00WEBP" + b"\x00" * 16).decode("ascii")


def test_phone_params_accepts_ios_images_and_attachments() -> None:
    # Image + text
    out = phone_params(
        "prompt.submit",
        {
            "session_id": "sess_1",
            "text": "What is in this screenshot?",
            "images": [f"data:image/png;base64,{_TINY_PNG}"],
        },
    )
    assert out["prompt"] == "What is in this screenshot?"
    assert len(out["images"]) == 1

    # Image-only message (empty text) synthesizes a clean prompt
    out_img_only = phone_params(
        "prompt.submit",
        {
            "session_id": "sess_1",
            "text": "",
            "hosted_images": [{"data_base64": _TINY_PNG, "mime_type": "image/png"}],
        },
    )
    assert out_img_only["prompt"]
    assert out_img_only["images"] == [_TINY_PNG]

    # Attachment with image mime promotes into images for vision pipeline
    out_att = phone_params(
        "prompt.submit",
        {
            "session_id": "sess_1",
            "text": "Check this photo",
            "attachments": [{"filename": "photo.webp", "mime": "image/webp", "data_base64": _TINY_WEBP}],
        },
    )
    assert out_att["images"] == [_TINY_WEBP]

    # Voice turns are supported on phone pairing; forged internal hosted_task options still fail closed
    out_voice = phone_params("prompt.submit", {"session_id": "sess_1", "text": "hi", "voice_turn": True})
    assert out_voice["prompt"] == "hi"
    with pytest.raises(ContractValidationError):
        phone_params("prompt.submit", {"session_id": "sess_1", "text": "hi", "hosted_task": {"room_id": "r1"}})


def test_decode_validated_image_supports_png_and_webp() -> None:
    png = _decode_validated_image(f"data:image/png;base64,{_TINY_PNG}")
    webp = _decode_validated_image(_TINY_WEBP)
    assert png.mime == "image/png" and png.ext == "png"
    assert webp.mime == "image/webp" and webp.ext == "webp"


def test_link_context_ssrf_blocks_loopback_and_enriches_youtube() -> None:
    assert _is_public_url("http://127.0.0.1:33418/health") is False
    assert _is_public_url("http://localhost:9120/api/status") is False
    assert _is_public_url("file:///etc/passwd") is False

    url = "https://youtube.com/playlist?list=PLDbzp3szLULMT80cBch4-kCW_zyEKF6nE"
    assert extract_http_urls(f"Can you check {url}?") == [url]

    fake_yt = MagicMock(
        returncode=0,
        stdout='{"_type":"playlist","title":"Ares","uploader":"Matthew","playlist_count":4983,"entries":[{"id":"v1","title":"Video 1"}]}',
    )
    with (
        patch("jaeger_gateway.link_context._is_public_url", return_value=True),
        patch("jaeger_gateway.link_context._find_yt_dlp", return_value="/opt/homebrew/bin/yt-dlp"),
        patch("subprocess.run", return_value=fake_yt),
    ):
        enriched = enrich_prompt_with_links(f"Check {url}")
    assert "<untrusted_link_context>" in enriched
    assert "Title: Ares" in enriched
    assert "Playlist video count: 4983" in enriched


def test_roomlink_peer_turn_uses_agent_loop_with_tools(tmp_path: Path) -> None:
    from jaeger_gateway.phone_api_roomlink import _run_jaeger_peer_turn

    captured: dict[str, object] = {}

    class _FakeLoop:
        def __init__(self, *, model, tools, memory, system_prompt, workspace, verify_after_edit):
            captured["tool_names"] = [t["name"] for t in tools.list_tools()]
            captured["workspace"] = workspace

        def run_turn(self, prompt: str, *, max_steps: int, max_tool_calls: int) -> dict[str, str]:
            captured["prompt"] = prompt
            return {"content": "Verified with Jaeger tools."}

    with (
        patch("jaeger_models.build_default_model", return_value=MagicMock()),
        patch("jaeger_loop.AgentLoop", _FakeLoop),
    ):
        reply = _run_jaeger_peer_turn("Check workspace files", tmp_path)

    assert reply == "Verified with Jaeger tools."
    names = captured["tool_names"]
    assert isinstance(names, list) and "read_file" in names and "web_fetch" in names and "shell" in names

