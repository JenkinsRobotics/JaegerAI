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
id = "mlx-community/parakeet-tdt-0.6b-v2"
name = "Parakeet"
kind = "stt-model"
version = "1.0"
source_url = "https://huggingface.co/mlx-community/parakeet-tdt-0.6b-v2"
spdx_license = "CC-BY-4.0"
commercial_use = true
distribution = "runtime-download"
evidence = "HF card"

[[asset]]
id = "kyutai/stt-1b-en_fr"
name = "Kyutai STT"
kind = "stt-model"
version = "1.0"
source_url = "https://huggingface.co/kyutai/stt-1b-en_fr"
spdx_license = "CC-BY-3.0"
commercial_use = true
distribution = "runtime-download"
evidence = "HF card"

[[asset]]
id = "mlx-community/Llama-3.2-3B-Instruct-4bit"
name = "Llama 3.2"
kind = "llm-model"
version = "1.0"
source_url = "https://huggingface.co/mlx-community/Llama-3.2-3B-Instruct-4bit"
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
        "mlx-community/parakeet-tdt-0.6b-v2",
        "kyutai/stt-1b-en_fr",
        "mlx-community/Llama-3.2-3B-Instruct-4bit",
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


def test_repo_manifest_covers_all_code_assets_and_flags_known_disallowed() -> None:
    policy = load_policy()
    count, findings = cal.validate_manifest(cal.DEFAULT_MANIFEST, policy, repo_root=cal.REPO_ROOT, check_code_coverage=True)
    assert count >= 22
    unlisted = [f for f in findings if f.scope == "unlisted_asset"]
    assert unlisted == [], f"Unlisted assets found in repo: {unlisted}"
    flagged_ids = {f.asset_id for f in findings}
    assert {
        "mlx-community/parakeet-tdt-0.6b-v2",
        "kyutai/moshiko-mlx-q4",
        "mlx-community/Llama-3.2-3B-Instruct-4bit",
        "mlx-community/gemma-3-12b-it-qat-4bit",
        "espeak-ng",
    }.issubset(flagged_ids)
