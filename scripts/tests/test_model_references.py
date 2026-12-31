"""Tests for denied model references and catalog manifest coverage."""

from __future__ import annotations

import tomllib
from pathlib import Path

from scripts import check_assets_licenses as cal
from scripts.check_licenses import load_policy


def _manifest(tmp_path: Path, ids: list[str] | None = None) -> Path:
    lines = ["schema_version = 1"]
    for asset_id in ids or []:
        lines.extend([
            "[[asset]]",
            f'id = "{asset_id}"',
            'name = "fixture"',
            'kind = "llm-model"',
            'version = "1"',
            'source_url = "https://example.com/model"',
            'spdx_license = "Apache-2.0"',
            "commercial_use = true",
            'distribution = "runtime-download"',
            'evidence = "fixture"',
        ])
    path = tmp_path / "models" / "ASSETS-LICENSES.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _run(tmp_path: Path, ids: list[str] | None = None):
    manifest = _manifest(tmp_path, ids)
    _, findings = cal.validate_manifest(manifest, load_policy(), repo_root=tmp_path, check_code_coverage=True)
    return findings


def _messages(findings) -> str:
    return "\n".join(f"{f.asset_id} {f.category} {f.message}" for f in findings)


def test_ultralytics_package_references_are_flagged(tmp_path: Path) -> None:
    _write(tmp_path, "requirements.txt", "ultralytics==8.3.0\n")
    _write(tmp_path, "pyproject.toml", '[project]\ndependencies = ["ultralytics>=8"]\n')
    _write(tmp_path, "detector.py", "import ultralytics\nfrom ultralytics import YOLO\n")
    findings = _run(tmp_path)
    text = _messages(findings)
    assert "requirements.txt:1" in text
    assert "pyproject.toml:2" in text
    assert "detector.py:1" in text
    assert "detector.py:2" in text


def test_yolo_weight_references_are_flagged(tmp_path: Path) -> None:
    _write(tmp_path, "weights.py", 'WEIGHTS = "yolo11n.pt"\nHUB = "ultralytics/yolov8n"\n')
    findings = _run(tmp_path)
    text = _messages(findings)
    assert "weights.py:1" in text
    assert "weights.py:2" in text


def test_flux_dev_is_flagged_and_schnell_is_allowed(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "recipes.py",
        'DEV = "black-forest-labs/FLUX.1-dev"\n'
        'DEV_MLX = "dhairyashil/FLUX.1-dev-mflux-4bit"\n'
        'SCHNELL = "black-forest-labs/FLUX.1-schnell"\n'
        'SCHNELL_MLX = "dhairyashil/FLUX.1-schnell-mflux-4bit"\n',
    )
    findings = _run(tmp_path)
    text = _messages(findings)
    assert "recipes.py:1" in text
    assert "recipes.py:2" in text
    assert "recipes.py:3" not in text
    assert "recipes.py:4" not in text
    assert "schnell" not in text.lower()


def test_funasr_and_sensevoice_are_flagged(tmp_path: Path) -> None:
    _write(tmp_path, "requirements.txt", "funasr==1.2.0\n")
    _write(
        tmp_path,
        "stt.py",
        "import funasr\n"
        'A = "FunAudioLLM/SenseVoiceSmall"\n'
        'B = "iic/SenseVoiceSmall"\n',
    )
    findings = _run(tmp_path)
    text = _messages(findings)
    assert "requirements.txt:1" in text
    assert "stt.py:1" in text
    assert "stt.py:2" in text
    assert "stt.py:3" in text


def test_catalog_entries_without_manifest_rows_are_flagged(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "packages/jaeger-models/src/jaeger_models/provider_config.py",
        "BUILTIN_CLOUD_MODELS = (\n"
        '    {"id": "kimi-k2.7-code:cloud", "provider": "ollama_cloud", "pullable": True},\n'
        '    {"id": "glm-5.3:cloud", "provider": "ollama_cloud", "pullable": True},\n'
        '    {"id": "mistral-large-4:cloud", "provider": "ollama_cloud", "pullable": True},\n'
        '    {"id": "anthropic:claude-sonnet-4-5", "provider": "anthropic", "pullable": False},\n'
        ")\n",
    )
    findings = _run(tmp_path)
    text = _messages(findings)
    assert "kimi-k2.7-code:cloud" in text
    assert "glm-5.3:cloud" in text
    assert "mistral-large-4:cloud" in text
    assert "claude-sonnet" not in text
    assert "provider_config.py:2" in text
    assert "provider_config.py:3" in text
    assert "provider_config.py:4" in text


def test_manifested_allowed_catalog_model_passes(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "packages/jaeger-models/src/jaeger_models/local_engine.py",
        "BUILTIN_ON_DEVICE_CATALOG = (\n"
        '    {"id": "mlx:mlx-community/Qwen3-8B-4bit", "hf_repo": "mlx-community/Qwen3-8B-4bit"},\n'
        ")\n",
    )
    findings = _run(tmp_path, ["mlx-community/Qwen3-8B-4bit"])
    assert findings == []


def test_permission_mode_yolo_is_not_a_weight_reference(tmp_path: Path) -> None:
    _write(tmp_path, "mode.py", 'MODE = "yolo"\n')
    assert _run(tmp_path) == []


def test_liquidai_lfm3_omni_models_and_packages_are_flagged(tmp_path: Path) -> None:
    denied = [
        'MODEL = "LiquidAI/LFM3-Omni-2B-MLX-4bit"',
        'OTHER = "LiquidAI/LFM2-1.2B"',
        'A = "LFM3-Omni-2B-MLX-4bit"',
        'B = "lfm-3-omni"',
        'C = "lfm3_omni"',
        "class Lfm3OmniS2sAdapter: pass",
        "from mlx_audio.sts.models.lfm3_audio import Model",
        "import lfm",
        "import lfm_sdk",
        'D = "leap-llm==1.0"',
        'E = "@liquidai/leap"',
    ]
    allowed = [
        "# Copyright (c) 2019 Gerrit Halfmann",
    ]
    _write(tmp_path, "models_ref.py", "\n".join(denied + allowed) + "\n")
    _write(tmp_path, "requirements.txt", "lfm-sdk==1.0\n")
    _write(tmp_path, "pyproject.toml", '[project]\ndependencies = ["lfm>=1"]\n')
    findings = _run(tmp_path)
    assert all(f.category == "denied_model_reference" for f in findings)
    locations = {f.message.split(": ", 1)[0] for f in findings}
    expected = {f"models_ref.py:{i}" for i in range(1, len(denied) + 1)}
    expected.update({"requirements.txt:1", "pyproject.toml:2"})
    assert locations == expected
    assert all("(liquidai-lfm)" in f.message for f in findings)


def test_repo_verified_catalog_entries_and_runtime_are_manifested() -> None:
    manifest = tomllib.loads(cal.DEFAULT_MANIFEST.read_text(encoding="utf-8"))
    rows = {row["id"]: row for row in manifest["asset"]}
    expected = {
        "deepseek-v4-pro:0813-cloud": "MIT",
        "deepseek-v4-flash:0731-cloud": "MIT",
        "qwen3.5:397b-cloud": "Apache-2.0",
        "local/mlx-qwen3-coder": "Apache-2.0",
        "local/llama-cpp": "MIT",
    }
    for asset_id, license_id in expected.items():
        assert rows[asset_id]["spdx_license"] == license_id
        assert rows[asset_id]["commercial_use"] is True
        assert rows[asset_id]["source_url"].startswith("https://")
        assert license_id in rows[asset_id]["evidence"]
    assert rows["local/llama-cpp"]["kind"] == "runtime"

    _, findings = cal.validate_manifest(cal.DEFAULT_MANIFEST, load_policy(), repo_root=cal.REPO_ROOT)
    assert not [f for f in findings if f.asset_id in expected]
