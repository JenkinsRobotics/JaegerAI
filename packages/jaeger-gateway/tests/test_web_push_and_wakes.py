"""Focused tests for G13 Web Push (RFC 8291/8292) and inbound wakes Gateway routes."""

from __future__ import annotations

import base64
import json
import os
import struct
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from jaeger_gateway import ModularGatewayRuntime
from jaeger_gateway.routes_web_push import WEB_PUSH_KEY
from jaeger_gateway.web_push import (
    WebPushService,
    build_vapid_headers,
    encrypt_web_push_payload,
    generate_vapid_keypair,
)
from jaeger_models import ReplayModel


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _make_browser_keys() -> dict[str, str]:
    priv = ec.generate_private_key(ec.SECP256R1())
    pub = priv.public_key().public_bytes(
        encoding=serialization.Encoding.X962,
        format=serialization.PublicFormat.UncompressedPoint,
    )
    return {"p256dh": _b64url(pub), "auth": _b64url(os.urandom(16))}


def test_vapid_es256_jwt_and_aes128gcm_encryption() -> None:
    pub_b64, priv_pem = generate_vapid_keypair()
    headers = build_vapid_headers(
        "https://fcm.googleapis.com/fcm/send/sample-token",
        public_key_b64=pub_b64,
        private_key_pem=priv_pem,
        subject="mailto:test@localhost",
    )
    auth = headers["Authorization"]
    assert auth.startswith("vapid t=")
    token = auth.split("t=", 1)[1].split(",", 1)[0]
    hdr_b64, claims_b64, sig_b64 = token.split(".")
    claims = json.loads(_b64url_decode(claims_b64))
    assert claims["aud"] == "https://fcm.googleapis.com"
    assert claims["sub"] == "mailto:test@localhost"

    # Verify ECDSA ES256 signature with the public key
    raw_sig = _b64url_decode(sig_b64)
    assert len(raw_sig) == 64
    r = int.from_bytes(raw_sig[:32], "big")
    s = int.from_bytes(raw_sig[32:], "big")
    pub_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), _b64url_decode(pub_b64))
    pub_key.verify(encode_dss_signature(r, s), f"{hdr_b64}.{claims_b64}".encode("ascii"), ec.ECDSA(hashes.SHA256()))

    # Verify RFC 8291 aes128gcm header layout
    browser_keys = _make_browser_keys()
    body = encrypt_web_push_payload(
        b'{"title":"Hello","body":"World"}',
        p256dh_b64=browser_keys["p256dh"],
        auth_b64=browser_keys["auth"],
    )
    assert len(body) > 86 + 16
    rs = struct.unpack("!I", body[16:20])[0]
    idlen = body[20]
    assert rs == 4096
    assert idlen == 65
    assert body[21] == 0x04


@pytest.mark.asyncio
async def test_web_push_subscription_crud_delivery_and_expiry(tmp_path: Path) -> None:
    sent_calls: list[tuple[str, bytes, dict[str, str]]] = []
    next_status = {"code": 201, "text": "Created"}

    async def fake_sender(endpoint: str, body: bytes, headers: dict[str, str]) -> tuple[int, str]:
        sent_calls.append((endpoint, body, headers))
        return next_status["code"], next_status["text"]

    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        app = rt.build_app(serve_ui=False)
        svc: WebPushService = app[WEB_PUSH_KEY]
        svc._sender = fake_sender

        async with TestClient(TestServer(app)) as client:
            # 1. VAPID public key + rotation (private key never exposed)
            r_key = await client.get("/v1/push/vapid-public-key")
            assert r_key.status == 200
            k1 = await r_key.json()
            assert k1["ok"] is True
            assert len(_b64url_decode(k1["public_key"])) == 65
            assert "private" not in json.dumps(k1).lower()

            r_rot = await client.post("/v1/push/vapid-rotate", json={"subject": "mailto:owner@localhost"})
            assert r_rot.status == 200
            k2 = await r_rot.json()
            assert k2["public_key"] != k1["public_key"]
            assert k2["subject"] == "mailto:owner@localhost"

            # 2. Reject invalid non-HTTPS/non-loopback endpoint
            bad_keys = _make_browser_keys()
            r_bad = await client.post(
                "/v1/push/subscriptions",
                json={"endpoint": "http://example.com/push", "keys": bad_keys},
            )
            assert r_bad.status == 400

            # 3. Register subscription and confirm raw auth secret is not leaked
            keys = _make_browser_keys()
            r_sub = await client.post(
                "/v1/push/subscriptions",
                json={
                    "endpoint": "https://push.example.test/sub/abc123",
                    "keys": keys,
                    "device_label": "Matthew iPhone",
                    "categories": ["approvals", "wakes"],
                },
            )
            assert r_sub.status == 201
            sub_data = (await r_sub.json())["subscription"]
            sub_id = sub_data["subscription_id"]
            assert sub_data["device_label"] == "Matthew iPhone"
            assert sub_data["endpoint_origin"] == "https://push.example.test"
            assert sub_data["categories"] == ["approvals", "wakes"]
            assert keys["auth"] not in json.dumps(sub_data)

            # 4. Dry-run send (does not invoke HTTP sender)
            r_dry = await client.post(
                "/v1/push/send",
                json={"title": "Dry Test", "body": "Checking encryption", "category": "approvals", "dry_run": True},
            )
            assert r_dry.status == 200
            dry_json = await r_dry.json()
            assert dry_json["sent"] == 1
            assert dry_json["dry_run"] is True
            assert len(sent_calls) == 0

            # 5. Live mocked send (201)
            r_send = await client.post(
                "/v1/push/send",
                json={"title": "Approval needed", "body": "Confirm tool call", "category": "approvals"},
            )
            assert r_send.status == 200
            send_json = await r_send.json()
            assert send_json["sent"] == 1
            assert send_json["failed"] == 0
            assert len(sent_calls) == 1
            ep, body, hdrs = sent_calls[0]
            assert ep == "https://push.example.test/sub/abc123"
            assert hdrs["Content-Encoding"] == "aes128gcm"
            assert hdrs["Authorization"].startswith("vapid t=")
            assert len(body) > 86

            # 6. 410 Gone auto-disables subscription
            next_status["code"] = 410
            next_status["text"] = "Gone"
            r_gone = await client.post(
                "/v1/push/send",
                json={"title": "Expired test", "body": "Should disable", "category": "approvals"},
            )
            assert r_gone.status == 200
            gone_json = await r_gone.json()
            assert gone_json["expired"] == 1

            r_list = await client.get("/v1/push/subscriptions")
            assert r_list.status == 200
            subs = (await r_list.json())["subscriptions"]
            assert subs[0]["enabled"] is False
            assert "410" in subs[0]["last_error"]

            # 7. Patch & Delete
            r_patch = await client.patch(
                f"/v1/push/subscriptions/{sub_id}",
                json={"enabled": True, "device_label": "Matthew iPhone 17"},
            )
            assert r_patch.status == 200
            assert (await r_patch.json())["subscription"]["enabled"] is True

            r_del = await client.delete(f"/v1/push/subscriptions/{sub_id}")
            assert r_del.status == 200
            assert (await r_del.json())["deleted"] is True

            # 8. Deliveries log populated
            r_dels = await client.get("/v1/push/deliveries?limit=10")
            assert r_dels.status == 200
            assert (await r_dels.json())["count"] == 3
    finally:
        rt.close()


@pytest.mark.asyncio
async def test_inbound_wakes_publish_event_push_and_trigger_run(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    rt.model = ReplayModel([{"content": "Handled inbound wake."}], model_id="local/test")
    try:
        app = rt.build_app(serve_ui=False)
        async with TestClient(TestServer(app)) as client:
            # Register a subscription for wakes
            keys = _make_browser_keys()
            r_sub = await client.post(
                "/v1/push/subscriptions",
                json={
                    "endpoint": "https://push.example.test/sub/wake1",
                    "keys": keys,
                    "categories": ["wakes"],
                },
            )
            assert r_sub.status == 201

            # Create a session to receive the wake run
            r_sess = await client.post("/v1/sessions", json={"title": "Wake Target"})
            assert r_sess.status == 201
            sid = (await r_sess.json())["session"]["session_id"]

            # Trigger inbound wake with dry_run push + trigger_run=True
            r_wake = await client.post(
                "/v1/wakes/inbound",
                json={
                    "source": "github-webhook",
                    "title": "CI failed on master",
                    "body": "Workflow build-check failed on commit abc123",
                    "priority": "high",
                    "session_id": sid,
                    "metadata": {"repo": "JenkinsRobotics/JaegerAI"},
                    "trigger_run": True,
                    "notify_push": True,
                    "dry_run": True,
                },
            )
            assert r_wake.status == 201
            data = await r_wake.json()
            wake = data["wake"]
            assert wake["wake_id"].startswith("wake_")
            assert wake["source"] == "github-webhook"
            assert wake["priority"] == "high"
            assert wake["session_id"] == sid
            assert wake["status"] == "dispatched"
            assert wake["run_id"]
            assert wake["push_sent_count"] == 1
            assert data["push"]["dry_run"] is True

            # Verify GlobalEventBus received wake.received
            recent = rt.global_bus.recent(limit=20)
            assert any(ev.get("event") == "wake.received" and ev.get("payload", {}).get("wake_id") == wake["wake_id"] for ev in recent)

            # Verify GET/LIST/DELETE + status snapshot
            r_get = await client.get(f"/v1/wakes/inbound/{wake['wake_id']}")
            assert r_get.status == 200
            assert (await r_get.json())["wake"]["title"] == "CI failed on master"

            r_list = await client.get("/v1/wakes/inbound?source=github-webhook")
            assert r_list.status == 200
            assert (await r_list.json())["count"] == 1

            r_status = await client.get("/v1/push/status")
            assert r_status.status == 200
            st = await r_status.json()
            assert st["subscription_count"] == 1
            assert st["enabled_count"] == 1
            assert len(st["recent_wakes"]) == 1

            r_del = await client.delete(f"/v1/wakes/inbound/{wake['wake_id']}")
            assert r_del.status == 200
            assert (await r_del.json())["deleted"] is True
    finally:
        rt.close()
