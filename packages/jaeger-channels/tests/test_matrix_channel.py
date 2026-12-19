"""Unit tests for the Matrix Client-Server API v3 channel adapter, poller, and config wiring (H51)."""

from __future__ import annotations

import asyncio
import io
import json
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from jaeger_channels import (
    ChannelConfigError,
    ChannelConfigStore,
    ChannelHub,
    ChannelIngressSupervisor,
    MatrixChannelPoller,
    SUPPORTED_CHANNELS,
    build_matrix_adapter,
)
from jaeger_channels.webhook import WebhookConfigError


class _FakeResponse:
    def __init__(self, status: int, body: dict[str, Any]) -> None:
        self.status = status
        self._raw = json.dumps(body).encode("utf-8")

    def read(self, _n: int = -1) -> bytes:
        return self._raw

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *args: Any) -> None:
        return None


def test_matrix_in_supported_channels() -> None:
    assert "matrix" in SUPPORTED_CHANNELS


def test_build_matrix_adapter_validates_config_and_room_id() -> None:
    with pytest.raises((ChannelConfigError, WebhookConfigError, ValueError)):
        build_matrix_adapter("ftp://matrix.example.org", "syt_tok_1234567890")
    with pytest.raises((ChannelConfigError, WebhookConfigError, ValueError)):
        build_matrix_adapter("https://matrix.example.org", "   ")

    adapter = build_matrix_adapter("https://matrix.example.org", "syt_tok_1234567890")
    for bad in ("", "not-a-room", "!room/../../evil:example.org", "!room:example.org\nX-Inject: 1"):
        res = adapter(bad, "hello")
        assert res["delivered"] is False
        assert res["error"] == "invalid_matrix_room_id"


def test_build_matrix_adapter_sends_put_and_redacts_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[dict[str, Any]] = []

    class _FakeOpener:
        def open(self, req: Any, timeout: float = 10.0) -> _FakeResponse:
            captured.append({
                "url": req.full_url,
                "method": req.get_method(),
                "auth": req.get_header("Authorization"),
                "body": json.loads(req.data.decode("utf-8")),
                "timeout": timeout,
            })
            return _FakeResponse(200, {"event_id": "$evt_42"})

    monkeypatch.setattr("jaeger_channels.adapters._safe_opener", lambda: _FakeOpener())
    adapter = build_matrix_adapter("https://matrix.example.org/", "syt_secret_token_999")
    res = adapter("!ops:matrix.example.org", "Status green")
    assert res == {"delivered": True, "http_status": 200, "event_id": "$evt_42"}
    assert len(captured) == 1
    assert captured[0]["method"] == "PUT"
    assert "/_matrix/client/v3/rooms/%21ops%3Amatrix.example.org/send/m.room.message/" in captured[0]["url"]
    assert captured[0]["auth"] == "Bearer syt_secret_token_999"
    assert captured[0]["body"] == {"msgtype": "m.text", "body": "Status green"}

    class _ErrOpener:
        def open(self, req: Any, timeout: float = 10.0) -> _FakeResponse:
            raise urllib.error.HTTPError(
                req.full_url, 403, "Forbidden syt_secret_token_999", hdrs={}, fp=io.BytesIO(b"")
            )

    monkeypatch.setattr("jaeger_channels.adapters._safe_opener", lambda: _ErrOpener())
    err_adapter = build_matrix_adapter("https://matrix.example.org", "syt_secret_token_999")
    err_res = err_adapter("!ops:matrix.example.org", "hi")
    assert err_res == {"delivered": False, "http_status": 403, "error": "http_error"}
    assert "syt_secret_token_999" not in json.dumps(err_res)


def test_matrix_channel_hub_outbox_delivery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class _OkOpener:
        def open(self, req: Any, timeout: float = 10.0) -> _FakeResponse:
            return _FakeResponse(200, {"event_id": "$evt_hub_1"})

    monkeypatch.setattr("jaeger_channels.adapters._safe_opener", lambda: _OkOpener())
    hub = ChannelHub(tmp_path / "channels.db")
    hub.register_adapter("matrix", build_matrix_adapter("https://matrix.example.org", "syt_hub_tok_123456"))
    msg = hub.enqueue(channel="matrix", recipient="!ops:matrix.example.org", body="Deploy verified", approved=False)
    assert msg.status == "queued_for_approval"
    sent = hub.approve_delivery(msg.message_id)
    assert sent.status == "sent"
    assert sent.receipt.get("delivered") is True
    assert sent.receipt.get("event_id") == "$evt_hub_1"


def test_matrix_poller_sync_filtering_and_dedup(monkeypatch: pytest.MonkeyPatch) -> None:
    seen_urls: list[str] = []
    batches = [
        {
            "next_batch": "s100_1",
            "rooms": {
                "join": {
                    "!allowed:example.org": {
                        "timeline": {
                            "events": [
                                {
                                    "type": "m.room.message",
                                    "event_id": "$e_self",
                                    "sender": "@jaeger:example.org",
                                    "content": {"msgtype": "m.text", "body": "own echo"},
                                },
                                {
                                    "type": "m.room.message",
                                    "event_id": "$e_unauth",
                                    "sender": "@stranger:example.org",
                                    "content": {"msgtype": "m.text", "body": "ignore me"},
                                },
                                {
                                    "type": "m.room.message",
                                    "event_id": "$e_ok",
                                    "sender": "@matthew:example.org",
                                    "content": {"msgtype": "m.text", "body": "Check status"},
                                },
                                {
                                    "type": "m.room.message",
                                    "event_id": "$e_img",
                                    "sender": "@matthew:example.org",
                                    "content": {"msgtype": "m.image", "body": "pic.png"},
                                },
                            ]
                        }
                    },
                    "!other:example.org": {
                        "timeline": {
                            "events": [
                                {
                                    "type": "m.room.message",
                                    "event_id": "$e_other_room",
                                    "sender": "@matthew:example.org",
                                    "content": {"msgtype": "m.text", "body": "wrong room"},
                                }
                            ]
                        }
                    },
                }
            },
        },
        {
            "next_batch": "s100_2",
            "rooms": {
                "join": {
                    "!allowed:example.org": {
                        "timeline": {
                            "events": [
                                {
                                    "type": "m.room.message",
                                    "event_id": "$e_ok",
                                    "sender": "@matthew:example.org",
                                    "content": {"msgtype": "m.text", "body": "Check status"},
                                }
                            ]
                        }
                    }
                }
            },
        },
    ]

    class _SyncOpener:
        def open(self, req: Any, timeout: float = 15.0) -> _FakeResponse:
            seen_urls.append(req.full_url)
            return _FakeResponse(200, batches.pop(0))

    monkeypatch.setattr("jaeger_channels.adapters._safe_opener", lambda: _SyncOpener())
    received: list[tuple[Any, ...]] = []

    async def on_msg(*args: Any) -> None:
        received.append(args)

    poller = MatrixChannelPoller(
        "https://matrix.example.org",
        "syt_sync_tok_123456",
        on_message=on_msg,
        room_ids=["!allowed:example.org"],
        allowed_senders={"@matthew:example.org"},
        bot_user_id="@jaeger:example.org",
        auto_reply_owner=True,
    )

    n1 = asyncio.run(poller.poll_once())
    n2 = asyncio.run(poller.poll_once())
    assert n1 == 1
    assert n2 == 0
    assert received == [("matrix", "!allowed:example.org", "$e_ok", "@matthew:example.org", "Check status", True)]
    assert "since=" not in seen_urls[0]
    assert "since=s100_1" in seen_urls[1]


def test_channel_config_store_matrix_env_and_redacted_summary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAEGER_MATRIX_HOMESERVER_URL", "https://matrix.example.org")
    monkeypatch.setenv("JAEGER_MATRIX_ACCESS_TOKEN", "syt_super_secret_matrix_token")
    monkeypatch.setenv("JAEGER_MATRIX_BOT_USER_ID", "@jaeger:example.org")
    monkeypatch.setenv("JAEGER_MATRIX_ROOM_IDS", "!ops:example.org,!alerts:example.org")
    monkeypatch.setenv("JAEGER_MATRIX_ALLOWED_SENDERS", "@matthew:example.org")

    store = ChannelConfigStore(tmp_path)
    cfg = store.load()
    assert cfg["matrix"]["homeserver_url"] == "https://matrix.example.org"
    assert cfg["matrix"]["room_ids"] == ["!ops:example.org", "!alerts:example.org"]

    summary = store.public_summary()
    assert summary["matrix"]["enabled"] is True
    assert summary["matrix"]["configured"] is True
    assert summary["matrix"]["allowed_senders_count"] == 1
    assert "syt_super_secret_matrix_token" not in json.dumps(summary)


def test_gateway_channel_bridge_wires_matrix(tmp_path: Path) -> None:
    from jaeger_gateway.routes_channels_remote import SUPPORTED_EXTERNAL_CHANNELS
    from jaeger_gateway.runtime_modules.channel_bridge_service import register_configured_channels

    assert "matrix" in SUPPORTED_EXTERNAL_CHANNELS

    cfg_store = ChannelConfigStore(tmp_path)
    (tmp_path / "channels.json").write_text(
        json.dumps({
            "matrix": {
                "enabled": True,
                "homeserver_url": "https://matrix.example.org",
                "access_token": "syt_gateway_bridge_tok_12345",
                "room_ids": ["!ops:example.org"],
                "allowed_senders": ["@matthew:example.org"],
                "bot_user_id": "@jaeger:example.org",
                "poll_inbound": True,
            }
        }),
        encoding="utf-8",
    )
    hub = ChannelHub(tmp_path / "hub.db")
    ingress = ChannelIngressSupervisor()
    rt = SimpleNamespace(
        channel_config=cfg_store,
        channels=hub,
        channel_ingress=ingress,
        _handle_channel_inbound=lambda *a, **kw: None,
    )
    register_configured_channels(rt)
    assert "matrix" in hub.status().get("configured_adapters", [])
    assert "matrix" in ingress.status().get("pollers", {})
