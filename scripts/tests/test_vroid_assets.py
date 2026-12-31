import copy
import hashlib
import json
import struct
import subprocess
import zipfile
from pathlib import Path

import pytest

from scripts import check_assets_licenses as cal
from scripts.check_licenses import evaluate_license, load_policy

ALLOWED = "frontend/nexus/src/avatar-home/assets/ares.vrm"
TEXTURE = b"\x89PNG\r\n\x1a\nfixture-texture-content"


def _metadata():
    return {
        "name": "Ares",
        "version": "1.0.0",
        "authors": ["Jenkins Robotics"],
        "copyrightInformation": "Copyright 2026 Jenkins Robotics. Base model and preset content remain the property of pixiv Inc. or their respective rights holders.",
        "thirdPartyLicenses": "Created with VRoid Studio. pixiv-provided content is subject to the VRoid Studio Terms of Use and Guidelines: https://policies.pixiv.net/en.html#vroidstudio and https://vroid.com/en/studio/guidelines",
        "licenseUrl": "https://vrm.dev/licenses/1.0/",
        "otherLicenseUrl": "https://www.apache.org/licenses/LICENSE-2.0",
        "avatarPermission": "everyone",
        "commercialUsage": "corporation",
        "allowRedistribution": True,
        "modification": "allowModificationRedistribution",
        "creditNotation": "unnecessary",
    }


def _vrm(meta=None):
    doc = {
        "asset": {"version": "2.0", "generator": "VRoidStudio"},
        "extensions": {"VRMC_vrm": {"specVersion": "1.0", "meta": meta or _metadata()}},
        "meshes": [{"primitives": []}],
        "buffers": [{"byteLength": len(TEXTURE)}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": len(TEXTURE)}],
        "images": [{"bufferView": 0, "mimeType": "image/png"}],
    }
    raw = json.dumps(doc).encode("utf-8")
    raw += b" " * (-len(raw) % 4)
    binary = TEXTURE + b"\x00" * (-len(TEXTURE) % 4)
    body = struct.pack("<I4s", len(raw), b"JSON") + raw
    body += struct.pack("<I4s", len(binary), b"BIN\x00") + binary
    return struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body


def _write(root, rel, content=b"fixture"):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)
    return path


def _entry(data):
    return {
        "id": ALLOWED,
        "name": "Ares",
        "kind": "vroid-vrm",
        "asset_class": "vroid_vrm",
        "version": "1.0.0",
        "source_url": "https://vroid.com/en/studio",
        "spdx_license": "LicenseRef-VRoid-Pixiv",
        "commercial_use": True,
        "distribution": "bundled",
        "sha256": hashlib.sha256(data).hexdigest(),
        "evidence": "Reviewed inventory of the VRoid built-in base model and default presets.",
        "review": {
            "reviewed_by": "Test Reviewer",
            "review_date": "2026-12-30",
            "basis": "VRoid Studio Guidelines and pixiv VRoid Studio Terms of Use Articles 12 and 13.",
            "built_on_vroid_default_presets": True,
            "finished": True,
            "no_separate_licenses": True,
            "pixiv_content_carve_out": True,
            "no_avatar_generation": True,
            "base_model": "VRoid built-in male base model",
            "presets": ["Default face", "Default hair", "Default outfit"],
        },
    }


def _toml(entries):
    def value(v):
        if isinstance(v, dict):
            return "{ " + ", ".join(f"{json.dumps(k)} = {value(x)}" for k, x in v.items()) + " }"
        if isinstance(v, list):
            return "[" + ", ".join(value(x) for x in v) + "]"
        return json.dumps(v)

    lines = ["schema_version = 1"]
    for entry in entries:
        lines.append("[[asset]]")
        for key, val in entry.items():
            lines.append(f"{json.dumps(key)} = {value(val)}")
    return "\n".join(lines) + "\n"


@pytest.fixture
def avatar(tmp_path):
    data = _vrm()
    _write(tmp_path, ALLOWED, data)
    entry = _entry(data)

    def run(entries=None, *, repo=True, scan=True):
        manifest = tmp_path / "models" / "ASSETS-LICENSES.toml"
        _write(tmp_path, "models/ASSETS-LICENSES.toml", _toml([entry] if entries is None else entries))
        _, findings = cal.validate_manifest(
            manifest,
            load_policy(),
            repo_root=tmp_path if repo else None,
            check_code_coverage=scan,
        )
        return findings

    return tmp_path, entry, run


def _categories(findings):
    return {f.category for f in findings}


def test_complete_review_for_ares_passes(avatar):
    root, _, run = avatar
    _write(root, "app.py", f'MODEL = "{ALLOWED}"\nEXT = ".vrm"\nSOURCE_EXT = ".vroid"\n')
    _write(root, "frontend/nexus/src/app.ts", "import model from './avatar-home/assets/ares.vrm';\n")
    assert run() == []


@pytest.mark.parametrize("review", [None, {}])
def test_missing_review_fails(avatar, review):
    _, entry, run = avatar
    if review is None:
        entry.pop("review")
    else:
        entry["review"] = review
    assert "vroid_review_required" in _categories(run())


@pytest.mark.parametrize(
    "field",
    [
        "reviewed_by", "review_date", "basis", "built_on_vroid_default_presets",
        "finished", "no_separate_licenses", "pixiv_content_carve_out",
        "no_avatar_generation", "base_model", "presets",
    ],
)
def test_incomplete_review_fails(avatar, field):
    _, entry, run = avatar
    del entry["review"][field]
    assert "vroid_review_required" in _categories(run())


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("reviewed_by", "  "),
        ("review_date", "2026-02-30"),
        ("basis", "VRoid Studio Guidelines and pixiv Terms Article 12."),
        ("basis", "VRoid Studio Guidelines and pixiv Terms Article 13."),
        ("basis", "pixiv Terms Articles 12 and 13."),
        ("built_on_vroid_default_presets", False),
        ("built_on_vroid_default_presets", "true"),
    ],
)
def test_invalid_review_values_fail(avatar, field, value):
    _, entry, run = avatar
    entry["review"][field] = value
    assert "vroid_review_required" in _categories(run())


def test_unlisted_ares_file_and_reference_fail(avatar):
    root, _, run = avatar
    _write(root, "app.py", f'MODEL = "{ALLOWED}"\n')
    assert {"vroid_review_required", "unlisted_in_manifest"} <= _categories(run([]))


@pytest.mark.parametrize("rel", ["ares.vroid", "docs/source/ares.VROID", "tests/fixtures/ares.vroid"])
def test_vroid_source_file_fails_anywhere(avatar, rel):
    root, _, run = avatar
    _write(root, rel)
    findings = run(scan=False)
    assert any(f.asset_id == rel and f.category == "vroid_source_denied" for f in findings)


@pytest.mark.parametrize(
    "rel",
    ["other.vrm", "ares.vrm", "frontend/nexus/src/avatar-home/assets/other.vrm",
     "frontend/nexus/src/avatar-home/assets/Ares.vrm"],
)
def test_other_vrm_file_fails(avatar, rel):
    root, _, run = avatar
    if rel.endswith("/Ares.vrm"):
        # Remove the lowercase file so this is also meaningful on case-insensitive filesystems.
        (root / ALLOWED).unlink()
    _write(root, rel, _vrm())
    findings = run([] if rel.endswith("/Ares.vrm") else None)
    assert any(f.asset_id == rel and f.category == "vrm_not_allowed" for f in findings)


@pytest.mark.parametrize("kind", ["vroid-extracted", "texture", "mesh"])
@pytest.mark.parametrize("rel", ["assets/vroid/face.png", "assets/presets/hair.obj"])
def test_extracted_preset_manifest_asset_fails(avatar, rel, kind):
    _, entry, run = avatar
    extracted = {
        "id": rel,
        "kind": kind,
        "spdx_license": "MIT",
        "commercial_use": True,
        "evidence": "Extracted from a VRoid preset.",
        "extracted_from_vroid": True,
    }
    findings = run([entry, extracted])
    assert any(f.asset_id == rel and f.category == "vroid_extracted_denied" for f in findings)


@pytest.mark.parametrize(
    ("rel", "content"),
    [
        ("assets/vroid/face.png", b"texture"),
        ("assets/vroid-presets/hair.obj", b"mesh"),
        ("assets/neutral.png", TEXTURE),
        ("assets/neutral.jpg", b"image metadata: VRoid Studio"),
        ("assets/hair.vroidcustomitem", b"preset"),
    ],
)
def test_extracted_preset_file_fails(avatar, rel, content):
    root, _, run = avatar
    _write(root, rel, content)
    assert any(f.asset_id == rel and f.category == "vroid_extracted_denied" for f in run())


@pytest.mark.parametrize(
    "changes",
    [
        {"spdx_license": "CC-BY-4.0"},
        {"spdx_license": "Apache-2.0"},
        {"spdx_license": "MIT OR LicenseRef-VRoid-Pixiv"},
        {"own_license": "Booth creator terms"},
        {"third_party_licenses": "VRoid Hub model license"},
        {"source_url": "https://example.booth.pm/items/123"},
        {"source_url": "https://hub.vroid.com/en/models/123"},
    ],
)
def test_vrm_with_own_license_fails(avatar, changes):
    _, entry, run = avatar
    entry.update(changes)
    assert "vroid_own_license" in _categories(run())


def test_preset_component_with_own_license_fails(avatar):
    _, entry, run = avatar
    entry["review"]["components"] = [
        {"name": "purchased clothing", "origin": "booth", "license": "Creator terms"}
    ]
    assert "vroid_own_license" in _categories(run())


@pytest.mark.parametrize(
    "changes",
    [
        {"otherLicenseUrl": "https://creativecommons.org/licenses/by/4.0/"},
        {"thirdPartyLicenses": "Third-party restricted model terms"},
        {"authors": ["Another creator"]},
        {"commercialUsage": "personalNonProfit"},
    ],
)
def test_embedded_vrm_with_own_license_fails(avatar, changes):
    root, entry, run = avatar
    meta = _metadata()
    meta.update(changes)
    data = _vrm(meta)
    _write(root, ALLOWED, data)
    entry["sha256"] = hashlib.sha256(data).hexdigest()
    assert "vroid_file_invalid" in _categories(run())


@pytest.mark.parametrize(
    ("filename", "content", "category"),
    [
        ("app.py", 'SOURCE = "models/ares.vroid"\n', "vroid_source_denied"),
        ("app.ts", "export const model = './other.vrm';\n", "vrm_not_allowed"),
        ("config.yaml", "model: assets/other.vrm\n", "vrm_not_allowed"),
        ("app.js", 'fetch("https://example.com/avatar.vrm");\n', "vrm_not_allowed"),
        ("texture.py", 'TEXTURE = "assets/vroid/face.png"\n', "vroid_extracted_denied"),
        ("third.py", 'URL = "https://hub.vroid.com/en/models/123"\n', "vroid_own_license"),
    ],
)
def test_code_references_to_denied_content_fail(avatar, filename, content, category):
    root, _, run = avatar
    _write(root, filename, content)
    assert category in _categories(run())


def test_other_vrm_cannot_pass_as_permissive_manifest_asset(tmp_path):
    manifest = _write(
        tmp_path,
        "manifest.toml",
        _toml([{
            "id": "other.vrm", "kind": "avatar", "spdx_license": "MIT",
            "commercial_use": True, "evidence": "fixture",
        }]),
    )
    _, findings = cal.validate_manifest(manifest, load_policy(), check_code_coverage=False)
    assert "vrm_not_allowed" in _categories(findings)


def test_renamed_and_archived_vroid_content_fails(avatar):
    root, _, run = avatar
    _write(root, "assets/renamed.glb", _vrm())
    with zipfile.ZipFile(root / "bundle.zip", "w") as archive:
        archive.writestr("inner/source.vroid", b"source")
    findings = run()
    assert any(f.asset_id == "assets/renamed.glb" and f.category == "vrm_not_allowed" for f in findings)
    assert any(f.asset_id == "bundle.zip" and f.category == "vroid_archive" for f in findings)


def test_changed_missing_duplicate_or_symlinked_export_fails(avatar):
    root, entry, run = avatar
    assert "vroid_duplicate" in _categories(run([entry, copy.deepcopy(entry)]))
    path = root / ALLOWED
    original = path.read_bytes()
    path.write_bytes(original + b"changed")
    assert "vroid_integrity" in _categories(run())
    path.unlink()
    assert "vroid_integrity" in _categories(run())
    outside = _write(root, "target.bin", original)
    path.symlink_to(outside)
    # The target is still detected by content; the approved path itself must not be a symlink.
    assert "vroid_file_invalid" in _categories(run())


def test_custom_vroid_license_is_denied_for_code_and_plugins():
    from jaeger_skills.plugin_catalog import check_plugin_license

    for license_id in ("LicenseRef-VRoid-Pixiv", "CC-BY-4.0", "CC-BY-3.0"):
        assert not evaluate_license(license_id, load_policy()).allowed
        assert not evaluate_license(license_id, load_policy(), allow_asset_licenses=True).allowed
        assert not check_plugin_license(license_id).allowed


def test_empty_repository_needs_no_ares_export(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True, timeout=30)
    manifest = _write(
        tmp_path,
        "models/ASSETS-LICENSES.toml",
        'schema_version = 1\n[asset_classes.vroid_vrm]\n'
        'spdx_license = "LicenseRef-VRoid-Pixiv"\n'
        f'allowed_path = "{ALLOWED}"\nreview_required = true\n',
    )
    assert cal.validate_manifest(manifest, load_policy(), repo_root=tmp_path) == (0, [])
    _write(tmp_path, "untracked.vroid")
    _, findings = cal.validate_manifest(manifest, load_policy(), repo_root=tmp_path)
    assert _categories(findings) == {"vroid_source_denied"}


def test_runtime_upload_exception_does_not_allow_bundled_file(avatar):
    root, _, run = avatar
    _write(root, "packages/jaeger-gateway/src/jaeger_gateway/routes_office_avatar.py", 'NAME = "avatar.vrm"\n')
    assert run() == []
    _write(root, "avatar.vrm", _vrm())
    assert "vrm_not_allowed" in _categories(run())


def test_manifest_class_cannot_expand_shared_policy(tmp_path):
    manifest = _write(
        tmp_path,
        "manifest.toml",
        '[asset_classes.vroid_vrm]\nspdx_license = "LicenseRef-VRoid-Pixiv"\n'
        'allowed_path = "other.vrm"\nreview_required = true\n',
    )
    _, findings = cal.validate_manifest(manifest, load_policy(), repo_root=tmp_path)
    assert _categories(findings) == {"vroid_class", "vrm_not_allowed"}
