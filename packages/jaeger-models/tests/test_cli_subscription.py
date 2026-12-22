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

    pretty_grok = json.dumps(
        {
            "text": "GROK_OK",
            "result": "GROK_OK",
            "is_error": False,
            "usage": {"input_tokens": 200, "output_tokens": 12, "cache_read_input_tokens": 50},
        },
        indent=2,
    )
    text2, usage2 = _parse_json_cli_output(pretty_grok, "grok")
    assert text2 == "GROK_OK"
    assert usage2 == {"prompt_tokens": 200, "completion_tokens": 12, "cached_tokens": 50}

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
        # Even if caller passes full model_id as provider (e.g. stale cache), residency stays cloud_standard.
        pricing_dirty = estimate_model_pricing(mid, provider=mid)
        assert pricing_dirty.provider == prov
        assert pricing_dirty.data_residency == "cloud_standard"
        built = build_default_model(model=mid)
        assert isinstance(built, CliSubscriptionModel)
        assert built.model_id == mid


def test_cli_subscription_complete_codex_subprocess(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAEGER_CODEX_TRANSPORT", "cli")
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
        res = model.complete([
            {"role": "system", "content": "You are Jaeger."},
            {"role": "user", "content": "Reply OK"},
        ])
    assert res["content"] == "OK"
    assert res["model"] == "codex:gpt-6-sol"
    assert res["served_model"] == "gpt-6-sol"
    assert res["provider"] == "codex"
    assert res["usage"]["completion_tokens"] == 2
    cmd = popen_mock.call_args.args[0]
    assert cmd[:6] == ["/opt/homebrew/bin/codex", "exec", "--skip-git-repo-check", "-s", "read-only", "--json"]
    assert "-C" in cmd
    assert any("developer_instructions=" in arg and "You are Jaeger." in arg for arg in cmd)
    assert "-m" in cmd and "gpt-6-sol" in cmd


def test_cli_subscription_codex_prefers_direct_oauth_and_falls_back_to_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("JAEGER_CODEX_TRANSPORT", raising=False)
    oauth_reply = {
        "content": "I am Jaeger.",
        "tool_calls": [],
        "thinking": "",
        "model": "codex:gpt-6-sol",
        "served_model": "gpt-6-sol",
        "streamed": True,
        "transport": "codex_oauth",
        "usage": {"prompt_tokens": 20, "completion_tokens": 4, "cached_tokens": 0},
    }
    with patch("jaeger_models.cli_subscription.complete_codex_oauth", return_value=oauth_reply) as oauth_mock:
        model = CliSubscriptionModel("codex:gpt-6-sol")
        res = model.complete([{"role": "system", "content": "You are Jaeger."}, {"role": "user", "content": "Who are you?"}])
    oauth_mock.assert_called_once()
    assert res["content"] == "I am Jaeger."
    assert res["transport"] == "codex_oauth"

    # When OAuth raises CodexOAuthFallbackError, CLI fallback kicks in cleanly.
    from jaeger_models.codex_oauth import CodexOAuthFallbackError

    fake_proc = MagicMock()
    fake_proc.returncode = 0
    fake_proc.communicate.return_value = (
        json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "CLI_FALLBACK_OK"}}),
        "",
    )
    with patch("jaeger_models.cli_subscription.complete_codex_oauth", side_effect=CodexOAuthFallbackError("401")), \
         patch("jaeger_models.cli_subscription._find_binary", return_value="/opt/homebrew/bin/codex"), \
         patch("jaeger_models.cli_subscription.subprocess.Popen", return_value=fake_proc):
        res2 = model.complete([{"role": "user", "content": "Ping"}])
    assert res2["content"] == "CLI_FALLBACK_OK"


def test_cli_subscription_timeout_kills_process(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JAEGER_CODEX_TRANSPORT", "cli")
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
         patch("jaeger_models.cli_subscription.discover_agy_subscription_models", return_value=[]), \
         patch("jaeger_models.cli_subscription.discover_grok_subscription_models", return_value=[{"id": "grok:grok-4.7", "provider": "grok"}]), \
         patch("jaeger_models.cli_subscription._claude_authenticated", return_value=False), \
         patch("jaeger_models.cli_subscription._gemini_cli_authenticated", return_value=False):
        entries = discover_cli_subscription_models()
    ids = [e["id"] for e in entries]
    assert "codex:gpt-6-sol" in ids
    assert "grok:grok-4.7" in ids
    assert "claude:default" not in ids
    assert "gemini-cli:default" not in ids


def test_parse_grok_models_and_usage_json() -> None:
    from jaeger_models.grok_cli import parse_grok_models_output, parse_grok_usage_json

    models_raw = (
        "You are logged in with cursor.com.\n\n"
        "Default model: grok-4.7\n\n"
        "Available models:\n"
        "  - default\n"
        "  * grok-4.7 (default)\n"
        "  - grok-4.6\n"
        "  - gpt-6.3-astra\n"
        "  - claude-opus-5-6\n"
    )
    parsed = parse_grok_models_output(models_raw)
    assert [slug for slug, _ in parsed] == ["default", "grok-4.7", "grok-4.6", "gpt-6.3-astra", "claude-opus-5-6"]

    usage_raw = json.dumps({
        "status": "ok",
        "plan": "Super",
        "period": "weekly",
        "usedPercent": 81.23,
        "resetsAt": "2026-12-26T19:56:00Z",
    })
    usage = parse_grok_usage_json(usage_raw)
    assert usage is not None
    assert usage["remaining_percent"] == 18.8
    assert usage["used_percent"] == 81.2
    assert usage["resets_at"] == "2026-12-26T19:56:00Z"
    assert usage["plan"] == "Super"


def test_read_codex_rate_limits_from_rollout(tmp_path) -> None:
    from jaeger_models.cli_subscription import read_codex_rate_limits

    day_dir = tmp_path / "2026" / "12" / "21"
    day_dir.mkdir(parents=True)
    rollout = day_dir / "rollout-1.jsonl"
    rollout.write_text(
        json.dumps({"type": "event_msg", "payload": {"type": "token_count", "rate_limits": {
            "primary": {"used_percent": 23.0, "window_minutes": 10080, "resets_at": 1_798_331_319},
            "secondary": None,
            "plan_type": "prolite",
        }}}) + "\n",
        encoding="utf-8",
    )
    parsed = read_codex_rate_limits(sessions_dir=tmp_path, now=1_798_000_000.0)
    assert parsed is not None
    assert parsed["remaining_percent"] == 77.0
    assert parsed["used_percent"] == 23.0
    assert parsed["plan"] == "prolite"
    assert parsed["resets_at"].startswith("2026-12-27T")

    # Once reset timestamp passes, remaining quota recovers to 100%.
    after_reset = read_codex_rate_limits(sessions_dir=tmp_path, now=1_798_400_000.0)
    assert after_reset is not None
    assert after_reset["remaining_percent"] == 100.0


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


def test_parse_agy_models_usage_and_json_output() -> None:
    from jaeger_models.antigravity_cli import (
        parse_agy_json_output,
        parse_agy_models_output,
        parse_agy_usage_output,
    )

    models_raw = (
        "\r\u280b Fetching available models..."
        "gemini-4-neon-high            Gemini Neon (High)\n"
        "claude-opus-5-5-high          Claude Opus 5.5 (High)\n"
    )
    parsed = parse_agy_models_output(models_raw)
    assert parsed == [
        ("gemini-4-neon-high", "Gemini Neon (High)"),
        ("claude-opus-5-5-high", "Claude Opus 5.5 (High)"),
    ]

    usage_raw = (
        "Quota:\n"
        "Gemini Models          Weekly Limit Remaining     47%   2026-12-23 09:05 PST\n"
        "Gemini Models          Five Hour Limit Remaining  81%   2026-12-22 00:17 PST\n"
        "Claude and GPT models  Weekly Limit Remaining     100%  \n"
        "Claude and GPT models  Five Hour Limit Remaining  100%  \n"
    )
    usage = parse_agy_usage_output(usage_raw)
    assert usage["gemini"]["remaining_percent"] == 47.0
    assert usage["gemini"]["five_hour_remaining_percent"] == 81
    assert usage["gemini"]["weekly_remaining_percent"] == 47
    assert usage["gemini"]["resets_at"].startswith("2026-12-23T09:05:00")
    assert usage["claude"]["remaining_percent"] == 100.0

    # Non-TTY machine-readable TSV + ISO-8601 UTC output emitted when piped.
    tsv_models = "gemini-4-neon-high\tGemini Neon (High)\nclaude-opus-5-5-high\tClaude Opus 5.5 (High)\n"
    assert parse_agy_models_output(tsv_models) == [
        ("gemini-4-neon-high", "Gemini Neon (High)"),
        ("claude-opus-5-5-high", "Claude Opus 5.5 (High)"),
    ]
    tsv_usage = (
        "Gemini Models\tWeekly Limit Remaining\t47%\t2026-12-23T17:05:30Z\n"
        "Gemini Models\tFive Hour Limit Remaining\t78%\t2026-12-22T08:17:13Z\n"
        "Claude and GPT models\tWeekly Limit Remaining\t100%\t\n"
        "Claude and GPT models\tFive Hour Limit Remaining\t100%\t\n"
    )
    usage2 = parse_agy_usage_output(tsv_usage)
    assert usage2["gemini"]["remaining_percent"] == 47.0
    assert usage2["gemini"]["resets_at"] == "2026-12-23T17:05:30+00:00"
    assert usage2["claude"]["remaining_percent"] == 100.0

    resp, tokens = parse_agy_json_output(
        json.dumps({
            "status": "SUCCESS",
            "response": "OK\n",
            "usage": {"input_tokens": 100, "output_tokens": 5, "cache_read_tokens": 12},
        })
    )
    assert resp == "OK"
    assert tokens == {"prompt_tokens": 100, "completion_tokens": 5, "cached_tokens": 12}


def test_subscription_bucket_fallbacks_rotates_healthy_buckets_only() -> None:
    from jaeger_models import subscription_bucket_fallbacks

    discovered = [
        {"id": "codex:gpt-6-sol", "provider": "codex"},
        {"id": "agy-gemini:gemini-4-neon-high", "provider": "agy-gemini", "provider_usage": {"remaining_percent": 0.0}},
        {"id": "agy-claude:claude-opus-5-5-high", "provider": "agy-claude", "provider_usage": {"remaining_percent": 100.0}},
        {"id": "grok:default", "provider": "grok"},
    ]
    with patch("jaeger_models.cli_subscription.discover_cli_subscription_models", return_value=discovered):
        chain = subscription_bucket_fallbacks("codex:gpt-6-sol")
    assert chain == ["agy-claude:claude-opus-5-5-high", "grok:default"]


def test_agy_subscription_complete_subprocess() -> None:
    fake_proc = MagicMock()
    fake_proc.returncode = 0
    fake_proc.communicate.return_value = (
        json.dumps({"status": "SUCCESS", "response": "Neon OK", "usage": {"input_tokens": 40, "output_tokens": 3}}),
        "",
    )
    with patch("jaeger_models.cli_subscription.find_agy_binary", return_value="/Users/test/.local/bin/agy"), \
         patch("jaeger_models.cli_subscription.subprocess.Popen", return_value=fake_proc) as popen_mock:
        model = CliSubscriptionModel("agy-gemini:gemini-4-neon-high", timeout_s=30.0)
        res = model.complete([{"role": "user", "content": "Say Neon OK"}])
    assert res["content"] == "Neon OK"
    assert res["served_model"] == "gemini-4-neon-high"
    assert res["usage"]["completion_tokens"] == 3
    cmd = popen_mock.call_args.args[0]
    assert cmd[:6] == ["/Users/test/.local/bin/agy", "-p", "Say Neon OK", "--output-format", "stream-json", "--disable-slash-commands"]
    assert cmd[6:8] == ["--model", "gemini-4-neon-high"]
