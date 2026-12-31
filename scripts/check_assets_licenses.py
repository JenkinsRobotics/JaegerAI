#!/usr/bin/env python3
"""Model & asset license manifest validator for JaegerAI.

Checks:
1. Validates every [[asset]] entry in models/ASSETS-LICENSES.toml against the
   shared commercial-OK SPDX policy in scripts/license_policy.json.
   - Denies CC-BY-4.0, CC-BY-3.0, CC-BY-NC/ND/SA, GPL, AGPL, Llama/Gemma/custom,
     proprietary, UNKNOWN, and non-commercial assets everywhere.
   - Allows LGPL ONLY when the manifest entry explicitly sets unmodified = true.
   - Explicitly denies espeak-ng, espeakng-loader, and phonemizer-fork by name.
2. Scans tracked source code for HuggingFace model repo IDs, direct model
   download URLs, and bundled binary assets (fonts, VRM, ONNX, GGUF, audio)
   and fails if any referenced model/asset is missing from the manifest.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.check_licenses import (  # noqa: E402
    DEFAULT_POLICY,
    evaluate_license,
    load_policy,
    normalize_pkg_name,
)
from scripts.check_model_references import scan_model_references
from scripts.check_vroid_assets import (
    is_vrm_entry,
    is_vrm_reference,
    scan_vroid_repo,
    validate_class_declaration,
    validate_vroid_entry,
    vroid_rule,
)

DEFAULT_MANIFEST = REPO_ROOT / "models" / "ASSETS-LICENSES.toml"

_HF_MODEL_RE = re.compile(
    r"""(?:https?://huggingface\.co/|["'])(mlx-community|hexgrad|kyutai|nvidia|Systran|ggerganov|bartowski|Qwen|meta-llama|unsloth|ResembleAI|UsefulSensors)/([A-Za-z0-9._-]+)"""
)
_DIRECT_MODEL_URL_RE = re.compile(
    r"""https?://[^\s"'<>]+\.(?:gguf|onnx|glb|safetensors|pt|pth|ckpt)"""
)
_BUNDLED_ASSET_RE = re.compile(
    r"""\.(?:vrm|glb|gltf|onnx|gguf|safetensors|pt|pth|ckpt|wav|mp3|ogg|flac|ttf|otf|woff2?)$""",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class AssetFinding:
    scope: str
    asset_id: str
    license: str
    category: str
    message: str


def discover_code_referenced_assets(repo_root: Path) -> dict[str, list[str]]:
    """Return mapping of asset_id -> sorted list of referencing repo files."""
    try:
        tracked = subprocess.check_output(["git", "ls-files"], cwd=repo_root, text=True, timeout=30).splitlines()
    except (subprocess.CalledProcessError, FileNotFoundError):
        tracked = [
            p.relative_to(repo_root).as_posix()
            for p in repo_root.rglob("*")
            if p.is_file() and ".git" not in p.parts and "node_modules" not in p.parts
        ]

    refs: dict[str, set[str]] = {}
    for rel in tracked:
        if is_vrm_reference(rel):
            continue  # scripts/check_vroid_assets.py enforces VRM/VRoid-specific rules.
        if _BUNDLED_ASSET_RE.search(rel):
            refs.setdefault(rel, set()).add(rel)
            continue
        if any(
            part in rel
            for part in (
                "/tests/",
                "test_",
                "CHANGELOG.md",
                "docs/",
                "dev/tests/",
                "dev/benchmark/",
                "models/ASSETS-LICENSES.toml",
            )
        ):
            continue
        if not rel.endswith((".py", ".ts", ".tsx", ".js", ".mjs", ".swift", ".toml", ".json", ".yaml", ".yml")):
            continue
        p = repo_root / rel
        if not p.is_file() or p.stat().st_size > 2_000_000:
            continue
        txt = p.read_text(encoding="utf-8", errors="ignore")
        for m in _HF_MODEL_RE.finditer(txt):
            refs.setdefault(f"{m.group(1)}/{m.group(2)}", set()).add(rel)
        for m in _DIRECT_MODEL_URL_RE.finditer(txt):
            refs.setdefault(m.group(0), set()).add(rel)
    return {k: sorted(v) for k, v in sorted(refs.items())}


def validate_manifest(
    manifest_path: Path,
    policy: dict[str, Any],
    *,
    repo_root: Path | None = None,
    check_code_coverage: bool = True,
) -> tuple[int, list[AssetFinding]]:
    findings: list[AssetFinding] = []
    if not manifest_path.is_file():
        return 0, [
            AssetFinding(
                scope="manifest",
                asset_id=str(manifest_path),
                license="MISSING",
                category="missing_manifest",
                message=f"Assets license manifest not found: {manifest_path}",
            )
        ]

    data = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    assets = data.get("asset") or []
    declared_ids: set[str] = set()
    rule = vroid_rule(policy)
    for item in validate_class_declaration(data, rule):
        findings.append(AssetFinding("vroid", *item))

    for entry in assets:
        aid = str(entry.get("id") or "").strip()
        if not aid:
            findings.append(
                AssetFinding("manifest", "<missing-id>", "UNKNOWN", "invalid_entry", "Asset entry missing non-empty 'id'")
            )
            continue
        if is_vrm_entry(entry, rule):
            if aid in declared_ids:
                findings.append(AssetFinding("vroid", aid, str(entry.get("spdx_license") or "UNKNOWN"), "vroid_duplicate", f"Duplicate VRM/VRoid manifest entry {aid!r}"))
            declared_ids.add(aid)
            for item in validate_vroid_entry(entry, rule, repo_root):
                findings.append(AssetFinding("vroid", *item))
            continue
        declared_ids.add(aid)
        lic = str(entry.get("spdx_license") or "").strip()
        if normalize_pkg_name(aid) in policy["denied_packages"]:
            findings.append(
                AssetFinding("manifest_policy", aid, lic or "UNKNOWN", "denied_package", f"Asset/dependency {aid!r} is explicitly denied by policy")
            )
            continue
        is_unmodified = entry.get("unmodified") is True
        dec = evaluate_license(lic, policy, allow_asset_licenses=True, unmodified=is_unmodified)
        if not dec.allowed:
            findings.append(
                AssetFinding("manifest_policy", aid, lic or "UNKNOWN", dec.category, dec.reason)
            )
        if entry.get("commercial_use") is not True:
            findings.append(
                AssetFinding(
                    "manifest_policy",
                    aid,
                    lic or "UNKNOWN",
                    "non_commercial",
                    f"Asset {aid!r} has commercial_use={entry.get('commercial_use')!r} (must be true)",
                )
            )
        if not str(entry.get("evidence") or "").strip():
            findings.append(
                AssetFinding("manifest", aid, lic or "UNKNOWN", "missing_evidence", f"Asset {aid!r} missing 'evidence'")
            )

    # VRoid source files are denied anywhere in the repository, even if a caller
    # requests manifest-only checking through another option.
    if repo_root is not None:
        issues = scan_vroid_repo(repo_root, rule, declared_ids)
        for item in issues:
            scope = "unlisted_asset" if item[2] == "unlisted_in_manifest" else "vroid"
            findings.append(AssetFinding(scope, *item))

    if repo_root is not None:
        for item in scan_model_references(repo_root, policy, declared_ids):
            findings.append(AssetFinding("model_reference", *item))

    if check_code_coverage and repo_root is not None:
        code_refs = discover_code_referenced_assets(repo_root)
        for ref_id, files in code_refs.items():
            if ref_id not in declared_ids:
                findings.append(
                    AssetFinding(
                        "unlisted_asset",
                        ref_id,
                        "UNLISTED",
                        "unlisted_in_manifest",
                        f"Code/repo references asset {ref_id!r} (in {', '.join(files[:3])}) not declared in models/ASSETS-LICENSES.toml",
                    )
                )

    return len(assets), findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate JaegerAI model and asset license manifest.")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--policy", type=Path, default=DEFAULT_POLICY)
    parser.add_argument("--no-code-scan", action="store_true", help="Skip scanning repo code for unlisted asset references.")
    parser.add_argument("--json", action="store_true", help="Emit JSON summary.")
    args = parser.parse_args(argv)

    policy = load_policy(args.policy)
    count, findings = validate_manifest(
        args.manifest,
        policy,
        repo_root=args.repo_root,
        check_code_coverage=not args.no_code_scan,
    )
    summary = {
        "ok": len(findings) == 0,
        "manifest_entries": count,
        "finding_count": len(findings),
        "findings": [asdict(f) for f in findings],
    }
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        status = "PASS" if summary["ok"] else "FAIL"
        print(f"[check_assets_licenses] {status}: manifest_entries={count}, findings={len(findings)}")
        for f in findings:
            print(f"  - [{f.scope}] {f.asset_id} ({f.license}): {f.message}")
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
