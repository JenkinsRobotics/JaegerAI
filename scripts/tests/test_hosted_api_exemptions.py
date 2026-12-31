"""Hosted user-credentialed APIs are exempt; local models and weights are not."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts import check_assets_licenses as cal
from scripts.check_licenses import load_policy
from scripts.hosted_api_exemptions import hosted_providers

REGISTRY = "packages/jaeger-models/src/jaeger_models/optional_providers.py"
CLOUD_CATALOG = "packages/jaeger-models/src/jaeger_models/provider_config.py"
LOCAL_CATALOG = "packages/jaeger-models/src/jaeger_models/local_engine.py"

HOSTED = '''OPTIONAL_PROVIDER_SPECS = (
    OptionalProviderSpec("moonshot", "Moonshot (Kimi)", "cloud", "MOONSHOT_API_KEY", "MOONSHOT_BASE_URL", "https://api.moonshot.ai/v1", "api_key", ("kimi",)),
    OptionalProviderSpec("kimi-coding", "Kimi Coding", "subscription", "KIMI_CODING_API_KEY", "KIMI_CODING_BASE_URL", "https://api.kimi.com/coding/v1", "api_key"),
    OptionalProviderSpec("zai", "Z.AI (GLM)", "cloud", "ZAI_API_KEY", "ZAI_BASE_URL", "https://api.z.ai/api/paas/v4", "api_key"),
)
'''


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _run(root: Path):
    manifest = root / "models" / "ASSETS-LICENSES.toml"
    _write(root, "models/ASSETS-LICENSES.toml", "schema_version = 1\n")
    _, findings = cal.validate_manifest(manifest, load_policy(), repo_root=root, check_code_coverage=True)
    return findings


def _locations(findings, category: str = "denied_model_reference") -> set[str]:
    return {f.message.split(": ", 1)[0] for f in findings if f.category == category}


def test_repository_keeps_hosted_kimi_and_glm_providers() -> None:
    providers = hosted_providers(cal.REPO_ROOT, load_policy())
    assert providers["moonshot"] == "moonshot"
    assert providers["kimi-coding"] == "kimi-coding"
    assert providers["zai"] == "zai"
    assert "lmstudio" not in providers


def test_hosted_kimi_and_glm_entries_are_exempt(tmp_path: Path) -> None:
    _write(tmp_path, REGISTRY, HOSTED)
    phone = "packages/jaeger-gateway/src/jaeger_gateway/compat/hermes/phone_catalog.py"
    _write(tmp_path, phone, '_PROVIDER_PRIORITY = (\n    "kimi-coding",\n    "zai",\n)\n')
    _write(
        tmp_path,
        CLOUD_CATALOG,
        "BUILTIN_CLOUD_MODELS = (\n"
        '    {"id": "kimi-k2.7-code", "provider": "moonshot", "kind": "hosted-api", "pullable": False},\n'
        '    {"id": "glm-5.3", "provider": "zai", "kind": "hosted-api", "pullable": False},\n'
        ")\n",
    )
    assert _run(tmp_path) == []


def test_local_and_downloadable_kimi_and_glm_are_flagged(tmp_path: Path) -> None:
    _write(tmp_path, REGISTRY, HOSTED)
    _write(
        tmp_path,
        LOCAL_CATALOG,
        "BUILTIN_ON_DEVICE_CATALOG = (\n"
        '    {"id": "mlx:moonshotai/Kimi-K2", "hf_repo": "moonshotai/Kimi-K2"},\n'
        '    {"id": "glm-5.3", "provider": "zai", "kind": "hosted-api", "pullable": False},\n'
        ")\n",
    )
    _write(
        tmp_path,
        CLOUD_CATALOG,
        "BUILTIN_CLOUD_MODELS = (\n"
        '    {"id": "kimi-k2.7-code:cloud", "provider": "moonshot", "kind": "hosted-api", "pullable": True},\n'
        '    {"id": "glm-5.3:cloud", "provider": "zai", "kind": "cloud", "pullable": False, "hf_repo": "zai-org/GLM-5.3"},\n'
        ")\n",
    )
    _write(tmp_path, "weights.py", 'KIMI = "kimi-k2.gguf"\nGLM = "glm-5.3.safetensors"\n')
    findings = _run(tmp_path)
    expected = {
        f"{LOCAL_CATALOG}:2",
        f"{LOCAL_CATALOG}:3",
        f"{CLOUD_CATALOG}:2",
        f"{CLOUD_CATALOG}:3",
        "weights.py:1",
        "weights.py:2",
    }
    assert _locations(findings) == expected
    assert {
        f"{LOCAL_CATALOG}:2",
        f"{LOCAL_CATALOG}:3",
        f"{CLOUD_CATALOG}:2",
        f"{CLOUD_CATALOG}:3",
    } <= _locations(findings, "catalog_missing_manifest_row")


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('"cloud"', '"local"'),
        ('"api_key"', '"local_optional_key"'),
        ('"ZAI_API_KEY"', '""'),
        ("https://api.z.ai/api/paas/v4", "http://127.0.0.1:1234/v1"),
    ],
)
def test_provider_without_hosted_credentials_is_not_exempt(tmp_path: Path, old: str, new: str) -> None:
    line = HOSTED.splitlines()[3]
    _write(tmp_path, REGISTRY, "PROVIDER = " + line.rstrip(",") + "\n")
    assert _run(tmp_path) == []
    changed = line.replace(old, new)
    _write(tmp_path, REGISTRY, "PROVIDER = " + changed.rstrip(",") + "\n")
    assert _locations(_run(tmp_path)) == {f"{REGISTRY}:1"}


def test_hosted_provider_does_not_exempt_existing_denied_models(tmp_path: Path) -> None:
    _write(tmp_path, REGISTRY, HOSTED)
    _write(
        tmp_path,
        CLOUD_CATALOG,
        "BUILTIN_CLOUD_MODELS = (\n"
        '    {"id": "glm-5.3", "provider": "zai", "kind": "hosted-api", "pullable": False, "note": "LiquidAI/LFM3-Omni-2B"},\n'
        ")\n",
    )
    assert _locations(_run(tmp_path)) == {f"{CLOUD_CATALOG}:2"}


def test_hosted_adapter_still_flags_local_weights(tmp_path: Path) -> None:
    _write(tmp_path, REGISTRY, HOSTED)
    adapter = "packages/jaeger-reliability/src/jaeger_reliability/moonshot_schema.py"
    _write(tmp_path, adapter, '"""Hosted Moonshot API schema adapter."""\nWEIGHTS = "moonshotai/Kimi-K2/model.safetensors"\nWEIGHT_URL = "https://huggingface.co/moonshotai/Kimi-K2"\n')
    assert _locations(_run(tmp_path)) == {f"{adapter}:2", f"{adapter}:3"}
