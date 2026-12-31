"""Usage telemetry must label and price a call from what the client object knows.

Regression for the 2026-12-14 defect: with a saved Ollama Cloud key,
``build_default_model('deepseek-v4-pro:0813-cloud')`` returns an ``OpenAICompatModel``
whose model name has the ``:cloud`` marker stripped (``cloud_request_name``) and whose
base URL is ``https://ollama.com/v1``. Pricing that only inspects the model-id string
then records the hosted call as provider ``ollama_local`` at $0, so the daily cloud
budget undercounts real cloud spend.
"""

from __future__ import annotations

import pytest

from jaeger_models.provider_telemetry import (
    ModelUsageLedger,
    estimate_model_pricing,
)
from jaeger_models.providers import (
    OpenAICompatModel,
    build_default_model,
    cloud_request_name,
    ollama_cloud_base_url,
)


CLOUD_URL = "https://ollama.com/v1"
LOCAL_URL = "http://127.0.0.1:11434"


def test_cloud_request_name_strips_the_marker_the_label_depends_on() -> None:
    # The defect's precondition: the hosted request name carries no `:cloud` marker.
    assert cloud_request_name("deepseek-v4-pro:0813-cloud") == "deepseek-v4-pro:0813"


def test_hosted_openai_compat_client_prices_as_ollama_cloud() -> None:
    client = OpenAICompatModel(
        cloud_request_name("deepseek-v4-pro:0813-cloud"),
        api_key="test-key-not-real",
        base_url=CLOUD_URL,
        require_api_key=True,
    )
    pricing = estimate_model_pricing(client.model_id, client=client)

    assert pricing.provider == "ollama_cloud"
    assert pricing.data_residency != "local_on_device"
    assert pricing.data_residency == "cloud_standard"
    assert pricing.pricing_source == "estimated"
    # Hosted prices, not the free local tier.
    assert pricing.input_per_mtok_usd > 0.0
    assert pricing.output_per_mtok_usd > 0.0
    assert pricing.estimate_turn_cost_usd(prompt_tokens=5_225, completion_tokens=58) > 0.0
    # The reference table entry for deepseek is reused unchanged.
    assert (pricing.input_per_mtok_usd, pricing.output_per_mtok_usd) == (0.55, 2.19)


def test_local_ollama_client_stays_local_and_free() -> None:
    local = OpenAICompatModel("deepseek-v4-pro:0813", api_key="", base_url=LOCAL_URL)
    pricing = estimate_model_pricing(local.model_id, client=local)

    assert pricing.provider == "ollama_local"
    assert pricing.data_residency == "local_on_device"
    assert pricing.pricing_source == "local_free"
    assert pricing.input_per_mtok_usd == 0.0
    assert pricing.output_per_mtok_usd == 0.0
    assert pricing.estimate_turn_cost_usd(prompt_tokens=5_225, completion_tokens=58) == 0.0


def test_loopback_openai_compat_client_without_key_stays_local_and_free() -> None:
    # A keyless OpenAI-compatible server on loopback is local compute, even with an
    # OpenAI-style model name.
    local = OpenAICompatModel("gpt-4o", api_key="", base_url="http://localhost:8000/v1")
    pricing = estimate_model_pricing(local.model_id, client=local)

    assert pricing.provider == "ollama_local"
    assert pricing.data_residency == "local_on_device"
    assert pricing.pricing_source == "local_free"
    assert pricing.input_per_mtok_usd == 0.0


def test_string_only_caller_keeps_legacy_behaviour() -> None:
    # Existing callers that pass only a model id and a provider string are unchanged.
    assert estimate_model_pricing("deepseek-v4-pro:0813-cloud").provider == "ollama_cloud"
    assert estimate_model_pricing("deepseek-v4-pro:0813").provider == "ollama_local"
    assert estimate_model_pricing("deepseek-v4-pro:0813", provider="ollama_cloud").provider == "ollama_cloud"
    assert estimate_model_pricing("qwen3:14b").provider == "ollama_local"
    # Local engines keep their own provider names and stay free.
    for mid, prov in (
        ("omlx:Qwen4-35B-A3B-oQ3e-mtp", "omlx_local"),
        ("mlx:mlx-community/Qwen3-8B-4bit", "local_mlx"),
        ("gguf:Sample-Chat-Q4_K_M", "local_gguf"),
    ):
        p = estimate_model_pricing(mid)
        assert p.provider == prov
        assert p.data_residency == "local_on_device"
        assert p.input_per_mtok_usd == 0.0


def test_other_cloud_providers_via_client_keep_their_provider() -> None:
    # A real OpenAI endpoint reached through the OpenAI-compatible client is OpenAI,
    # not Ollama Cloud, and not free.
    oai = OpenAICompatModel("gpt-4o", api_key="test-key-not-real", base_url="https://api.openai.com/v1")
    p = estimate_model_pricing(oai.model_id, client=oai)
    assert p.provider == "openai"
    assert p.data_residency == "cloud_standard"
    assert (p.input_per_mtok_usd, p.output_per_mtok_usd) == (2.50, 10.00)


def test_build_default_model_with_saved_cloud_key_prices_as_ollama_cloud(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OLLAMA_API_KEY", "test-key-not-real")
    monkeypatch.delenv("OLLAMA_CLOUD_BASE_URL", raising=False)
    assert ollama_cloud_base_url() == CLOUD_URL

    client = build_default_model(model="deepseek-v4-pro:0813-cloud")
    assert isinstance(client, OpenAICompatModel)
    # The exact shape the defect describes: marker gone, hosted URL, key in use.
    assert client.model_id == "deepseek-v4-pro:0813"
    assert ":cloud" not in client.model_id

    pricing = estimate_model_pricing(client.model_id, client=client)
    assert pricing.provider == "ollama_cloud"
    assert pricing.data_residency == "cloud_standard"
    assert pricing.estimate_turn_cost_usd(prompt_tokens=5_225, completion_tokens=58) > 0.0


def test_ledger_records_hosted_call_as_cloud_spend(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OLLAMA_API_KEY", "test-key-not-real")
    monkeypatch.delenv("OLLAMA_CLOUD_BASE_URL", raising=False)
    client = build_default_model(model="deepseek-v4-pro:0813-cloud")
    assert isinstance(client, OpenAICompatModel)

    ledger = ModelUsageLedger(tmp_path / "model_telemetry.sqlite3")
    # estimated_cost_usd is omitted on purpose: the ledger must derive it.
    event = ledger.record_call(
        model_id=client.model_id,
        provider="ollama_local",  # what the gateway's string inference reports today
        prompt_tokens=5_225,
        completion_tokens=58,
        client=client,
    )
    assert event["provider"] == "ollama_cloud"
    assert event["estimated_cost_usd"] > 0.0

    summary = ledger.summarize(window_days=1)
    assert summary["total_calls"] == 1
    assert summary["total_estimated_cost_usd"] > 0.0
    assert summary["models"][0]["provider"] == "ollama_cloud"
    assert ledger.spend_in_window(window_s=86400.0) > 0.0


def test_ledger_without_client_facts_keeps_legacy_behaviour(tmp_path) -> None:
    ledger = ModelUsageLedger(tmp_path / "model_telemetry.sqlite3")
    local = ledger.record_call(model_id="deepseek-v4-pro:0813", provider="ollama_local", prompt_tokens=100, completion_tokens=10)
    assert local["provider"] == "ollama_local"
    assert local["estimated_cost_usd"] == 0.0
    legacy = ledger.record_call(model_id="deepseek-v4-pro:0813-cloud", provider="ollama_cloud", prompt_tokens=100_000, completion_tokens=10_000)
    assert legacy["provider"] == "ollama_cloud"
    assert legacy["estimated_cost_usd"] > 0.0


@pytest.mark.parametrize("route", ["deepseek-v4-pro:0813-cloud", "qwen:32b-cloud", "ollama_cloud:glm-5.4"])
def test_cloud_through_local_daemon(route, monkeypatch, tmp_path):
    monkeypatch.setenv("OLLAMA_API_KEY", "")
    client = build_default_model(model=route, ollama_url=LOCAL_URL)
    pricing = estimate_model_pricing(client.model_id, client=client)
    assert pricing.provider == "ollama_cloud"
    assert pricing.data_residency == "cloud_standard"
    ledger = ModelUsageLedger(tmp_path / "usage.sqlite3")
    event = ledger.record_call(model_id=client.model_id, provider="ollama_local",
                               client=client, prompt_tokens=10000)
    assert event["provider"] == "ollama_cloud"
    assert ledger.spend_in_window() > 0


def test_local_gpt_oss_not_charged_by_name(tmp_path):
    model = "gpt-oss:120b"
    pricing = estimate_model_pricing(model, provider="ollama_local")
    assert pricing.pricing_source == "local_free"
    ledger = ModelUsageLedger(tmp_path / "usage.sqlite3")
    client = OpenAICompatModel(model, api_key="", base_url=LOCAL_URL)
    event = ledger.record_call(model_id=model, provider="ollama_local", client=client, prompt_tokens=10000)
    assert event["provider"] == "ollama_local"
    assert ledger.spend_in_window() == 0


def test_ollama_cloud_prefix_and_stub_override_local_guess():
    for model, size in (("ollama_cloud:glm-5.4", None), ("glm-5.4", 300)):
        price = estimate_model_pricing(model, provider="ollama_local", size_bytes=size)
        assert price.provider == "ollama_cloud"
        assert price.input_per_mtok_usd > 0


@pytest.mark.parametrize("route,expected", [("gpt-oss:120b", "ollama_local"),
                                            ("ollama_cloud:gpt-oss:120b", "ollama_cloud")])
def test_native_ollama_overrides_gateway_gpt_guess(route, expected, monkeypatch):
    monkeypatch.setenv("OLLAMA_API_KEY", "")
    client = build_default_model(model=route, ollama_url=LOCAL_URL)
    price = estimate_model_pricing(client.model_id, provider="openai", client=client)
    assert price.provider == expected
    assert (price.pricing_source == "local_free") == (expected == "ollama_local")


