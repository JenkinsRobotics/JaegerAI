"""Tests for Gateway model catalog residency/chat-capability metadata and chat model selection."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from jaeger_gateway.client_controls import offline_model
from jaeger_gateway.runtime_modules import model_catalog_service
from jaeger_gateway.runtime_modules.model_catalog_service import (
    is_chat_capable_model_id,
    models_info,
    select_model,
)
from jaeger_models import HybridRoutingStore, OllamaModel, build_default_model
from jaeger_models.omlx import OmlxLocalModel


class _FakeModel:
    def __init__(self, model_id: str) -> None:
        self.model_id = model_id
        self.name = model_id


class _FakeProviderConfig:
    def __init__(self, items: list[dict[str, Any]]) -> None:
        self._items = items

    def cloud_catalog(self, *, installed_ids: set[str]) -> list[dict[str, Any]]:
        return [item for item in self._items if item["id"] not in installed_ids]


class _FakeOllama:
    def __init__(self, models: list[dict[str, Any]]) -> None:
        self._models = models

    def list_models(self) -> list[dict[str, Any]]:
        return list(self._models)

    def list_running(self) -> list[dict[str, Any]]:
        return []


@dataclass
class _FakeRuntime:
    state_dir: Path
    routing: HybridRoutingStore
    provider_config: _FakeProviderConfig
    model: Any
    rebuilt_ids: list[str]

    def _build_active_model(self, *, explicit_model_id: str | None = None) -> Any:
        chosen = explicit_model_id or self.routing.load().primary
        self.rebuilt_ids.append(chosen)
        return _FakeModel(chosen)


def test_is_chat_capable_model_id_filters_tts_stt_and_embeddings() -> None:
    assert is_chat_capable_model_id("mlx:mlx-community/Qwen3-TTS-12Hz-0.6B-CustomVoice-8bit") is False
    assert is_chat_capable_model_id("qwen3-embedding:0.6b") is False
    assert is_chat_capable_model_id("mxbai-embed-large:latest") is False
    assert is_chat_capable_model_id("nomic-embed-text:latest") is False
    assert is_chat_capable_model_id("whisper-large-v3") is False
    assert is_chat_capable_model_id("bge-reranker-v2") is False
    assert is_chat_capable_model_id("") is False

    assert is_chat_capable_model_id("qwen3.5:9b-omb-64k") is True
    assert is_chat_capable_model_id("gguf:gemma-4-E4B-it-Q4_K_M") is True
    assert is_chat_capable_model_id("omlx:mlx-community/Qwen4-35B-A3B-oQ3e-mtp") is True
    assert is_chat_capable_model_id("deepseek-v4-pro:0813-cloud") is True
    assert is_chat_capable_model_id("gemini:gemini-2.5-flash") is True


def test_models_info_adds_provider_label_residency_and_chat_capable(monkeypatch, tmp_path: Path) -> None:
    for key in ("OMLX_HOST", "OMLX_BASE_URL", "OLLAMA_HOST"):
        monkeypatch.delenv(key, raising=False)
    routing = HybridRoutingStore(tmp_path)
    routing.update(primary="deepseek-v4-pro:0813-cloud")
    rt = _FakeRuntime(
        state_dir=tmp_path,
        routing=routing,
        provider_config=_FakeProviderConfig(
            [
                {
                    "id": "gemini:gemini-2.5-flash",
                    "provider": "gemini",
                    "label": "Gemini 2.5 Flash",
                    "provider_configured": True,
                    "pullable": False,
                    "pinned": False,
                },
            ]
        ),
        model=_FakeModel("deepseek-v4-pro:0813-cloud"),
        rebuilt_ids=[],
    )

    monkeypatch.setattr(
        model_catalog_service,
        "discover_local_models",
        lambda _sd: [
            {"id": "mlx:mlx-community/Qwen3-TTS-12Hz-0.6B-CustomVoice-8bit", "provider": "local_mlx", "size": 700_000_000},
            {"id": "gguf:gemma-4-E4B-it-Q4_K_M", "provider": "local_gguf", "size": 5_000_000_000},
        ],
    )
    monkeypatch.setattr(
        model_catalog_service,
        "list_omlx_models",
        lambda: [{"id": "omlx:mlx-community/Qwen4-35B-A3B-oQ3e-mtp", "provider": "omlx_local"}],
    )
    monkeypatch.setattr(model_catalog_service, "list_resident_omlx_models", lambda: [])
    monkeypatch.setattr(model_catalog_service, "list_resident_local_models", lambda: [])
    monkeypatch.setattr(
        model_catalog_service,
        "ollama_client",
        lambda _rt: _FakeOllama(
            [
                {"id": "qwen3.5:9b-omb-64k", "size": 6_200_000_000},
                {"id": "nomic-embed-text:latest", "size": 274_000_000},
                {"id": "deepseek-v4-pro:0813-cloud", "size": 0},
            ]
        ),
    )

    info = models_info(rt)
    by_id = {row["id"]: row for row in info["all_models"]}
    visible_ids = {row["id"] for row in info["models"]}

    assert by_id["mlx:mlx-community/Qwen3-TTS-12Hz-0.6B-CustomVoice-8bit"]["residency"] == "local"
    assert by_id["mlx:mlx-community/Qwen3-TTS-12Hz-0.6B-CustomVoice-8bit"]["chat_capable"] is False
    assert "mlx:mlx-community/Qwen3-TTS-12Hz-0.6B-CustomVoice-8bit" not in visible_ids

    assert by_id["nomic-embed-text:latest"]["residency"] == "local"
    assert by_id["nomic-embed-text:latest"]["chat_capable"] is False
    assert "nomic-embed-text:latest" not in visible_ids

    assert by_id["gguf:gemma-4-E4B-it-Q4_K_M"]["residency"] == "local"
    assert by_id["gguf:gemma-4-E4B-it-Q4_K_M"]["provider_label"] == "On-Device GGUF"
    assert by_id["gguf:gemma-4-E4B-it-Q4_K_M"]["chat_capable"] is True

    assert by_id["omlx:mlx-community/Qwen4-35B-A3B-oQ3e-mtp"]["residency"] == "local"
    assert by_id["omlx:mlx-community/Qwen4-35B-A3B-oQ3e-mtp"]["provider_label"] == "oMLX (Local)"
    assert by_id["omlx:mlx-community/Qwen4-35B-A3B-oQ3e-mtp"]["chat_capable"] is True

    assert by_id["qwen3.5:9b-omb-64k"]["residency"] == "local"
    assert by_id["qwen3.5:9b-omb-64k"]["provider_label"] == "Ollama (Local)"
    assert by_id["qwen3.5:9b-omb-64k"]["chat_capable"] is True

    assert by_id["deepseek-v4-pro:0813-cloud"]["residency"] == "cloud"
    assert by_id["deepseek-v4-pro:0813-cloud"]["provider_label"] == "Ollama Cloud"
    assert by_id["deepseek-v4-pro:0813-cloud"]["chat_capable"] is True

    assert by_id["gemini:gemini-2.5-flash"]["residency"] == "cloud"
    assert by_id["gemini:gemini-2.5-flash"]["provider_label"] == "Google Gemini"
    assert by_id["gemini:gemini-2.5-flash"]["chat_capable"] is True


@pytest.mark.parametrize(
    ("hint", "settings", "explicit_url", "label", "local"),
    [
        ("demo:7b", {}, None, "Ollama (Local)", True),
        ("demo:7b", {"OLLAMA_HOST": "http://[::1]:11434"}, None, "Ollama (Local)", True),
        ("demo:7b", {"OLLAMA_HOST": "https://models.invalid"}, None, "Ollama (Remote)", False),
        ("demo:7b", {}, "https://127.0.0.1.example.invalid", "Ollama (Remote)", False),
        ("demo:7b", {"OLLAMA_HOST": "http://[broken"}, None, "Ollama (Remote)", False),
        ("demo:7b", {}, "http://localhost:invalid", "Ollama (Remote)", False),
        ("demo:7b", {}, "http://127.0.0.1@models.invalid", "Ollama (Remote)", False),
        ("demo:cloud", {}, None, "Ollama Cloud", False),
        ("demo:cloud", {"OLLAMA_HOST": "https://models.invalid"}, None, "Ollama Cloud", False),
        ("omlx:demo", {"OMLX_BASE_URL": "http://localhost:8000/v1"}, None, "oMLX (Local)", True),
        ("omlx:demo", {"OMLX_HOST": "https://models.invalid/v1"}, None, "oMLX (Remote)", False),
        ("omlx:demo", {"OMLX_BASE_URL": "https://models.invalid"}, None, "oMLX (Remote)", False),
        ("omlx:demo", {}, "https://models.invalid", "oMLX (Remote)", False),
    ],
)
def test_setup_and_offline_use_the_actual_endpoint(
    monkeypatch, tmp_path, hint, settings, explicit_url, label, local,
):
    for key in ("OMLX_HOST", "OMLX_BASE_URL", "OMLX_API_KEY", "OLLAMA_HOST"):
        monkeypatch.delenv(key, raising=False)
    for key, value in settings.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("JAEGER_SETUP_PREFERRED_MODEL", hint)
    if hint.startswith("omlx:"):
        model = OmlxLocalModel(hint, base_url=explicit_url)
    else:
        model = build_default_model(model=hint, ollama_url=explicit_url)
    rt = _FakeRuntime(tmp_path, HybridRoutingStore(tmp_path), _FakeProviderConfig([]), model, [])
    monkeypatch.setattr(OllamaModel, "list_models", lambda _: [
        {"id": "demo:7b", "provider": "ollama"}, {"id": "demo:cloud", "provider": "ollama_cloud"},
    ])
    monkeypatch.setattr(OllamaModel, "list_running", lambda _: [])
    monkeypatch.setattr(model_catalog_service, "list_omlx_models", lambda: [
        {"id": "omlx:demo", "provider": "omlx_local", "is_cloud": False},
    ])
    monkeypatch.setattr(model_catalog_service, "list_resident_omlx_models", list)
    monkeypatch.setattr(model_catalog_service, "discover_local_models", lambda _: [])

    data = models_info(rt)
    option = next(item for item in data["models"] if item["id"] == hint)
    assert option["recommended"] is local
    assert option["is_cloud"] is not local
    assert option["provider_label"] == label
    assert option["residency"] == ("local" if local else "cloud")
    assert (option["pricing"]["data_residency"] == "local_on_device") is local
    assert (option["pricing"]["pricing_source"] == "local_free") is local
    assert "models.invalid" not in str(option)
    assert offline_model(model) is local
    assert not rt.routing.load().primary


@pytest.mark.parametrize(("hint", "provider"), [("omlx:custom", "omlx"), ("custom:7b", "ollama")])
def test_pinned_remote_model_is_not_a_local_setup_candidate(monkeypatch, tmp_path, hint, provider):
    monkeypatch.setenv("OLLAMA_HOST", "https://models.invalid")
    monkeypatch.setenv("OMLX_BASE_URL", "https://models.invalid")
    monkeypatch.setenv("JAEGER_SETUP_PREFERRED_MODEL", hint)
    monkeypatch.setattr(model_catalog_service, "list_omlx_models", list)
    monkeypatch.setattr(model_catalog_service, "list_resident_omlx_models", list)
    monkeypatch.setattr(model_catalog_service, "ollama_client", lambda _: _FakeOllama([]))
    monkeypatch.setattr(model_catalog_service, "discover_local_models", lambda _: [
        {"id": "gguf:demo", "provider": "local_gguf"},
    ])
    providers = _FakeProviderConfig([{
        "id": hint, "provider": provider, "pinned": True, "provider_configured": True,
    }])
    rt = _FakeRuntime(tmp_path, HybridRoutingStore(tmp_path), providers, _FakeModel(hint), [])
    entries = {entry["id"]: entry for entry in models_info(rt)["models"]}
    assert entries[hint]["is_cloud"] and not entries[hint]["recommended"]
    assert entries[hint]["provider_label"].endswith("(Remote)")
    assert not entries["gguf:demo"]["is_cloud"]


def test_select_model_updates_active_model_jev_slot_and_aligned_coding_model(tmp_path: Path) -> None:
    routing = HybridRoutingStore(tmp_path)
    routing.update(
        primary="deepseek-v4-pro:0813-cloud",
        coding_model="deepseek-v4-pro:0813-cloud",
        routing_mode="jev",
        jev_local_model="qwen2.5-coder:7b",
        jev_cloud_model="deepseek-v4-pro:0813-cloud",
    )
    rt = _FakeRuntime(
        state_dir=tmp_path,
        routing=routing,
        provider_config=_FakeProviderConfig([]),
        model=_FakeModel("deepseek-v4-pro:0813-cloud"),
        rebuilt_ids=[],
    )

    # 1. Selecting a local model updates primary, aligned coding_model, and jev_local_model immediately.
    res_local = select_model(rt, "qwen3.5:9b-omb-64k")
    assert res_local["active"] == "qwen3.5:9b-omb-64k"
    assert res_local["routing"]["primary"] == "qwen3.5:9b-omb-64k"
    assert res_local["routing"]["coding_model"] == "qwen3.5:9b-omb-64k"
    assert res_local["routing"]["jev_local_model"] == "qwen3.5:9b-omb-64k"
    assert res_local["routing"]["jev_cloud_model"] == "deepseek-v4-pro:0813-cloud"
    assert rt.rebuilt_ids[-1] == "qwen3.5:9b-omb-64k"

    # 2. Selecting a cloud model updates primary, aligned coding_model, and jev_cloud_model immediately.
    res_cloud = select_model(rt, "gemini:gemini-2.5-flash")
    assert res_cloud["active"] == "gemini:gemini-2.5-flash"
    assert res_cloud["routing"]["primary"] == "gemini:gemini-2.5-flash"
    assert res_cloud["routing"]["coding_model"] == "gemini:gemini-2.5-flash"
    assert res_cloud["routing"]["jev_cloud_model"] == "gemini:gemini-2.5-flash"
    assert res_cloud["routing"]["jev_local_model"] == "qwen3.5:9b-omb-64k"

    # 3. Distinct custom coding_model is preserved when switching chat primary.
    routing.update(coding_model="qwen3.5:397b-cloud")
    res_keep = select_model(rt, "gguf:gemma-4-E4B-it-Q4_K_M")
    assert res_keep["active"] == "gguf:gemma-4-E4B-it-Q4_K_M"
    assert res_keep["routing"]["coding_model"] == "qwen3.5:397b-cloud"
    assert res_keep["routing"]["jev_local_model"] == "gguf:gemma-4-E4B-it-Q4_K_M"


def test_canonical_active_model_preserves_provider_prefix_without_duplicate_entry(monkeypatch, tmp_path: Path) -> None:
    """When OpenAICompatibleModel strips `gemini:` from `.model_id`, catalog & select still return `gemini:...`."""
    # This fixture has a single configured provider, independent of the host.
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    routing = HybridRoutingStore(tmp_path)
    routing.update(primary="gemini:gemini-2.5-flash")

    class _StrippingRuntime(_FakeRuntime):
        def _build_active_model(self, *, explicit_model_id: str | None = None) -> Any:
            chosen = explicit_model_id or self.routing.load().primary
            self.rebuilt_ids.append(chosen)
            bare = chosen.split(":", 1)[1] if chosen.startswith(("gemini:", "omlx:")) else chosen
            return _FakeModel(bare)

    rt = _StrippingRuntime(
        state_dir=tmp_path,
        routing=routing,
        provider_config=_FakeProviderConfig(
            [
                {
                    "id": "gemini:gemini-2.5-flash",
                    "provider": "gemini",
                    "label": "Gemini 2.5 Flash",
                    "provider_configured": True,
                    "pullable": False,
                    "pinned": False,
                }
            ]
        ),
        model=_FakeModel("gemini-2.5-flash"),
        rebuilt_ids=[],
    )
    monkeypatch.setattr(model_catalog_service, "discover_local_models", lambda _sd: [])
    monkeypatch.setattr(model_catalog_service, "list_omlx_models", lambda: [])
    monkeypatch.setattr(model_catalog_service, "list_resident_omlx_models", lambda: [])
    monkeypatch.setattr(model_catalog_service, "list_resident_local_models", lambda: [])
    monkeypatch.setattr(model_catalog_service, "ollama_client", lambda _rt: _FakeOllama([]))
    monkeypatch.setattr(model_catalog_service, "discover_cli_subscription_models", lambda *a, **kw: [])

    sel = select_model(rt, "gemini:gemini-2.5-flash")
    assert sel["active"] == "gemini:gemini-2.5-flash"

    info = models_info(rt)
    assert info["active"] == "gemini:gemini-2.5-flash"
    ids = [m["id"] for m in info["models"]]
    assert ids == ["gemini:gemini-2.5-flash"]


def test_models_info_keeps_cloud_models_when_the_ollama_app_is_closed(monkeypatch, tmp_path: Path) -> None:
    for key in ("OMLX_HOST", "OMLX_BASE_URL", "OLLAMA_HOST", "OLLAMA_CLOUD_BASE_URL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("OLLAMA_API_KEY", "fixture-key")
    routing = HybridRoutingStore(tmp_path)
    routing.update(primary="deepseek-v4-pro:0813-cloud")
    rt = _FakeRuntime(
        state_dir=tmp_path,
        routing=routing,
        provider_config=_FakeProviderConfig([]),
        model=_FakeModel("deepseek-v4-pro:0813-cloud"),
        rebuilt_ids=[],
    )
    monkeypatch.setattr(model_catalog_service, "discover_local_models", lambda _sd: [])
    monkeypatch.setattr(model_catalog_service, "list_omlx_models", list)
    monkeypatch.setattr(model_catalog_service, "list_resident_omlx_models", list)
    monkeypatch.setattr(model_catalog_service, "list_resident_local_models", list)
    # The Ollama app is closed: the app-backed server returns nothing.
    monkeypatch.setattr(model_catalog_service, "ollama_client", lambda _rt: _FakeOllama([]))
    hosted = [{"id": "qwen3.5:397b-cloud", "provider": "ollama_cloud", "size": None, "hosted_name": "qwen3.5:397b"}]
    monkeypatch.setattr(model_catalog_service, "list_hosted_ollama_cloud_models", lambda: hosted)

    info = models_info(rt)
    by_id = {row["id"]: row for row in info["models"]}
    assert by_id["qwen3.5:397b-cloud"]["residency"] == "cloud"

    # Without a key the local app is the only cloud route, so hosted-only entries are not advertised.
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    info = models_info(rt)
    assert "qwen3.5:397b-cloud" not in {row["id"] for row in info["models"]}
