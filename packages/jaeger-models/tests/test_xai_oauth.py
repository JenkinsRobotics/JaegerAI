"""Unit tests for native xAI Grok OAuth 2.0 device-code auth and XaiOAuthModel."""

from __future__ import annotations

import base64
import json
import time
from unittest.mock import patch

import pytest

from jaeger_models import (
    XaiOAuthError,
    XaiOAuthModel,
    estimate_model_pricing,
    infer_provider_key,
    is_cloud_model_id,
    list_xai_oauth_models,
    poll_xai_device_token,
    refresh_xai_tokens,
    request_xai_device_code,
    xai_token_is_expiring,
)
from jaeger_models.xai_oauth import validate_xai_https_url


def _make_jwt(exp: float) -> str:
    hdr = base64.urlsafe_b64encode(b'{"alg":"RS256"}').decode().rstrip("=")
    body = base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).decode().rstrip("=")
    return f"{hdr}.{body}.sig"


def test_validate_xai_https_url_pins_scheme_and_origin() -> None:
    assert validate_xai_https_url("https://auth.x.ai/oauth2/token") == "https://auth.x.ai/oauth2/token"
    assert validate_xai_https_url("https://x.ai/grok") == "https://x.ai/grok"
    for bad in ("http://auth.x.ai/token", "https://evil-x.ai/token", "https://x.ai.evil.com/token", ""):
        with pytest.raises(XaiOAuthError):
            validate_xai_https_url(bad)


def test_xai_token_is_expiring_uses_adaptive_lead_time() -> None:
    now = 1_700_000_000.0
    assert xai_token_is_expiring(_make_jwt(now + 60), now=now) is True
    assert xai_token_is_expiring(_make_jwt(now + 600), now=now) is False
    assert xai_token_is_expiring(_make_jwt(now + 5 * 3600), now=now) is False
    assert xai_token_is_expiring(_make_jwt(now + 50 * 60), now=now) is True


def test_device_code_request_and_poll_states() -> None:
    with patch(
        "jaeger_models.xai_oauth._http_json",
        return_value=(
            200,
            {
                "device_code": "dc-1",
                "user_code": "ABCD-1234",
                "verification_uri": "https://auth.x.ai/device",
                "verification_uri_complete": "https://auth.x.ai/device?user_code=ABCD-1234",
                "expires_in": 600,
                "interval": 5,
            },
            "",
        ),
    ):
        dev = request_xai_device_code()
    assert dev["user_code"] == "ABCD-1234"
    assert dev["verification_uri_complete"].startswith("https://auth.x.ai/")

    with patch("jaeger_models.xai_oauth._http_json", return_value=(400, {"error": "authorization_pending"}, "")):
        assert poll_xai_device_token("https://auth.x.ai/oauth2/token", "dc-1") == ("pending", None)

    with patch("jaeger_models.xai_oauth._http_json", return_value=(400, {"error": "slow_down"}, "")):
        assert poll_xai_device_token("https://auth.x.ai/oauth2/token", "dc-1") == ("slow_down", None)

    with patch(
        "jaeger_models.xai_oauth._http_json",
        return_value=(200, {"access_token": "acc-1", "refresh_token": "ref-1", "expires_in": 3600}, ""),
    ):
        state, tokens = poll_xai_device_token("https://auth.x.ai/oauth2/token", "dc-1")
    assert state == "ok"
    assert tokens is not None and tokens["access_token"] == "acc-1" and tokens["refresh_token"] == "ref-1"


def test_refresh_xai_tokens_rotates_and_classifies_errors() -> None:
    with patch(
        "jaeger_models.xai_oauth._http_json",
        return_value=(200, {"access_token": "acc-2", "refresh_token": "ref-2"}, ""),
    ):
        out = refresh_xai_tokens("ref-1", token_endpoint="https://auth.x.ai/oauth2/token")
    assert out["access_token"] == "acc-2"
    assert out["refresh_token"] == "ref-2"

    with patch("jaeger_models.xai_oauth._http_json", return_value=(403, {"error": "forbidden"}, "tier denied")):
        with pytest.raises(XaiOAuthError) as exc_info:
            refresh_xai_tokens("ref-1", token_endpoint="https://auth.x.ai/oauth2/token")
        assert exc_info.value.code == "xai_oauth_tier_denied"
        assert exc_info.value.relogin_required is False

    with patch("jaeger_models.xai_oauth._http_json", return_value=(401, {"error": "invalid_grant"}, "expired")):
        with pytest.raises(XaiOAuthError) as exc_info:
            refresh_xai_tokens("ref-1", token_endpoint="https://auth.x.ai/oauth2/token")
        assert exc_info.value.relogin_required is True


def test_xai_oauth_model_classification_and_complete() -> None:
    assert is_cloud_model_id("xai-oauth:grok-4") is True
    assert infer_provider_key("xai-oauth:grok-4") == "xai-oauth"
    pricing = estimate_model_pricing("xai-oauth:grok-4", provider="xai-oauth")
    assert pricing.provider == "xai-oauth"
    assert pricing.data_residency == "cloud_standard"
    assert pricing.pricing_source == "subscription"
    assert pricing.input_per_mtok_usd == 0.0

    with patch("jaeger_models.xai_oauth.OpenAICompatModel.complete", return_value={"content": "GROK_OK", "tool_calls": []}):
        model = XaiOAuthModel("grok-4", token_provider=lambda: "tok-live")
        res = model.complete([{"role": "user", "content": "hi"}])
    assert res["content"] == "GROK_OK"
    assert res["model"] == "xai-oauth:grok-4"
    assert res["provider"] == "xai-oauth"
    assert res["served_model"] == "grok-4"


def test_list_xai_oauth_models_filters_non_chat_and_falls_back() -> None:
    with patch(
        "jaeger_models.xai_oauth._http_json",
        return_value=(200, {"data": [{"id": "grok-4"}, {"id": "grok-2-image-1212"}]}, ""),
    ):
        rows = list_xai_oauth_models("tok")
    assert [r["id"] for r in rows] == ["xai-oauth:grok-4"]
