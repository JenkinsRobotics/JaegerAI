"""Unit and loopback-HTTP delivery tests for all optional messaging channel adapters."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from jaeger_channels import (
    OPTIONAL_CHANNEL_IDS,
    OPTIONAL_CHANNEL_SPECS,
    SUPPORTED_CHANNELS,
    ChannelConfigError,
    ChannelHub,
    build_optional_channel_adapter,
    discover_optional_channels,
)


def _start_capture_server() -> tuple[ThreadingHTTPServer, str, list[dict[str, Any]]]:
    captured: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args: Any) -> None:
            return

        def do_POST(self) -> None:
            n = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(n).decode("utf-8", errors="replace") if n > 0 else ""
            captured.append({"path": self.path, "auth": self.headers.get("Authorization", ""), "body": raw})
            body = json.dumps({"ok": True, "messages": [{"id": "wamid.1"}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}", captured


def test_optional_channels_disabled_and_unconfigured_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    assert len(OPTIONAL_CHANNEL_SPECS) >= 25
    assert set(OPTIONAL_CHANNEL_IDS) <= set(SUPPORTED_CHANNELS)
    for spec in OPTIONAL_CHANNEL_SPECS:
        for ev in spec.env_vars:
            monkeypatch.delenv(ev, raising=False)

    discovered = discover_optional_channels()
    assert len(discovered) == len(OPTIONAL_CHANNEL_SPECS)
    assert all(ch["configured"] is False and ch["enabled"] is False for ch in discovered)

    # Every optional channel fails closed when credentials are missing
    for ch_id in OPTIONAL_CHANNEL_IDS:
        with pytest.raises(ChannelConfigError):
            build_optional_channel_adapter(ch_id, {})


def test_optional_channel_adapters_deliver_across_all_transports(tmp_path) -> None:
    srv, base, captured = _start_capture_server()
    try:
        cases: list[tuple[str, dict[str, Any], str]] = [
            ("whatsapp", {"access_token": "wa_tok_123456", "phone_number_id": "100200", "api_base": base}, "+15551234567"),
            ("sms", {"account_sid": "AC12345", "auth_token": "tw_tok_123456", "from_number": "+15550001111", "api_base": base}, "+15552223333"),
            ("signal", {"api_url": base, "sender_number": "+15550001111"}, "+15552223333"),
            ("teams", {"webhook_url": f"{base}/teams"}, "eng-room"),
            ("google_chat", {"webhook_url": f"{base}/gchat"}, "space-1"),
            ("mattermost", {"webhook_url": f"{base}/mm"}, "town-square"),
            ("zulip", {"site_url": base, "bot_email": "bot@example.com", "api_key": "zulip_key_123"}, "general"),
            ("line", {"channel_access_token": "line_tok_123456", "endpoint_url": f"{base}/line"}, "U12345"),
            ("feishu", {"webhook_url": f"{base}/feishu"}, "oc_123"),
            ("dingtalk", {"webhook_url": f"{base}/dingtalk"}, "cid_123"),
            ("bluebubbles", {"server_url": base, "password": "bb_pass_123"}, "iMessage;-;+15552223333"),
            ("ntfy", {"topic_url": f"{base}/ntfy/jaeger"}, "Alert"),
            ("pushover", {"app_token": "app_tok_123", "user_key": "usr_key_123", "endpoint_url": f"{base}/pushover"}, "usr_key_123"),
            ("gotify", {"server_url": base, "app_token": "gotify_tok_123"}, "Alert"),
            ("rocketchat", {"webhook_url": f"{base}/rc"}, "general"),
            ("webex", {"bot_token": "webex_tok_123", "endpoint_url": f"{base}/webex"}, "room_1"),
            ("synology_chat", {"webhook_url": f"{base}/syno"}, "general"),
            ("wechat_work", {"webhook_url": f"{base}/wecom"}, "team"),
            ("viber", {"auth_token": "viber_tok_123", "endpoint_url": f"{base}/viber"}, "user_1"),
            ("groupme", {"bot_id": "bot_123", "endpoint_url": f"{base}/groupme"}, "group_1"),
            ("nextcloud_talk", {"endpoint_url": f"{base}/nc", "auth_token": "nc_tok_123"}, "room_1"),
            ("irc", {"bridge_url": f"{base}/irc"}, "#jaeger"),
            ("nostr", {"bridge_url": f"{base}/nostr"}, "npub1demo"),
            ("a2a", {"endpoint_url": f"{base}/a2a"}, "peer-agent"),
            ("simplex", {"bridge_url": f"{base}/simplex"}, "contact-1"),
            ("twitch", {"access_token": "tw_tok_123", "client_id": "cid_123", "broadcaster_id": "1", "sender_id": "2", "endpoint_url": f"{base}/twitch"}, "chat"),
            ("discourse", {"site_url": base, "api_key": "disc_key_123", "api_username": "jaeger"}, "topic_1"),
            ("gitter", {"access_token": "gitter_tok_123", "endpoint_url": f"{base}/gitter"}, "room_1"),
        ]
        assert len(cases) == len(OPTIONAL_CHANNEL_SPECS)

        hub = ChannelHub(tmp_path)
        for ch_id, cfg, recipient in cases:
            adapter = build_optional_channel_adapter(ch_id, cfg)
            hub.register_adapter(ch_id, adapter)
            receipt = adapter(recipient, f"hello from {ch_id}")
            assert receipt["delivered"] is True, f"{ch_id} failed: {receipt}"
            assert receipt.get("http_status") == 200

        assert len(captured) == len(cases)
        # Verify ChannelHub status reports registered adapters cleanly
        st = hub.status()
        assert "whatsapp" in st["configured_adapters"]
        assert "teams" in st["configured_adapters"]
        assert "sms" in st["configured_adapters"]
    finally:
        srv.shutdown()
        srv.server_close()
