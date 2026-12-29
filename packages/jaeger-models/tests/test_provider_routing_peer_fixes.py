"""Regression tests for Lane H peer-review findings D-1, D-2, D-3 and A-2."""

from __future__ import annotations

import errno
import io
import json
import socket
import urllib.error
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from jaeger_models import (
    ProviderConfigError,
    build_default_usage_registry,
    discover_local_mlx_models,
    infer_mlx_capabilities,
    omlx,
    parse_provider_config,
    scan_hf_mlx_cache,
    scan_omlx_models_dir,
    validate_provider_config,
)


def _make_model(directory: Path, files: dict[str, bytes]) -> Path:
    directory.mkdir(parents=True)
    (directory / "config.json").write_text(json.dumps({"quantization": {"bits": 4}}), encoding="utf-8")
    for name, content in files.items():
        (directory / name).write_bytes(content)
    return directory


@pytest.mark.parametrize(
    "files",
    [
        {"model.gguf": b"gguf-weights"},
        {"model.GGUF": b"gguf-weights"},
        {},
        {"model.safetensors": b""},
        {"pytorch_model.bin": b"non-mlx-weights"},
    ],
    ids=["gguf-only", "gguf-uppercase", "weightless", "empty-weights", "non-mlx-weights"],
)
def test_cache_scanners_reject_non_mlx_directories(tmp_path: Path, files: dict[str, bytes]) -> None:
    omlx_dir = tmp_path / "omlx_models"
    hf_dir = tmp_path / "hf_hub"
    _make_model(omlx_dir / "aaa-rejected", files)
    _make_model(omlx_dir / "valid-model", {"model.safetensors": b"weights"})
    _make_model(hf_dir / "models--mlx-community--aaa-rejected" / "snapshots" / "rev1", files)
    _make_model(hf_dir / "models--mlx-community--valid-hf" / "snapshots" / "rev1", {"weights.npz": b"weights"})

    assert [m.raw_id for m in scan_omlx_models_dir(omlx_dir)] == ["valid-model"]
    assert [m.raw_id for m in scan_hf_mlx_cache(hf_dir)] == ["mlx-community/valid-hf"]


def _config(provider_id: str, **overrides: Any) -> dict[str, Any]:
    provider: dict[str, Any] = {
        "kind": "cloud",
        "base_url": "https://models.example.com/v1",
        "capabilities": ["chat"],
        "models": ["custom-model"],
    }
    provider.update(overrides)
    return {
        "schema_version": 1,
        "providers": {provider_id: provider},
        "task_chains": {"chat": {"steps": [{"provider_id": provider_id.lower()}]}},
    }


@pytest.mark.parametrize("kind", ["cloud", "local"])
@pytest.mark.parametrize(
    ("provider_id", "overrides"),
    [
        ("ollama", {}),
        ("ollama-local", {}),
        ("ollama_cloud", {}),
        ("my-ollama", {}),
        ("OLLAMA", {}),
        ("custom", {"backend": "ollama"}),
        ("custom", {"backend": " OLLAMA "}),
        ("custom", {"base_url": "https://OLLAMA.com/v1"}),
        ("custom", {"base_url": "http://127.0.0.1:11434"}),
        ("custom", {"api_key_env": "OLLAMA_API_KEY", "usage_tracker": "ledger:custom"}),
        ("custom", {"models": ["ollama:custom-model"]}),
    ],
)
def test_schema_rejects_ollama_for_every_provider_kind(kind: str, provider_id: str, overrides: dict[str, Any]) -> None:
    defaults = {"backend": "omlx"} if kind == "local" else {}
    raw = _config(provider_id, kind=kind, **{**defaults, **overrides})
    # Use an explicit model in the chain so the rest of the configuration is independent.
    raw["task_chains"]["chat"]["steps"][0]["model_id"] = "custom-model"
    with pytest.raises(ProviderConfigError, match="(?i)ollama"):
        parse_provider_config(raw)


def test_schema_rejects_ollama_in_directly_constructed_config() -> None:
    cfg = parse_provider_config(_config("custom"))
    entry = cfg.providers["custom"]
    assert entry.kind == "cloud"
    for bad in (
        replace(entry, id="My-Ollama"),
        replace(entry, backend="OLLAMA"),
    ):
        invalid = replace(cfg, providers={bad.id: bad})
        errors = validate_provider_config(invalid, usage_registry=build_default_usage_registry())
        assert any("disallowed" in e and "ollama" in e.lower() for e in errors)


def test_schema_keeps_accepting_mlx_and_cloud_providers() -> None:
    cloud = parse_provider_config(_config("custom"))
    local = parse_provider_config(_config("local", kind="local", backend="omlx", base_url="http://127.0.0.1:8000"))
    assert cloud.providers["custom"].kind == "cloud"
    assert local.providers["local"].backend == "omlx"


class _Response(io.BytesIO):
    def __init__(self, status: int, payload: Any) -> None:
        super().__init__(json.dumps(payload).encode("utf-8"))
        self.status = status

    def getcode(self) -> int:
        return self.status


def _mock_server(monkeypatch: pytest.MonkeyPatch, status: int, payload: Any = None) -> None:
    def _open(req: Any, *, timeout: float) -> _Response:
        if status >= 400:
            raise urllib.error.HTTPError(req.full_url, status, "error", {}, io.BytesIO(b"denied"))
        return _Response(status, payload)

    monkeypatch.setattr(omlx, "_urlopen", _open)


def test_discovery_reports_closed_localhost_port_unreachable(tmp_path: Path) -> None:
    omlx_dir = tmp_path / "omlx_models"
    _make_model(omlx_dir / "cached-model", {"model.safetensors": b"weights"})
    # Bind an ephemeral port, confirm nothing is listening after closing it,
    # and fail the test rather than contact a server if the port was reused.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(1.0)
        assert probe.connect_ex(("127.0.0.1", port)) == errno.ECONNREFUSED

    url = f"http://127.0.0.1:{port}"
    empty = discover_local_mlx_models(base_url=url, api_key="", timeout_s=1.0, include_cache=False)
    cached = discover_local_mlx_models(
        base_url=url,
        api_key="",
        omlx_models_dir=omlx_dir,
        hf_cache_dir=tmp_path / "missing-hf",
        timeout_s=1.0,
    )
    with pytest.raises(omlx.ResidencyProbeError) as exc_info:
        omlx.list_resident_omlx_models(base_url=url, api_key="", timeout_s=1.0, strict=True)
    # Preserve the existing non-strict contract.
    assert omlx.list_resident_omlx_models(base_url=url, api_key="", timeout_s=1.0) == []

    assert exc_info.value.status_code is None
    assert empty.server_reachable is False
    assert empty.server_status == "unreachable"
    assert empty.server_http_status is None
    assert empty.models == ()
    assert cached.server_reachable is False
    assert [m.raw_id for m in cached.models] == ["cached-model"]
    assert any("omlx_residency_probe" in e for e in cached.errors)
    assert cached.to_dict()["server_status"] == "unreachable"


@pytest.mark.parametrize("payload", [{"models": []}, []])
def test_discovery_empty_http_200_is_reachable(monkeypatch: pytest.MonkeyPatch, payload: Any) -> None:
    _mock_server(monkeypatch, 200, payload)
    url = "http://127.0.0.1:8000"
    assert omlx.list_resident_omlx_models(base_url=url, api_key="", strict=True) == []
    result = discover_local_mlx_models(base_url=url, api_key="", include_cache=False)
    assert result.server_reachable is True
    assert result.server_status == "ok"
    assert result.server_http_status == 200
    assert result.models == ()
    assert result.errors == ()


@pytest.mark.parametrize(
    ("status", "expected"),
    [(204, "http_error"), (401, "auth_required"), (403, "auth_required"), (404, "http_error"), (500, "http_error")],
)
def test_discovery_records_http_error_status(monkeypatch: pytest.MonkeyPatch, status: int, expected: str) -> None:
    _mock_server(monkeypatch, status, {})
    result = discover_local_mlx_models(base_url="http://127.0.0.1:8000", api_key="", include_cache=False)
    assert result.server_reachable is True
    assert result.server_status == expected
    assert result.server_http_status == status
    assert any(f"HTTP {status}" in e for e in result.errors)


@pytest.mark.parametrize("error", [TimeoutError("timed out"), ConnectionResetError("reset")])
def test_discovery_network_errors_are_unreachable(monkeypatch: pytest.MonkeyPatch, error: OSError) -> None:
    def _open(req: Any, *, timeout: float) -> _Response:
        raise urllib.error.URLError(error)

    monkeypatch.setattr(omlx, "_urlopen", _open)
    result = discover_local_mlx_models(base_url="http://127.0.0.1:8000", api_key="", include_cache=False)
    assert result.server_reachable is False
    assert result.server_status == "unreachable"
    assert result.errors


def test_discovery_invalid_response_is_recorded(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_server(monkeypatch, 200, "not an object")
    result = discover_local_mlx_models(base_url="http://127.0.0.1:8000", api_key="", include_cache=False)
    assert result.server_reachable is True
    assert result.server_status == "invalid_response"
    assert result.errors


@pytest.mark.parametrize(
    ("model_id", "expected"),
    [
        ("whisper-large-v3", ("voice",)),
        ("synthetic-transcribe-4bit", ("voice",)),
        ("synthetic-transcription-4bit", ("voice",)),
        ("bge-embedder", ()),
        ("synthetic-embedding-4bit", ()),
        ("bge-reranker-v2", ()),
        ("synthetic-reranking", ()),
        ("synthetic-instruct-4bit", ("chat", "code")),
        ("synthetic-vl-4bit", ("chat", "code", "vision")),
    ],
)
def test_capability_inference_for_speech_embedding_and_reranking(model_id: str, expected: tuple[str, ...]) -> None:
    assert infer_mlx_capabilities(model_id) == expected


def test_capability_inference_uses_config_model_type(tmp_path: Path) -> None:
    assert infer_mlx_capabilities("generic-model", {"model_type": "whisper"}) == ("voice",)
    directory = _make_model(tmp_path / "omlx_models" / "generic-speech", {"model.safetensors": b"weights"})
    (directory / "config.json").write_text(
        json.dumps({"quantization": {"bits": 4}, "model_type": "whisper"}), encoding="utf-8"
    )
    assert scan_omlx_models_dir(directory.parent)[0].capabilities == ("voice",)
