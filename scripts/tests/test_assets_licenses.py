"""Unit tests for scripts/check_assets_licenses.py and models/ASSETS-LICENSES.toml."""

from __future__ import annotations

from pathlib import Path

from scripts import check_assets_licenses as cal
from scripts.check_licenses import load_policy


def test_valid_permissive_and_font_assets_pass(tmp_path: Path) -> None:
    policy = load_policy()
    manifest = tmp_path / "ASSETS-LICENSES.toml"
    manifest.write_text(
        """schema_version = 1

[[asset]]
id = "mlx-community/Qwen3-8B-4bit"
name = "Qwen3 8B"
kind = "llm-model"
version = "545dc4251c"
source_url = "https://huggingface.co/mlx-community/Qwen3-8B-4bit"
spdx_license = "Apache-2.0"
commercial_use = true
distribution = "runtime-download"
evidence = "HF API cardData.license=apache-2.0"

[[asset]]
id = "fonts/demo.woff2"
name = "Demo Font"
kind = "font"
version = "1.0"
source_url = "https://example.com/font"
spdx_license = "OFL-1.1"
commercial_use = true
distribution = "bundled"
evidence = "Upstream OFL.txt"
""",
        encoding="utf-8",
    )
    count, findings = cal.validate_manifest(manifest, policy, repo_root=None, check_code_coverage=False)
    assert count == 2
    assert findings == []


def test_cc_by_non_commercial_and_denied_assets_fail(tmp_path: Path) -> None:
    policy = load_policy()
    manifest = tmp_path / "ASSETS-LICENSES.toml"
    manifest.write_text(
        """schema_version = 1

[[asset]]
id = "example/denied-cc-by-4-stt"
name = "Denied CC-BY STT"
kind = "stt-model"
version = "1.0"
source_url = "https://example.com/denied-cc-by-4-stt"
spdx_license = "CC-BY-4.0"
commercial_use = true
distribution = "runtime-download"
evidence = "HF card"

[[asset]]
id = "example/denied-cc-by-3-stt"
name = "Denied CC-BY STT 3"
kind = "stt-model"
version = "1.0"
source_url = "https://example.com/denied-cc-by-3-stt"
spdx_license = "CC-BY-3.0"
commercial_use = true
distribution = "runtime-download"
evidence = "HF card"

[[asset]]
id = "example/denied-restricted-3b"
name = "Denied restricted 3B"
kind = "llm-model"
version = "1.0"
source_url = "https://example.com/denied-restricted-3b"
spdx_license = "llama3.2"
commercial_use = false
distribution = "runtime-download"
evidence = "HF card"

[[asset]]
id = "espeak-ng"
name = "eSpeak NG"
kind = "tts-phonemizer"
version = "1.52"
source_url = "https://github.com/espeak-ng/espeak-ng"
spdx_license = "GPL-3.0-only"
commercial_use = false
distribution = "runtime-dependency"
evidence = "Upstream GPL-3.0"
""",
        encoding="utf-8",
    )
    _, findings = cal.validate_manifest(manifest, policy, repo_root=None, check_code_coverage=False)
    by_id = {f.asset_id for f in findings}
    assert by_id == {
        "example/denied-cc-by-4-stt",
        "example/denied-cc-by-3-stt",
        "example/denied-restricted-3b",
        "espeak-ng",
    }


def test_lgpl_asset_requires_unmodified_true(tmp_path: Path) -> None:
    policy = load_policy()
    manifest = tmp_path / "ASSETS-LICENSES.toml"
    manifest.write_text(
        """schema_version = 1

[[asset]]
id = "lib-lgpl-modified"
name = "Modified LGPL"
kind = "runtime-lib"
version = "1.0"
source_url = "https://example.com/lib"
spdx_license = "LGPL-2.1-only"
commercial_use = true
distribution = "runtime-dependency"
evidence = "Upstream LGPL-2.1"

[[asset]]
id = "lib-lgpl-unmodified"
name = "Unmodified LGPL"
kind = "runtime-lib"
version = "1.0"
source_url = "https://example.com/lib2"
spdx_license = "LGPL-2.1-only"
commercial_use = true
unmodified = true
distribution = "runtime-dependency"
evidence = "Upstream LGPL-2.1 unmodified dynamic import"
""",
        encoding="utf-8",
    )
    _, findings = cal.validate_manifest(manifest, policy, repo_root=None, check_code_coverage=False)
    assert [f.asset_id for f in findings] == ["lib-lgpl-modified"]


def test_unlisted_code_referenced_asset_fails(tmp_path: Path) -> None:
    policy = load_policy()
    (tmp_path / "app.py").write_text('MODEL = "mlx-community/unlisted-model-7b"\n', encoding="utf-8")
    manifest = tmp_path / "ASSETS-LICENSES.toml"
    manifest.write_text("schema_version = 1\n", encoding="utf-8")
    _, findings = cal.validate_manifest(manifest, policy, repo_root=tmp_path, check_code_coverage=True)
    assert len(findings) == 1
    assert findings[0].category == "unlisted_in_manifest"
    assert findings[0].asset_id == "mlx-community/unlisted-model-7b"


def test_repo_manifest_covers_all_code_assets_and_passes_strict_policy() -> None:
    policy = load_policy()
    count, findings = cal.validate_manifest(cal.DEFAULT_MANIFEST, policy, repo_root=cal.REPO_ROOT, check_code_coverage=True)
    assert count >= 21
    categories = {f.category for f in findings}
    assert "denied_model_reference" in categories
    assert "catalog_missing_manifest_row" in categories
    ids = {f.asset_id for f in findings}
    assert "kimi-k2.7-code:cloud" in ids
    assert "glm-5.3:cloud" in ids
    assert "mistral-large-4:cloud" in ids
    assert not any("schnell" in f.asset_id.lower() or "schnell" in f.message.lower() for f in findings)
