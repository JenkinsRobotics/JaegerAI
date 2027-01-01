"""The real settings endpoint and callback, with only Google replaced by test responses."""
import hashlib
import json
import time
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest
from aiohttp import ClientSession
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway import GatewayAuthPolicy, GatewayStore, create_gateway_app
from jaeger_gateway.runtime_modules.model_visibility import discover_google_ultra_models
from jaeger_models import ultra_oauth as google


@pytest.fixture
def identity(monkeypatch):
    import httpx
    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa
    from jwt.algorithms import RSAAlgorithm

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = json.loads(RSAAlgorithm.to_jwk(key.public_key()))
    public.update(kid="test", alg="RS256", use="sig")

    def certs(url, **kwargs):
        assert url == "https://www.googleapis.com/oauth2/v3/certs"
        assert not kwargs.get("headers") and kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        return httpx.Response(200, json={"keys": [public]})

    def issue(audience, nonce, **override):
        now = int(time.time())
        claims = {"iss": "https://accounts.google.com", "sub": "test-account", "aud": audience,
                  "nonce": nonce, "iat": now, "exp": now + 3600, **override}
        return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "test"})

    monkeypatch.setattr(httpx, "get", certs)
    return issue


@pytest.mark.asyncio
@pytest.mark.parametrize("web_client", [False, True])
async def test_local_google_desktop_flow(tmp_path, monkeypatch, identity, web_client, unused_tcp_port):
    for key in ("JAEGER_GOOGLE_OAUTH_CLIENT_ID", "JAEGER_GOOGLE_OAUTH_CLIENT_SECRET"):
        monkeypatch.delenv(key, raising=False)
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    app = create_gateway_app(store=store, coordinator=Mock(), hub=Mock(),
                             models_provider=lambda: {"models": discover_google_ultra_models(tmp_path)},
                             auth=GatewayAuthPolicy(tokens={"owner": "owner:loopback", "guest": "guest:test"}))
    path = google.grant_path(tmp_path)
    config = tmp_path / "secrets" / "ultra_desktop.json"
    config.parent.mkdir(mode=0o700, exist_ok=True)
    client_id = "synthetic.invalid"
    registration = {"client_id": client_id, "client_secret": "dummy-private"}
    other = config.with_name("youtube_oauth_client.json")
    other.write_text(json.dumps({"installed": registration}))
    async with TestClient(TestServer(app)) as client, ClientSession() as browser:
        async def action(name, actor="owner", status=200, **extra):
            response = await client.post("/v1/settings/action", headers={"Authorization": f"Bearer {actor}"},
                                         json={"tab": "providers", "action": name,
                                               "input": {"provider": "google-ai-ultra", **extra}})
            assert response.status == status, await response.text()
            assert "dummy-private" not in await response.text()
            return (await response.json()).get("result", {})

        await action("ultra_start", "guest", 403)
        await action("ultra_start", status=400, client_secret="example")
        assert (await action("ultra_start"))["phase"] == "needs_client"
        config.write_text(json.dumps({"web": registration}))
        assert (await action("ultra_start"))["phase"] == "needs_client"
        config.write_text(json.dumps({"installed": registration}))
        config.chmod(0o600)
        assert (await action("ultra_start"))["phase"] == "needs_client"
        if web_client:
            import socket

            assert google.web_callback() == "http://127.0.0.1:8080"
            monkeypatch.setattr(google, "WEB_PORT", unused_tcp_port)
            config = config.with_name("ultra_web.json")
            web = {**registration, "redirect_uris": [google.web_callback()]}
            config.write_text(json.dumps({"web": web}))
            config.chmod(0o600)
            monkeypatch.setenv("JAEGER_ULTRA_WEB_CLIENT_SHA256", "wrong")
            assert (await action("ultra_start"))["phase"] == "needs_client"
            monkeypatch.setenv("JAEGER_ULTRA_WEB_CLIENT_SHA256", hashlib.sha256(client_id.encode()).hexdigest())
            config.write_text(json.dumps({"web": {**web, "redirect_uris": [google.web_callback() + "/"]}}))
            assert (await action("ultra_start"))["phase"] == "needs_client"
            config.write_text(json.dumps({"web": web}))
            with socket.socket() as bound:
                bound.bind(("127.0.0.1", unused_tcp_port))
                bound.listen()
                assert (await action("ultra_start"))["phase"] == "port_busy"
        else:
            monkeypatch.setattr(google, "APPROVED_CLIENTS", frozenset({client_id}))
        first = await action("ultra_start")
        assert first["phase"] == "pending"
        assert (await action("ultra_cancel"))["phase"] == "cancelled"
        assert not path.exists()
        import asyncio

        from jaeger_gateway import ultra_signin

        assert ultra_signin.SIGN_IN_TIMEOUT_SECONDS == 30 * 60
        with monkeypatch.context() as clock:
            clock.setattr(ultra_signin, "SIGN_IN_TIMEOUT_SECONDS", 0)
            assert (await action("ultra_start"))["phase"] == "pending"
            async with asyncio.timeout(3):
                while (await action("ultra_status"))["phase"] != "expired":
                    await asyncio.sleep(0)
        assert not path.exists()
        nonce = ""

        async def start():
            nonlocal nonce
            url = (await action("ultra_start"))["sign_in_url"]
            assert url != first["sign_in_url"]
            qs = parse_qs(urlsplit(url).query)
            assert qs["scope"] == ["openid email profile " + google.SCOPE]
            nonce = qs["nonce"][0]
            assert nonce != qs["state"][0] and len(nonce) >= 32
            assert qs["client_id"] == [client_id]
            assert qs["code_challenge_method"] == ["S256"]
            if web_client:
                assert qs["redirect_uri"] == [google.web_callback()]
            return qs["redirect_uri"][0], qs["state"][0]

        url, state = await start()
        assert (await browser.get(url, params={"state": "wrong", "code": "test"})).status == 400
        assert (await browser.get(url, params={"state": state, "code": "test"},
                                  headers={"Host": "wrong.invalid"})).status == 400
        assert (await browser.get(url, params={"state": [state, state], "code": "test"})).status == 400
        assert (await action("ultra_status"))["phase"] == "pending"
        await browser.get(url, params={"state": state, "error": "access_denied"})
        assert (await action("ultra_status"))["phase"] == "denied"
        assert not path.exists()

        import httpx
        import jwt
        from jaeger_models.optional_providers import resolve_optional_provider_model

        proofs = []

        def token(endpoint, *, data, headers, **kwargs):
            assert endpoint == google.GOOGLE_TOKEN_ENDPOINT
            assert data["client_secret"] == "dummy-private"
            signed = headers["DPoP"]
            info = jwt.get_unverified_header(signed)
            assert info["typ"] == "dpop+jwt" and "d" not in info["jwk"]
            payload = jwt.decode(signed, jwt.PyJWK(info["jwk"]).key, algorithms=["ES256"])
            assert payload["htu"] == endpoint and payload["htm"] == "POST"
            proofs.append((payload, info["jwk"]))
            if len(proofs) == 1:
                return httpx.Response(400, headers={"DPoP-Nonce": "challenge"}, json={"error": "use_dpop_nonce"})
            assert payload["nonce"] == "challenge"
            if data["grant_type"] == "refresh_token":
                assert "redirect_uri" not in data
                assert data["refresh_token"] == "test-refresh"
                return httpx.Response(200, json={"access_token": "rotated", "expires_in": 3600})
            assert data["redirect_uri"] == url
            assert data["code_verifier"] and data["code"] == "test"
            return httpx.Response(200, json={"scope": google.SCOPE + " openid https://www.googleapis.com/auth/userinfo.profile https://www.googleapis.com/auth/userinfo.email", "access_token": "test-access",
                                           "id_token": identity(client_id, nonce, email="owner@example.org", email_verified=True,
                                                                name="Demo User", picture="https://invalid.example/image"),
                                           "refresh_token": "test-refresh", "expires_in": 3600})

        monkeypatch.setattr(httpx, "post", token)
        url, state = await start()
        resp = await browser.get(url, params={"state": state, "code": "test"})
        assert "connected" in await resp.text()
        assert resp.url.path == "/result" and not resp.url.query
        assert resp.history[-1].headers["Referrer-Policy"] == "no-referrer"
        assert path.stat().st_mode & 0o777 == 0o600
        assert path.parent.stat().st_mode & 0o777 == 0o700
        assert (await action("ultra_status"))["phase"] == "connected"
        mid = "google-ai-ultra:gemini-4-neon"
        assert mid in [row["id"] for row in discover_google_ultra_models(tmp_path)]
        headers = {"Authorization": "Bearer owner"}
        await client.get("/v1/models?refresh=1", headers=headers)
        sid = store.create_session(title="Personal plan")["session_id"]
        selection = {"scope": "chat", "provider": "google-ai-ultra", "model": mid, "session_id": sid}
        selected = await client.put("/v1/models/selection", headers=headers, json=selection)
        assert selected.status == 200, await selected.text()
        assert (await selected.json())["routing"]["session_model"] == mid
        rec = json.loads(path.read_text())
        assert rec["subject"] == "test-account"
        assert not {"id_token", "email", "name", "picture", "client_secret", "code_verifier"}.intersection(rec)
        from jaeger_gateway.settings_providers import read_providers_settings

        raw = {"id": "google-ai-ultra", "connected": True, "plan_ready": True, "flow": "oauth"}
        def read_row():
            snapshot = read_providers_settings(store, model_providers_getter=lambda: {"providers": [raw]})
            row = snapshot["providers"][0]
            assert all(secret not in json.dumps(row) for secret in ("test-account", "test-refresh", "test-access", "PRIVATE KEY"))
            return row
        assert read_row()["plan_account"] == {"name": "Demo User", "email": "owner@example.org"}
        assert "plan_account" not in json.dumps(discover_google_ultra_models(tmp_path))
        rec["expires_at"] = time.time() - 1
        path.write_text(json.dumps(rec))
        model = resolve_optional_provider_model(mid, state_dir=tmp_path)
        assert google.access_token(tmp_path) == "rotated"
        assert len(proofs) == 3 and proofs[0][1] == proofs[2][1]
        assert proofs[0][0]["jti"] != proofs[2][0]["jti"]
        assert json.loads(path.read_text())["deadline"] == rec["deadline"]
        assert read_row()["plan_account"]["email"] == "owner@example.org"
        error = {"error": {"status": "NOT_FOUND", "message": "Method not found.", "debug": "private"}}
        monkeypatch.setattr(httpx, "get", lambda *a, **kw: httpx.Response(404, json=error))
        result = await action("ultra_balance")
        assert result["phase"] == "method_missing" and "private" not in json.dumps(result)
        assert google.connected(tmp_path) and google.balance(tmp_path) == {}
        assert not any(m["available"] for m in discover_google_ultra_models(tmp_path))
        monkeypatch.setattr(httpx, "get", lambda *a, **kw: httpx.Response(503))
        assert (await action("ultra_balance"))["phase"] == "unknown"
        assert google.plan_status(tmp_path) == "unverified_missing"
        monkeypatch.setattr(httpx, "get", lambda *a, **kw: httpx.Response(200, json={"remainingPercentage": 90}))
        assert (await action("ultra_balance"))["phase"] == "updated"
        assert google.plan_status(tmp_path) == "unverified"
        assert all(m["available"] for m in discover_google_ultra_models(tmp_path))
        await action("ultra_logout")
        # A previously cached catalog entry must not authorize a signed-out profile.
        assert (await client.put("/v1/models/selection", headers=headers, json=selection)).status == 422
        assert "plan_account" not in read_row()
        assert not path.exists()
        with pytest.raises(google.GoogleSubscriptionAuthError):
            model.complete([{"role": "user", "content": "hello"}])
        assert json.loads(other.read_text()) == {"installed": registration}


def test_individual_allowance_and_stream_are_isolated(tmp_path, monkeypatch, identity):
    import threading
    from contextlib import contextmanager
    from types import SimpleNamespace

    import httpx
    from jaeger_gateway.runtime_modules.model_catalog_service import _catalog_model
    from jaeger_gateway.runtime_modules.model_visibility import (
        sync_subscription_connections,
    )
    from jaeger_gateway.runtime_modules.turn_model_router import build_runtime_model
    from jaeger_models.http_transport import ModelCallCancelled
    from jaeger_models.intelligence_manager import IntelligenceUsageManager
    from jaeger_models.provider_telemetry import estimate_model_pricing
    from jaeger_models.provider_usage import build_default_usage_registry
    from jaeger_models.ultra_interactions import ENDPOINT, PROVIDER

    client_id = "jaeger-test.invalid"
    mid = "google-ai-ultra:gemini-4-neon"
    manager = IntelligenceUsageManager(tmp_path / "intelligence_usage.sqlite3")
    rt = SimpleNamespace(state_dir=tmp_path, plan_access=SimpleNamespace(manager=manager))
    path = tmp_path / "secrets" / "ultra_desktop.json"
    path.parent.mkdir(mode=0o700)
    path.write_text(json.dumps({"installed": {"client_id": client_id}}))
    path.chmod(0o600)
    monkeypatch.setattr(google, "APPROVED_CLIENTS", frozenset({client_id}))
    start = google.begin(tmp_path, 31415)
    payload = {"scope": "https://www.googleapis.com/auth/generative-language", "access_token": "fake",
               "refresh_token": "refresh", "expires_in": 3600}
    monkeypatch.setattr(httpx, "post", lambda *a, **k: httpx.Response(200, json=payload))
    with pytest.raises(google.GoogleSubscriptionAuthError):
        google.exchange(tmp_path, start, "synthetic")
    payload["scope"] = "openid email profile " + google.SCOPE
    payload["id_token"] = identity(client_id, parse_qs(urlsplit(start.authorize_url).query)["nonce"][0])
    google.save(tmp_path, google.exchange(tmp_path, start, "synthetic"))
    assert not google.connected(tmp_path / "different-user")
    assert google.balance(tmp_path) == {}
    assert estimate_model_pricing(mid).pricing_source == "subscription"
    registry = build_default_usage_registry()
    assert all(registry.get(pid).billing_mode == "oauth_subscription" for pid in (PROVIDER, "google_ai_ultra"))
    monkeypatch.setenv("GOOGLE_AI_ULTRA_BASE_URL", "https://ignored.invalid")
    monkeypatch.setenv("GEMINI_API_KEY", "ignored")
    model = _catalog_model(rt, model=mid)
    from jaeger_models.reasoning_effort import supported_efforts_for_model

    assert "xhigh" in supported_efforts_for_model(mid)
    assert "xhigh" not in supported_efforts_for_model("google-ai-ultra:gemini-4-carbon")
    from jaeger_models.overlay import model_overlay

    with model_overlay({"model:*": "gemini:should-never-use-this"}):
        assert model.name == build_runtime_model(rt, model=mid).name == mid
    usage = {"remainingPercentage": 42.5}

    def get(url, **kwargs):
        assert url == "https://generativelanguage.googleapis.com/v1alpha:getUsagePerUserQuota"
        assert kwargs["headers"] == {"Authorization": "Bearer fake", "User-Agent": google.USER_AGENT}
        return httpx.Response(200, json=usage)

    monkeypatch.setattr(httpx, "get", get)
    assert google.check_balance(tmp_path)
    assert not manager.reserve(preferred_provider=PROVIDER, allow_failover=False).allowed
    agy = {"provider": "agy-gemini", "id": "agy-gemini:gemini-4-neon",
           "provider_usage": {"remaining_percent": 83}}
    sync_subscription_connections(rt, [agy, *discover_google_ultra_models(tmp_path)], is_chat_capable=bool)
    assert manager.get_connection("gemini")["quota_remaining_pct"] == 83
    assert manager.get_connection(PROVIDER)["quota_remaining_pct"] == 42.5
    assert not manager.reserve(preferred_provider=PROVIDER, is_autonomous=True, allow_failover=False).allowed
    manager.disconnect("gemini")
    assert not manager.reserve(preferred_provider="gemini", allow_failover=True).allowed
    sync_subscription_connections(rt, [agy], is_chat_capable=bool)
    requests = []
    events = [
        {"event_type": "step.start", "step": {"type": "model_output"}},
        {"event_type": "step.delta", "delta": {"type": "text", "text": "Ready"}},
        {"event_type": "step.start", "index": 1, "step": {"type": "function_call", "id": "call1", "name": "read"}},
        {"event_type": "step.delta", "index": 1, "delta": {"type": "arguments_delta", "arguments": '{"page":1}'}},
        {"event_type": "interaction.completed", "interaction": {"status": "completed",
         "usage": {"total_input_tokens": 9, "total_output_tokens": 4, "total_tokens": 13}}},
    ]

    @contextmanager
    def stream(method, url, **kwargs):
        assert method == "POST" and url == ENDPOINT and url.endswith("interactions:createPerUserQuota")
        assert kwargs["headers"] == {"Authorization": "Bearer fake", "Accept": "text/event-stream",
                                      "Content-Type": "application/json", "User-Agent": google.USER_AGENT}
        assert kwargs["headers"]["User-Agent"].startswith("JaegerAI/")
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        requests.append(kwargs["json"])
        yield httpx.Response(200, text="".join("data: " + json.dumps(e) + "\n\n" for e in events))

    monkeypatch.setattr(httpx, "stream", stream)
    msgs = [{"role": "user", "content": "Read the first page."}]
    tools = [{"type": "function", "function": {"name": "read", "parameters": {"type": "object"}}}]
    out = model.complete(msgs, tools=tools)
    assert requests[0]["store"] is False and requests[0]["tools"][0]["name"] == "read"
    assert out["content"] == "Ready" and out["tool_calls"][0]["arguments"] == {"page": 1}
    summary = manager.usage_summary()
    assert summary["active_reservations"] == 0
    assert summary["by_provider"] == [{"provider_id": PROVIDER, "billing_kind": "subscription", "requests": 1,
                                       "tokens_in": 9, "tokens_out": 4, "spend_usd": 0.0}]
    cancelled = threading.Event()
    cancelled.set()
    with pytest.raises(ModelCallCancelled):
        model.complete(msgs, cancel_event=cancelled)
    usage["remainingPercentage"] = 0
    assert google.check_balance(tmp_path)
    with pytest.raises(google.GoogleSubscriptionAuthError):
        model.complete(msgs)
    assert len(requests) == 1
    assert manager.get_connection("gemini")["quota_remaining_pct"] == 83
    grant = google.grant_path(tmp_path)
    grant.write_text(json.dumps({**json.loads(grant.read_text()), "deadline": time.time() - 1}))
    assert not discover_google_ultra_models(tmp_path)
    sync_subscription_connections(rt, [agy], is_chat_capable=bool)
    assert not manager.get_connection(PROVIDER)["qualified"]
    with pytest.raises(google.GoogleSubscriptionAuthError):
        model.complete(msgs)


@pytest.mark.parametrize("invalid", ["nonce", "issuer", "audience", "expiry", "azp", "signature", "scope", "missing"])
def test_reject_wrong_identity(tmp_path, monkeypatch, identity, invalid):
    import httpx

    client_id = "test.invalid"
    monkeypatch.setattr(google, "registration", lambda root: {"client_id": client_id})
    start = google.begin(tmp_path, 40001)
    nonce = parse_qs(urlsplit(start.authorize_url).query)["nonce"][0]
    changes = {"issuer": {"iss": "https://invalid.example"}, "audience": {"aud": "other.invalid"},
               "azp": {"azp": "other.invalid"}, "expiry": {"exp": 5}}
    token = identity(client_id, "other" if invalid == "nonce" else nonce, **changes.get(invalid, {}))
    if invalid == "signature":
        token = token.rsplit(".", 1)[0] + ".AAAA"
    payload = {"scope": "openid email profile " + google.SCOPE, "id_token": token, "access_token": "dummy",
               "refresh_token": "test", "expires_in": 3600}
    if invalid == "scope":
        payload["scope"] = "openid"
    if invalid == "missing":
        del payload["id_token"]
    monkeypatch.setattr(httpx, "post", lambda *a, **k: httpx.Response(200, json=payload))
    with pytest.raises(google.GoogleSubscriptionAuthError):
        google.exchange(tmp_path, start, "synthetic")
    assert not google.grant_path(tmp_path).exists()


@pytest.mark.parametrize("change", ["sign_out", "new_login", "invalid_grant", "different_subject"])
def test_refresh_preserves_account_boundaries(tmp_path, monkeypatch, identity, change):
    import httpx

    cid = "test.invalid"
    monkeypatch.setattr(google, "APPROVED_CLIENTS", frozenset({cid}))
    monkeypatch.setattr(google, "registration", lambda root: {"client_id": cid})
    start = google.begin(tmp_path, 40001)
    nonce = parse_qs(urlsplit(start.authorize_url).query)["nonce"][0]
    payload = {"scope": "openid email profile " + google.SCOPE, "id_token": identity(cid, nonce),
               "access_token": "first", "refresh_token": "test", "expires_in": 30}
    monkeypatch.setattr(httpx, "post", lambda *a, **k: httpx.Response(200, json=payload))
    record = google.exchange(tmp_path, start, "synthetic")
    google.save(tmp_path, record)

    def refresh(*args, **kwargs):
        if change == "sign_out":
            google.logout(tmp_path)
        if change == "new_login":
            google.save(tmp_path, {**record, "subject": "another", "access_token": "new", "expires_at": time.time() + 3600})
        if change == "invalid_grant":
            return httpx.Response(400, json={"error": "invalid_grant"})
        rotated = {"access_token": "stale", "expires_in": 1800}
        if change == "different_subject":
            rotated["id_token"] = identity(cid, nonce, sub="alien")
        return httpx.Response(200, json=rotated)

    monkeypatch.setattr(httpx, "post", refresh)
    with pytest.raises(google.GoogleSubscriptionAuthError):
        google.access_token(tmp_path)
    if change == "new_login":
        assert google.access_token(tmp_path) == "new"
    else:
        assert not google.connected(tmp_path)


def test_network_failure_keeps_grant(tmp_path, monkeypatch, identity):
    import httpx

    cid = "test.invalid"
    monkeypatch.setattr(google, "APPROVED_CLIENTS", frozenset({cid}))
    monkeypatch.setattr(google, "registration", lambda root: {"client_id": cid})
    start = google.begin(tmp_path, 40001)
    nonce = parse_qs(urlsplit(start.authorize_url).query)["nonce"][0]
    payload = {"scope": "openid email profile " + google.SCOPE, "id_token": identity(cid, nonce),
               "access_token": "first", "refresh_token": "test", "expires_in": 30}
    monkeypatch.setattr(httpx, "post", lambda *a, **k: httpx.Response(200, json=payload))
    google.save(tmp_path, google.exchange(tmp_path, start, "synthetic"))
    monkeypatch.setattr(httpx, "post", lambda *a, **k: httpx.Response(503, json={"error": "unavailable"}))
    with pytest.raises(google.GoogleSubscriptionAuthError):
        google.access_token(tmp_path)
    assert google.connected(tmp_path)


def test_unverified_email_stays_private(tmp_path, monkeypatch, identity):
    import httpx

    cid = "test.invalid"
    monkeypatch.setattr(google, "registration", lambda root: {"client_id": cid})
    start = google.begin(tmp_path, 40001)
    nonce = parse_qs(urlsplit(start.authorize_url).query)["nonce"][0]
    payload = {"scope": "openid email profile " + google.SCOPE, "access_token": "first", "refresh_token": "test",
               "expires_in": 3600, "id_token": identity(cid, nonce, email="alias@example.org", email_verified=False,
                                                        name="Demo User", picture="https://invalid.example/test")}
    monkeypatch.setattr(httpx, "post", lambda *a, **k: httpx.Response(200, json=payload))
    grant = google.exchange(tmp_path, start, "synthetic")
    google.save(tmp_path, grant)
    assert google.display_account(tmp_path) == {"name": "Demo User"}
    assert "alias@example.org" not in json.dumps(grant)
    assert "invalid.example/test" not in json.dumps(grant)


@pytest.mark.parametrize(("status", "service", "expected"), [
    (403, "generativelanguage.googleapis.com", "gemini_service_disabled"),
    (403, "unrelated.invalid", "plan_denied"),
    (401, "generativelanguage.googleapis.com", "credentials"),
])
def test_ultra_provider_errors_redact_project(status, service, expected):
    import httpx
    from jaeger_gateway.model_failure import provider_failure
    from jaeger_models.ultra_interactions import _access_error

    response = httpx.Response(status, json={"error": {
        "message": "sensitive-account", "details": [
            {"reason": "SERVICE_DISABLED", "metadata": {"service": service, "consumer": "sensitive-project"}},
        ],
    }})
    receipt = provider_failure(_access_error(response))
    assert receipt["error_code"] == expected
    assert "sensitive" not in json.dumps(receipt)
    assert not receipt["retryable"]


@pytest.mark.parametrize(("payload", "expected"), [
    ([{"error": {"status": "NOT_FOUND", "message": "Method not found."}}], "ultra_method_missing"),
    ({"error": {"status": "NOT_FOUND", "message": "Method not found."}}, "ultra_method_missing"),
    ([{"error": {"status": "NOT_FOUND", "message": "Model not found."}}], "model_unavailable"),
    ([], "model_unavailable"),
])
def test_ultra_method_missing_is_distinct_from_missing_model(monkeypatch, payload, expected):
    from contextlib import contextmanager
    from types import SimpleNamespace

    import httpx
    from jaeger_gateway.model_failure import provider_failure
    from jaeger_models.ultra_interactions import UltraModel

    @contextmanager
    def stream(*args, **kwargs):
        yield httpx.Response(404, json=payload)

    monkeypatch.setattr(httpx, "stream", stream)
    with pytest.raises(google.GoogleSubscriptionAuthError) as caught:
        UltraModel._send(SimpleNamespace(timeout=1), {}, {}, None)
    receipt = provider_failure(caught.value)
    assert receipt["error_code"] == expected
    assert not receipt["retryable"]


def test_native_plan_request_and_chat_budget():
    from jaeger_models.ultra_interactions import PLAN_MODELS, _request

    mid = "google-ai-ultra:gemini-4-neon"
    assert "google-ai-ultra:gemini-helium" in PLAN_MODELS
    messages = [{"role": "user", "content": "One"}, {"role": "user", "content": "Two"}]
    tool = {"type": "function", "function": {"name": "read", "parameters": {"type": "object", "$schema": "test"}}}
    body = _request(mid, messages, [tool], None, "medium", "auto")
    assert body == {
        "model": "gemini-4-neon", "store": False, "stream": True,
        "generation_config": {"thinking_level": "medium", "thinking_summaries": "auto",
                              "max_output_tokens": 65535, "tool_choice": "auto"},
        "input": [{"type": "user_input", "content": [{"type": "text", "text": "One"}, {"type": "text", "text": "Two"}]}],
        "tools": [{"type": "function", "name": "read", "parameters": {"type": "object", "properties": {}}}],
    }
    assert "$schema" in tool["function"]["parameters"]
    hidden = _request(mid, messages, [tool], 64, "none", "none")["generation_config"]
    assert hidden == {"thinking_level": "low", "thinking_summaries": "none", "max_output_tokens": 64, "tool_choice": "none"}
    forced = _request(mid, messages, [tool], 80000, "high", {"function": {"name": "read"}})
    assert forced["generation_config"]["max_output_tokens"] == 65536
    assert forced["generation_config"]["tool_choice"] == {"allowed_tools": {"mode": "any", "tools": ["read"]}}
    assert forced["store"] is False


def test_plan_signed_history_and_separate_summaries(monkeypatch):
    import httpx
    from jaeger_models import ultra_interactions as wire

    call = {"id": "f1", "function": {"name": "read", "arguments": "{}"},
            "extra_content": {"google": {"thought_signature": "test-signature"}}}
    inputs, instructions = wire._input_steps([
        {"role": "system", "content": " Test "},
        {"role": "user", "content": "Read"},
        {"role": "assistant", "tool_calls": [call]},
        {"role": "tool", "tool_call_id": "f1", "content": "ok"},
    ])
    assert instructions == "Test"
    assert inputs[1] == {"type": "thought", "signature": "test-signature"}
    assert inputs[-1]["name"] == "read"
    assert inputs[-1]["call_id"] == inputs[-2]["id"]
    events = [{"event_type": "step.start", "step": {"type": "thought"}},
              {"event_type": "step.delta", "delta": {"type": "thought_summary", "content": {"text": "Summary"}}},
              {"event_type": "step.start", "index": 1, "step": {"type": "model_output", "content": [{"type": "text", "text": "Answer"}]}},
              {"event_type": "interaction.completed", "interaction": {"status": "completed"}}]
    response = httpx.Response(200, text="data: {}\n" + "\n".join("data: " + json.dumps(e) for e in events))
    emitted, text = [], []
    monkeypatch.setattr(wire, "_emit_delta", lambda *args: emitted.append(args))
    wire._read_stream(response, None, text)
    assert emitted == [("thinking", "Summary"), ("text", "Answer")]
    assert text == ["Answer"]


@pytest.mark.parametrize(("status", "attempts"), [(401, 2), (403, 1), (404, 1)])
def test_only_unauthorized_can_refresh_once(tmp_path, monkeypatch, status, attempts):
    from jaeger_models import ultra_interactions as wire

    monkeypatch.setattr(wire, "connected", lambda root: True)
    monkeypatch.setattr(wire, "access_token", lambda root, rejected=None: "new" if rejected == "old" else "old")
    model = wire.UltraModel("google-ai-ultra:gemini-4-neon", tmp_path, 10)
    seen = []

    def denied(body, headers, cancel_event):
        seen.append(headers["Authorization"])
        raise wire.PlanAccessDenied(status, "credentials")

    monkeypatch.setattr(model, "_send", denied)
    with pytest.raises(wire.PlanAccessDenied):
        model.complete([{"role": "user", "content": "test"}])
    assert seen == ["Bearer old", "Bearer new"][:attempts]
