"""Regression tests for model provider P0/P1 audit fixes."""

from __future__ import annotations

import pytest

from jaeger_models import (
    AnthropicModel,
    HybridRoutingConfig,
    OpenAICompatModel,
    PreflightGate,
    PreflightGuardedModel,
    ProviderConfigStore,
    build_default_model,
    infer_local_model_backend,
    infer_provider_key,
)
from jaeger_models.cli_subscription_binary import scrub_subscription_cli_env
from jaeger_models.codex_oauth import CodexOAuthFallbackError, _consume_codex_sse_line
from jaeger_models.intelligence_manager import IntelligenceUsageManager


def test_scrub_subscription_cli_env_strips_metered_api_keys_and_gateway_secrets():
    raw = {
        "PATH": "/usr/bin",
        "HOME": "/tmp/home",
        "CODEX_HOME": "/tmp/codex",
        "OPENAI_API_KEY": "sk-paid",
        "OPENAI_BASE_URL": "https://paid.example/v1",
        "ANTHROPIC_API_KEY": "sk-ant-paid",
        "GEMINI_API_KEY": "gem-paid",
        "GOOGLE_API_KEY": "goog-paid",
        "XAI_API_KEY": "xai-paid",
        "OPENROUTER_API_KEY": "or-paid",
        "JAEGER_GATEWAY_TOKEN": "gw-secret",
        "JAEGER_SECRET_FOO": "secret",
    }
    clean = scrub_subscription_cli_env(raw)
    assert clean["PATH"] == "/usr/bin"
    assert clean["HOME"] == "/tmp/home"
    assert clean["CODEX_HOME"] == "/tmp/codex"
    assert clean["NO_COLOR"] == "1"
    for forbidden in (
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "XAI_API_KEY",
        "OPENROUTER_API_KEY",
        "JAEGER_GATEWAY_TOKEN",
        "JAEGER_SECRET_FOO",
    ):
        assert forbidden not in clean


def test_preflight_guarded_model_classifies_metered_api_models_as_cloud():
    cfg = HybridRoutingConfig(daily_cloud_budget_usd=1.0, autonomous_cloud_budget_usd=0.5)

    class _OverBudgetLedger:
        def spend_in_window(self, window_s: float = 86400.0) -> float:
            return 2.5

    gate = PreflightGate(config=cfg, ledger=_OverBudgetLedger())
    openai_m = OpenAICompatModel("gpt-5", api_key="k", provider_id="openai", route_id="openai:gpt-5")
    guarded_openai = PreflightGuardedModel(openai_m, gate=gate, allow_local_fallback=False)
    assert guarded_openai.model_id == "openai:gpt-5"
    dec = gate.evaluate(guarded_openai.model_id)
    assert dec.is_cloud is True
    assert dec.allowed is False
    assert dec.blocked_by == "budget_cap"

    anth_m = AnthropicModel("claude-sonnet-4-5", api_key="k", route_id="anthropic:claude-sonnet-4-5")
    guarded_anth = PreflightGuardedModel(anth_m, gate=gate, allow_local_fallback=False)
    assert guarded_anth.model_id == "anthropic:claude-sonnet-4-5"
    dec_anth = gate.evaluate(guarded_anth.model_id)
    assert dec_anth.is_cloud is True
    assert dec_anth.allowed is False

    # Included $0 subscriptions must not be hard-blocked by metered USD spend cap
    dec_sub = gate.evaluate("codex:gpt-6.3-astra")
    assert dec_sub.is_cloud is True
    assert dec_sub.allowed is True


def test_google_prefix_routes_to_gemini_not_ollama(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    m = build_default_model(model="google:gemini-2.5-pro")
    assert isinstance(m, OpenAICompatModel)
    assert m.route_id == "gemini:gemini-2.5-pro"


def test_optional_providers_classified_correctly_for_preflight_and_local_backend():
    assert infer_provider_key("groq:llama-3.3-70b") == "groq"
    assert infer_provider_key("nous:hermes-3-70b") == "nous"
    assert infer_provider_key("google-ai-ultra:gemini-4-neon") == "google-ai-ultra"
    assert infer_local_model_backend("groq:llama-3.3-70b") is None
    assert infer_local_model_backend("lmstudio:qwen3") == "lmstudio"


def test_provider_config_lists_omlx_as_local_not_keyed_cloud(tmp_path):
    store = ProviderConfigStore(tmp_path)
    providers = {p["id"]: p for p in store.list_providers(probe_ollama=False)}
    assert providers["omlx"]["configured"] is True
    assert "OMLX_API_KEY" not in providers["omlx"]["detail"]


def test_codex_sse_error_after_delta_marks_emitted_delta():
    err_line = 'data: {"type": "response.failed", "error": {"message": "boom"}}'
    with pytest.raises(CodexOAuthFallbackError) as exc_info:
        _consume_codex_sse_line(err_line, ["partial"], [])
    assert exc_info.value.emitted_delta is True

    with pytest.raises(CodexOAuthFallbackError) as exc_info_clean:
        _consume_codex_sse_line(err_line, [], [])
    assert exc_info_clean.value.emitted_delta is False


def test_intelligence_manager_preserve_suspension_keeps_active_exhaustion(tmp_path):
    mgr = IntelligenceUsageManager(tmp_path / "intel.sqlite3")
    mgr.upsert_connection("chatgpt", status="connected", qualified=True, model_id="codex:gpt-6.3-astra")
    import time

    mgr.mark_exhausted("chatgpt", reset_at=time.time() + 300.0, reason="429")
    before = mgr.get_connection("chatgpt")
    assert before is not None and before["suspended"] is True

    mgr.upsert_connection(
        "chatgpt",
        status="connected",
        qualified=True,
        model_id="codex:gpt-6.3-astra",
        preserve_suspension=True,
    )
    after = mgr.get_connection("chatgpt")
    assert after is not None and after["suspended"] is True
