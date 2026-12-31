"""Ollama Cloud must keep working when the local Ollama app (127.0.0.1:11434) is not running.

Background: the owner's Ollama Cloud models vanished as soon as the Ollama.app was closed, because every
":cloud" tag was built as an OllamaModel aimed at the local server and OLLAMA_API_KEY was never read.
With a key present, cloud tags go directly to Ollama's hosted OpenAI-compatible endpoint (the pattern
Hermes uses); without one, the app-proxied path is kept unchanged.
"""
import pytest
from jaeger_models import providers
from jaeger_models.providers import (
    build_default_model,
    cloud_request_name,
    ollama_cloud_base_url,
    resolve_ollama_cloud_key,
)
from jaeger_models.route_readiness import check_model_route

CLOUD_TAG = "deepseek-v4-pro:0813-cloud"
LOCAL_TAG = "qwen3.5:9b"


@pytest.fixture
def no_ollama_env(monkeypatch):
    for name in ("OLLAMA_API_KEY", "OLLAMA_HOST", "OLLAMA_CLOUD_BASE_URL", "JAEGER_GATEWAY_OLLAMA_MODEL"):
        monkeypatch.delenv(name, raising=False)


def test_cloud_tag_with_key_goes_directly_to_ollama_cloud(no_ollama_env, monkeypatch):
    monkeypatch.setenv("OLLAMA_API_KEY", "fixture-key")
    model = build_default_model(model=CLOUD_TAG)
    assert isinstance(model, providers.OpenAICompatModel)
    assert model._base_url == "https://ollama.com/v1"
    assert model._api_key == "fixture-key"
    assert model._model == "deepseek-v4-pro:0813"


def test_cloud_tag_without_key_keeps_the_local_proxy_path(no_ollama_env):
    model = build_default_model(model=CLOUD_TAG)
    assert isinstance(model, providers.OllamaModel)
    assert model._base_url == "http://127.0.0.1:11434"


def test_local_ollama_models_are_not_rerouted_when_a_key_exists(no_ollama_env, monkeypatch):
    monkeypatch.setenv("OLLAMA_API_KEY", "fixture-key")
    model = build_default_model(model=LOCAL_TAG)
    assert isinstance(model, providers.OllamaModel)
    assert model._base_url == "http://127.0.0.1:11434"


@pytest.mark.parametrize(
    ("tag", "hosted"),
    [
        ("deepseek-v4-pro:0813-cloud", "deepseek-v4-pro:0813"),
        ("gpt-oss:120b-cloud", "gpt-oss:120b"),
        ("deepseek-v4-pro:0813-cloud", "deepseek-v4-pro:0813"),
        ("ollama_cloud:minimax-m3", "minimax-m3"),
        ("deepseek-v4-pro:0813", "deepseek-v4-pro:0813"),
    ],
)
def test_cloud_request_name_strips_only_the_cloud_marker(tag, hosted):
    assert cloud_request_name(tag) == hosted


def test_cloud_base_url_override_is_normalised(no_ollama_env, monkeypatch):
    assert ollama_cloud_base_url() == "https://ollama.com/v1"
    monkeypatch.setenv("OLLAMA_CLOUD_BASE_URL", "https://example.test/v1/")
    assert ollama_cloud_base_url() == "https://example.test/v1"


def test_key_resolution_ignores_blank_values(no_ollama_env, monkeypatch):
    assert resolve_ollama_cloud_key() == ""
    monkeypatch.setenv("OLLAMA_API_KEY", "  fixture-key  ")
    assert resolve_ollama_cloud_key() == "fixture-key"


def test_readiness_reports_the_direct_endpoint_when_a_key_exists(no_ollama_env, monkeypatch):
    monkeypatch.setenv("OLLAMA_API_KEY", "fixture-key")
    route = check_model_route(CLOUD_TAG)
    assert route["provider"] == "ollama_cloud"
    assert route["base_url"] == "https://ollama.com/v1"
    assert route["status"] == "configured"


def test_readiness_reports_the_local_proxy_without_a_key(no_ollama_env):
    route = check_model_route(CLOUD_TAG)
    assert route["provider"] == "ollama_cloud"
    assert route["base_url"] == "http://127.0.0.1:11434"


def test_hosted_catalog_uses_the_marker_convention_and_survives_a_failed_fetch():
    def fetcher(url, timeout_s):
        return {"data": [{"id": "deepseek-v4-pro:0813"}, {"id": "gpt-oss:120b"}, {"id": ""}, "junk"]}

    listed = providers.list_hosted_ollama_cloud_models(fetcher)
    assert [m["id"] for m in listed] == ["deepseek-v4-pro:0813-cloud", "gpt-oss:120b-cloud"]
    assert {m["provider"] for m in listed} == {"ollama_cloud"}
    assert providers.cloud_tag_name("deepseek-v4-pro:0813") == "deepseek-v4-pro:0813-cloud"
    assert providers.cloud_tag_name("deepseek-v4-pro:0813-cloud") == "deepseek-v4-pro:0813-cloud"
    assert providers.list_hosted_ollama_cloud_models(lambda *_a, **_k: (_ for _ in ()).throw(OSError("offline"))) == []
