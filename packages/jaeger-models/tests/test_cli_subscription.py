"""Unit tests for subscription-backed CLI model adapters (`codex:`, `grok:`, `claude:`, `gemini-cli:`)."""

from __future__ import annotations

import json
import subprocess
from unittest.mock import MagicMock, patch

import pytest

from jaeger_models import (
    CliSubscriptionModel,
    build_default_model,
    discover_cli_subscription_models,
    estimate_model_pricing,
    infer_provider_key,
    is_cloud_model_id,
)
from jaeger_models.cli_subscription import (
    _parse_codex_ndjson,
    _parse_json_cli_output,
    _render_transcript_prompt,
)
from jaeger_models.route_readiness import check_model_route


def test_render_transcript_prompt_single_user_and_multi_turn() -> None:
    assert _render_transcript_prompt([{"role": "user", "content": "Say hi"}]) == "Say hi"
    multi = _render_transcript_prompt([
        {"role": "system", "content": "Be concise."},
        {"role": "user", "content": "One"},
        {"role": "assistant", "content": "Two"},
        {"role": "tool", "name": "read_file", "content": "file body"},
        {"role": "user", "content": "Three"},
    ])
    assert "System instructions:\nBe concise." in multi
    assert "User:\nOne" in multi
    assert "Assistant:\nTwo" in multi
    assert "Tool (read_file) result:\nfile body" in multi
    assert "User:\nThree" in multi


def test_parse_codex_ndjson_extracts_message_and_usage() -> None:
    ndjson = "\n".join([
        json.dumps({"type": "thread.started", "thread_id": "t1"}),
        json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "Hello from Codex"}}),
        json.dumps({"type": "turn.completed", "usage": {"input_tokens": 120, "cached_input_tokens": 20, "output_tokens": 8}}),
    ])
    text, usage = _parse_codex_ndjson(ndjson)
    assert text == "Hello from Codex"
    assert usage == {"prompt_tokens": 120, "completion_tokens": 8, "cached_tokens": 20}


def test_parse_codex_ndjson_raises_on_failed_turn() -> None:
    ndjson = json.dumps({"type": "turn.failed", "error": {"message": "rate limit reached"}})
    with pytest.raises(RuntimeError, match="rate limit reached"):
        _parse_codex_ndjson(ndjson)


def test_parse_json_cli_output_extracts_result_and_errors() -> None:
    text, usage = _parse_json_cli_output(json.dumps({"result": "Grok reply"}), "grok")
    assert text == "Grok reply"
    assert usage == {}

    with pytest.raises(RuntimeError, match="Not signed in"):
        _parse_json_cli_output(json.dumps({"is_error": True, "result": "Not signed in"}), "grok")


def test_cloud_classification_pricing_and_builder() -> None:
    for mid, prov in (
        ("codex:gpt-6-sol", "codex"),
        ("grok:default", "grok"),
        ("claude:default", "claude"),
        ("gemini-cli:default", "gemini-cli"),
    ):
        assert is_cloud_model_id(mid) is True
        assert infer_provider_key(mid) == prov
        pricing = estimate_model_pricing(mid, provider=prov)
        assert pricing.provider == prov
        assert pricing.data_residency == "cloud_standard"
        assert pricing.pricing_source == "subscription"
        assert pricing.input_per_mtok_usd == 0.0
        assert pricing.output_per_mtok_usd == 0.0
        built = build_default_model(model=mid)
        assert isinstance(built, CliSubscriptionModel)
        assert built.model_id == mid


def test_cli_subscription_complete_codex_subprocess() -> None:
    fake_proc = MagicMock()
    fake_proc.returncode = 0
    fake_proc.communicate.return_value = (
        "\n".join([
            json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "OK"}}),
            json.dumps({"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 2}}),
        ]),
        "",
    )
    with patch("jaeger_models.cli_subscription._find_binary", return_value="/opt/homebrew/bin/codex"), \
         patch("jaeger_models.cli_subscription.subprocess.Popen", return_value=fake_proc) as popen_mock:
        model = CliSubscriptionModel("codex:gpt-6-sol", timeout_s=30.0)
        res = model.complete([{"role": "user", "content": "Reply OK"}])
    assert res["content"] == "OK"
    assert res["model"] == "codex:gpt-6-sol"
    assert res["served_model"] == "gpt-6-sol"
    assert res["provider"] == "codex"
    assert res["usage"]["completion_tokens"] == 2
    cmd = popen_mock.call_args.args[0]
    assert cmd[:6] == ["/opt/homebrew/bin/codex", "exec", "--skip-git-repo-check", "-s", "read-only", "--json"]
    assert "-m" in cmd and "gpt-6-sol" in cmd


def test_cli_subscription_timeout_kills_process() -> None:
    fake_proc = MagicMock()
    fake_proc.communicate.side_effect = [subprocess.TimeoutExpired(cmd=["codex"], timeout=1.0), ("", "")]
    with patch("jaeger_models.cli_subscription._find_binary", return_value="/opt/homebrew/bin/codex"), \
         patch("jaeger_models.cli_subscription.subprocess.Popen", return_value=fake_proc):
        model = CliSubscriptionModel("codex:gpt-6-sol", timeout_s=1.0)
        with pytest.raises(RuntimeError, match="timed out"):
            model.complete([{"role": "user", "content": "Slow"}])
    fake_proc.kill.assert_called_once()


def test_discover_cli_subscription_models_filters_by_auth() -> None:
    with patch("jaeger_models.cli_subscription._find_binary", side_effect=lambda n: f"/bin/{n}"), \
         patch("jaeger_models.cli_subscription._codex_authenticated", return_value=True), \
         patch("jaeger_models.cli_subscription._grok_authenticated", return_value=True), \
         patch("jaeger_models.cli_subscription._claude_authenticated", return_value=False), \
         patch("jaeger_models.cli_subscription._gemini_cli_authenticated", return_value=False):
        entries = discover_cli_subscription_models()
    ids = [e["id"] for e in entries]
    assert "codex:gpt-6-sol" in ids
    assert "grok:default" in ids
    assert "claude:default" not in ids
    assert "gemini-cli:default" not in ids


def test_claude_authenticated_rejects_expired_token(tmp_path, monkeypatch) -> None:
    from jaeger_models.cli_subscription import _claude_authenticated

    fake_home = tmp_path / "home"
    creds = fake_home / ".claude" / ".credentials.json"
    creds.parent.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(fake_home))

    creds.write_text(json.dumps({"claudeAiOauth": {"accessToken": "tok", "expiresAt": 1_000}}), encoding="utf-8")
    assert _claude_authenticated() is False

    creds.write_text(json.dumps({"claudeAiOauth": {"accessToken": "tok", "expiresAt": 4_102_444_800_000}}), encoding="utf-8")
    assert _claude_authenticated() is True


def test_route_readiness_supports_cli_subscription() -> None:
    with patch("jaeger_models.cli_subscription._find_binary", return_value="/opt/homebrew/bin/codex"):
        static = check_model_route("codex:gpt-6-sol")
        assert static["provider"] == "codex"
        assert static["status"] == "configured"
        verified = check_model_route(
            "codex:gpt-6-sol",
            live_probe=lambda _m: {"served_model": "gpt-6-sol", "content": "OK"},
        )
        assert verified["verified"] is True
        assert verified["status"] == "verified"
