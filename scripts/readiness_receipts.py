#!/usr/bin/env python3
"""Structured verification receipt schema, hashing, and 7-tier validator for JaegerAI.

Enforces anti-inflation governance: requirements cannot claim ``live_verified``
(85) or ``sustained_proven`` (100) without on-disk, SHA-256 integrity-verified
structured JSON receipts under ``docs/evidence/receipts/*.json`` whose declared
``evidence_tier`` qualifies for the claimed maturity level and track.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
RECEIPT_SCHEMA = "jaeger-verification-receipt/v1"
RECEIPTS_DIR_REL = Path("docs/evidence/receipts")

VALID_OUTCOMES = frozenset({"pass", "partial", "fail"})
VALID_ENV_CLASSES = frozenset(
    {"isolated_runtime", "live_production", "physical_hardware_hil", "owner_pilot", "ci_clean_runner"}
)
SUSTAINED_ENV_CLASSES = frozenset({"live_production", "physical_hardware_hil", "owner_pilot"})
VALID_OWNER_ACCEPTANCE = frozenset({"pending", "accepted", "rejected"})

EVIDENCE_TIER_ORDER: tuple[str, ...] = (
    "synthetic_fixture", "direct_module", "gateway_api_integration",
    "conversational_model_execution", "real_external_integration",
    "production_verification", "owner_acceptance",
)
VALID_EVIDENCE_TIERS = frozenset(EVIDENCE_TIER_ORDER)
EVIDENCE_TIER_RANK: dict[str, int] = {t: idx for idx, t in enumerate(EVIDENCE_TIER_ORDER)}
EVIDENCE_TIER_MAX_OPS: dict[str, tuple[str, int]] = {
    "synthetic_fixture": ("unit_tested", 55),
    "direct_module": ("unit_tested", 55),
    "gateway_api_integration": ("integration_tested", 70),
    "conversational_model_execution": ("live_verified", 85),
    "real_external_integration": ("live_verified", 85),
    "production_verification": ("live_verified", 85),
    "owner_acceptance": ("sustained_proven", 100),
}
LIVE_IMPL_TIERS = frozenset(EVIDENCE_TIER_ORDER[2:])
LIVE_OPS_SOFTWARE_TIERS = frozenset(EVIDENCE_TIER_ORDER[3:])
LIVE_OPS_EXTERNAL_TIERS = frozenset(EVIDENCE_TIER_ORDER[4:])
_EXTERNAL_VERIFICATION_TAGS = frozenset({"external", "physical", "external_integration", "physical_hardware"})

REQUIRED_RECEIPT_FIELDS = (
    "schema", "receipt_id", "requirement_ids", "outcome", "evidence_tier",
    "test_identity", "methodology", "git_commit", "runtime_build_id",
    "executed_utc", "environment_class", "artifact_refs", "integrity_sha256",
    "remaining_limitations", "owner_acceptance",
)

_HEX_64_RE = re.compile(r"^[0-9a-f]{64}$")
_GIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
_RECEIPT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,127}$")


def sha256_file(path: Path) -> str:
    """Return the lowercase 64-hex SHA-256 digest of a file on disk."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def compute_receipt_integrity_sha256(payload: dict[str, Any]) -> str:
    """Compute canonical SHA-256 digest of a receipt body excluding integrity_sha256."""
    body = {k: v for k, v in payload.items() if k != "integrity_sha256"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def is_external_artifact_path(path_str: str) -> bool:
    """Return True if an artifact path references an external/local host location."""
    return path_str.startswith("/") or path_str.startswith("~")


def _is_valid_iso8601_utc(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    text = value.strip()
    if "T" not in text and " " not in text:
        return False
    normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:  # health: allow JH001 -- validation predicate returns False on bad ISO-8601
        return False
    return dt.tzinfo is not None and dt.utcoffset() == timedelta(0)


def _validate_receipt_rel_path(rel_path: Any) -> tuple[Path | None, str | None]:
    if not isinstance(rel_path, str) or not rel_path.strip():
        return None, "receipt path must be a non-empty relative string"
    if is_external_artifact_path(rel_path) or "\\" in rel_path:
        return None, f"receipt path '{rel_path}' must be repo-relative under docs/evidence/receipts/*.json"
    path = Path(rel_path)
    if ".." in path.parts or path.parent != RECEIPTS_DIR_REL or path.suffix != ".json":
        return None, f"receipt path '{rel_path}' must live directly under docs/evidence/receipts/*.json"
    return path, None


def _resolve_repo_path(repo_root: Path, rel_path: str) -> Path | None:
    if is_external_artifact_path(rel_path) or "\\" in rel_path:
        return None
    candidate = Path(rel_path)
    if candidate.is_absolute() or ".." in candidate.parts:
        return None
    root_resolved = repo_root.resolve()
    full_resolved = (root_resolved / candidate).resolve()
    try:
        full_resolved.relative_to(root_resolved)
    except ValueError:  # health: allow JH001 -- path boundary check returns None on escape
        return None
    return full_resolved


def _validate_single_artifact_ref(
    ref: Any, *, index: int, repo_root: Path, label: str
) -> tuple[list[str], str]:
    if not isinstance(ref, dict):
        return [f"{label}: artifact_refs[{index}] must be an object"], "invalid"
    ref_path, ref_sha, ref_kind = ref.get("path"), ref.get("sha256"), ref.get("kind")
    errors: list[str] = []
    if not isinstance(ref_path, str) or not ref_path.strip():
        errors.append(f"{label}: artifact_refs[{index}].path must be a non-empty string")
    if not isinstance(ref_sha, str) or not _HEX_64_RE.match(ref_sha.lower()):
        errors.append(f"{label}: artifact_refs[{index}].sha256 must be a 64-hex SHA-256 digest")
    if not isinstance(ref_kind, str) or not ref_kind.strip():
        errors.append(f"{label}: artifact_refs[{index}].kind must be a non-empty string")
    if errors:
        return errors, "invalid"

    assert isinstance(ref_path, str) and isinstance(ref_sha, str) and isinstance(ref_kind, str)
    if is_external_artifact_path(ref_path):
        if ref_kind != "external_snapshot":
            errors.append(
                f"{label}: artifact_refs[{index}] external path '{ref_path}' must set kind='external_snapshot'"
            )
        return errors, "external_snapshot"

    resolved = _resolve_repo_path(repo_root, ref_path)
    if resolved is None:
        return [f"{label}: artifact_refs[{index}].path '{ref_path}' escapes repository root"], "invalid"
    if not resolved.is_file():
        return [f"{label}: artifact_refs[{index}] repo artifact missing on disk: '{ref_path}'"], "invalid"

    actual_sha = sha256_file(resolved)
    if actual_sha != ref_sha.lower():
        errors.append(
            f"{label}: artifact_refs[{index}] SHA-256 mismatch for '{ref_path}' "
            f"(expected {ref_sha.lower()}, actual {actual_sha})"
        )
    return errors, "repo_verified"


def _validate_scalar_fields(payload: dict[str, Any], *, expected_receipt_id: str, label: str) -> list[str]:
    errors: list[str] = []
    if payload.get("schema") != RECEIPT_SCHEMA:
        errors.append(f"{label}: unsupported receipt schema {payload.get('schema')!r}")

    rid = payload.get("receipt_id")
    if not isinstance(rid, str) or not _RECEIPT_ID_RE.match(rid):
        errors.append(f"{label}: invalid receipt_id {rid!r}")
    elif rid != expected_receipt_id:
        errors.append(f"{label}: receipt_id '{rid}' must match filename stem '{expected_receipt_id}'")

    req_ids = payload.get("requirement_ids")
    if not isinstance(req_ids, list) or not req_ids or not all(isinstance(x, str) and x.strip() for x in req_ids):
        errors.append(f"{label}: requirement_ids must be a non-empty list of non-empty strings")

    if payload.get("outcome") not in VALID_OUTCOMES:
        errors.append(f"{label}: outcome must be one of {sorted(VALID_OUTCOMES)}")
    if payload.get("evidence_tier") not in VALID_EVIDENCE_TIERS:
        errors.append(f"{label}: evidence_tier must be one of {list(EVIDENCE_TIER_ORDER)}")

    for text_field in ("test_identity", "methodology", "runtime_build_id"):
        val = payload.get(text_field)
        if not isinstance(val, str) or not val.strip():
            errors.append(f"{label}: '{text_field}' must be a non-empty string")

    git_commit = payload.get("git_commit")
    if not isinstance(git_commit, str) or not _GIT_SHA_RE.match(git_commit):
        errors.append(f"{label}: git_commit must be a valid hex git SHA (>=7 hex chars)")
    if not _is_valid_iso8601_utc(payload.get("executed_utc")):
        errors.append(f"{label}: executed_utc must be a valid ISO-8601 UTC timestamp")
    if payload.get("environment_class") not in VALID_ENV_CLASSES:
        errors.append(f"{label}: environment_class must be one of {sorted(VALID_ENV_CLASSES)}")
    if payload.get("owner_acceptance") not in VALID_OWNER_ACCEPTANCE:
        errors.append(f"{label}: owner_acceptance must be one of {sorted(VALID_OWNER_ACCEPTANCE)}")

    lims = payload.get("remaining_limitations")
    if not isinstance(lims, list) or not all(isinstance(x, str) and x.strip() for x in lims):
        errors.append(f"{label}: remaining_limitations must be a list of non-empty strings")
    return errors


def validate_receipt_payload(
    payload: Any, *, expected_receipt_id: str, repo_root: Path = REPO_ROOT, label: str = "receipt"
) -> tuple[list[str], dict[str, Any]]:
    """Validate a parsed receipt JSON object including artifact and self SHA-256s."""
    if not isinstance(payload, dict):
        return [f"{label}: receipt JSON root must be an object"], {}

    errors: list[str] = [
        f"{label}: missing required field '{f}'" for f in REQUIRED_RECEIPT_FIELDS if f not in payload
    ]
    errors.extend(_validate_scalar_fields(payload, expected_receipt_id=expected_receipt_id, label=label))

    artifact_refs = payload.get("artifact_refs")
    repo_verified_count = 0
    external_snapshot_count = 0
    if not isinstance(artifact_refs, list) or not artifact_refs:
        errors.append(f"{label}: artifact_refs must be a non-empty list of {{path, sha256, kind}} objects")
    else:
        for idx, ref in enumerate(artifact_refs):
            ref_errs, ref_mode = _validate_single_artifact_ref(ref, index=idx, repo_root=repo_root, label=label)
            errors.extend(ref_errs)
            repo_verified_count += int(ref_mode == "repo_verified")
            external_snapshot_count += int(ref_mode == "external_snapshot")

    integrity = payload.get("integrity_sha256")
    self_hash_verified = False
    if not isinstance(integrity, str) or not _HEX_64_RE.match(integrity.lower()):
        errors.append(f"{label}: integrity_sha256 must be a 64-hex SHA-256 digest")
    else:
        expected_digest = compute_receipt_integrity_sha256(payload)
        if integrity.lower() != expected_digest:
            errors.append(
                f"{label}: integrity_sha256 mismatch (tampered receipt: recorded {integrity.lower()}, "
                f"computed {expected_digest})"
            )
        else:
            self_hash_verified = True

    if repo_verified_count == 0 and not self_hash_verified:
        errors.append(f"{label}: requires at least one integrity-verified repo artifact or valid receipt self-hash")

    return errors, {
        "repo_verified_artifacts": repo_verified_count,
        "external_snapshot_artifacts": external_snapshot_count,
        "self_hash_verified": self_hash_verified,
    }


def load_and_validate_receipt_file(
    rel_path: str, *, repo_root: Path = REPO_ROOT
) -> tuple[dict[str, Any] | None, list[str]]:
    """Load and strictly validate a receipt file under docs/evidence/receipts/*.json."""
    clean_rel, path_err = _validate_receipt_rel_path(rel_path)
    if path_err or clean_rel is None:
        return None, [path_err or "invalid receipt path"]
    full_path = repo_root / clean_rel
    if not full_path.is_file():
        return None, [f"{rel_path}: receipt file does not exist on disk"]
    try:
        raw = json.loads(full_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, [f"{rel_path}: failed to read/parse receipt JSON ({exc})"]
    errors, _meta = validate_receipt_payload(
        raw, expected_receipt_id=clean_rel.stem, repo_root=repo_root, label=rel_path
    )
    return (None, errors) if errors else (raw, [])


def requires_external_or_physical_verification(item: dict[str, Any]) -> bool:
    """Return True if a requirement cannot accept software-only model execution for live ops."""
    if item.get("qualification_track") == "physical_droid":
        return True
    if bool(item.get("requires_external_verification")) or bool(item.get("requires_physical_verification")):
        return True
    tags = item.get("verification_tags")
    if isinstance(tags, list):
        return any(isinstance(t, str) and t.strip().lower() in _EXTERNAL_VERIFICATION_TAGS for t in tags)
    return False


def _validate_live_ops_gate(
    item: dict[str, Any], rid: str, mo: str, passing: list[dict[str, Any]], tiers_found: list[str]
) -> list[str]:
    track = str(item.get("qualification_track") or "")
    if track == "physical_droid":
        qualifying = [
            r for r in passing
            if r["evidence_tier"] in LIVE_OPS_EXTERNAL_TIERS and r["environment_class"] in SUSTAINED_ENV_CLASSES
        ]
        if not qualifying:
            envs_found = sorted({str(r["environment_class"]) for r in passing})
            return [
                f"{rid}: physical_droid maturity_ops='{mo}' requires a passing receipt with "
                f"evidence_tier in {sorted(LIVE_OPS_EXTERNAL_TIERS)} and environment_class in "
                f"{sorted(SUSTAINED_ENV_CLASSES)} (found tiers={tiers_found}, envs={envs_found})"
            ]
        return []
    if requires_external_or_physical_verification(item):
        if not any(r["evidence_tier"] in LIVE_OPS_EXTERNAL_TIERS for r in passing):
            return [
                f"{rid}: external/physical requirement maturity_ops='{mo}' requires a passing receipt "
                f"with evidence_tier in {sorted(LIVE_OPS_EXTERNAL_TIERS)} (found {tiers_found})"
            ]
        return []
    if not any(r["evidence_tier"] in LIVE_OPS_SOFTWARE_TIERS for r in passing):
        return [
            f"{rid}: maturity_ops='{mo}' requires a passing receipt with evidence_tier in "
            f"{sorted(LIVE_OPS_SOFTWARE_TIERS)} (found {tiers_found}; lower evidence tiers cannot "
            "grant live_verified ops credit)"
        ]
    return []


def _validate_maturity_tier_gates(
    item: dict[str, Any], receipts_field: list[str], valid_linked: list[dict[str, Any]]
) -> list[str]:
    rid = str(item.get("id") or "?")
    mi, mo = str(item.get("maturity_impl") or ""), str(item.get("maturity_ops") or "")
    needs_live_impl = mi in {"live_verified", "sustained_proven"}
    needs_live_ops = mo in {"live_verified", "sustained_proven"}
    needs_sustained = mi == "sustained_proven" or mo == "sustained_proven"
    passing = [r for r in valid_linked if r["outcome"] == "pass"]
    errors: list[str] = []

    if needs_live_impl or needs_live_ops:
        if not receipts_field:
            errors.append(
                f"{rid}: maturity_impl='{mi}' / maturity_ops='{mo}' requires at least one valid "
                "structured verification receipt under docs/evidence/receipts/*.json "
                "(runtime_verification text alone is insufficient)"
            )
        elif not passing:
            errors.append(
                f"{rid}: maturity_impl='{mi}' / maturity_ops='{mo}' requires at least one linked "
                "verification receipt with outcome=='pass'"
            )

    tiers_found = sorted({str(r["evidence_tier"]) for r in passing})
    if needs_live_impl and passing and not any(r["evidence_tier"] in LIVE_IMPL_TIERS for r in passing):
        errors.append(
            f"{rid}: maturity_impl='{mi}' requires a passing receipt with evidence_tier in "
            f"{sorted(LIVE_IMPL_TIERS)} (found {tiers_found})"
        )
    if needs_live_ops and passing:
        errors.extend(_validate_live_ops_gate(item, rid, mo, passing, tiers_found))

    if needs_sustained:
        if item.get("owner_acceptance") != "accepted":
            errors.append(f"{rid}: sustained_proven requires requirement owner_acceptance=='accepted'")
        qualifying_sustained = [
            r for r in passing
            if r["evidence_tier"] == "owner_acceptance"
            and r["owner_acceptance"] == "accepted"
            and r["environment_class"] in SUSTAINED_ENV_CLASSES
        ]
        if not qualifying_sustained:
            errors.append(
                f"{rid}: sustained_proven requires a passing receipt with owner_acceptance=='accepted', "
                f"evidence_tier=='owner_acceptance', and environment_class in {sorted(SUSTAINED_ENV_CLASSES)}"
            )
    return errors


def validate_requirement_receipts(
    item: dict[str, Any],
    *,
    repo_root: Path = REPO_ROOT,
    cache: dict[str, tuple[dict[str, Any] | None, list[str]]] | None = None,
    seen_receipt_ids: dict[str, str] | None = None,
) -> list[str]:
    """Validate receipt links and enforce 7-level evidence-tier maturity gates."""
    rid = str(item.get("id") or "?")
    receipts_field = item.get("verification_receipts")
    if not isinstance(receipts_field, list) or not all(isinstance(x, str) for x in receipts_field):
        return [f"{rid}: verification_receipts must be a list[str] of relative repo receipt paths"]

    errors: list[str] = []
    if len(set(receipts_field)) != len(receipts_field):
        errors.append(f"{rid}: verification_receipts contains duplicate paths")

    receipt_cache = cache if cache is not None else {}
    id_registry = seen_receipt_ids if seen_receipt_ids is not None else {}
    valid_linked: list[dict[str, Any]] = []

    for rel_path in receipts_field:
        if rel_path not in receipt_cache:
            receipt_cache[rel_path] = load_and_validate_receipt_file(rel_path, repo_root=repo_root)
        parsed, rcpt_errors = receipt_cache[rel_path]
        if rcpt_errors or parsed is None:
            errors.extend(f"{rid}: {err}" for err in rcpt_errors)
            continue

        rcpt_id = str(parsed["receipt_id"])
        prior_path = id_registry.get(rcpt_id)
        if prior_path is not None and prior_path != rel_path:
            errors.append(f"{rid}: duplicate receipt_id '{rcpt_id}' across '{prior_path}' and '{rel_path}'")
        else:
            id_registry[rcpt_id] = rel_path

        if rid not in parsed["requirement_ids"]:
            errors.append(
                f"{rid}: linked receipt '{rel_path}' does not include '{rid}' in requirement_ids "
                f"({parsed['requirement_ids']})"
            )
            continue
        valid_linked.append(parsed)

    errors.extend(_validate_maturity_tier_gates(item, receipts_field, valid_linked))
    return errors


def _infer_repo_root_for_receipt(target: Path, repo_root: Path | None) -> Path:
    if repo_root is not None:
        return repo_root.resolve()
    resolved = target.resolve()
    if (
        resolved.parent.name == "receipts"
        and resolved.parent.parent.name == "evidence"
        and resolved.parent.parent.parent.name == "docs"
    ):
        return resolved.parents[3]
    return REPO_ROOT


def write_signed_receipt(
    path: Path | str, payload: dict[str, Any], *, repo_root: Path | None = None
) -> dict[str, Any]:
    """Deterministically compute artifact SHA-256s + integrity_sha256 and write a valid receipt."""
    target = Path(path)
    root = _infer_repo_root_for_receipt(target, repo_root)
    if not target.is_absolute():
        target = root / target

    signed = copy.deepcopy(payload)
    signed.setdefault("schema", RECEIPT_SCHEMA)
    signed.setdefault("receipt_id", target.stem)

    refs = signed.get("artifact_refs")
    if not isinstance(refs, list) or not refs:
        raise ValueError("Receipt payload must include a non-empty artifact_refs list")

    normalized_refs: list[dict[str, str]] = []
    for idx, ref in enumerate(refs):
        if not isinstance(ref, dict) or not isinstance(ref.get("path"), str) or not ref["path"].strip():
            raise ValueError(f"artifact_refs[{idx}] must be a dict with a non-empty 'path'")
        ref_path = ref["path"].strip()
        ref_sha = str(ref.get("sha256") or "").strip().lower()
        ref_kind = str(ref.get("kind") or "").strip()

        if is_external_artifact_path(ref_path):
            ref_kind = ref_kind or "external_snapshot"
            if not ref_sha:
                expanded = Path(ref_path).expanduser()
                if not expanded.is_file():
                    raise ValueError(
                        f"artifact_refs[{idx}] external path '{ref_path}' does not exist locally "
                        "and no sha256 was provided"
                    )
                ref_sha = sha256_file(expanded)
        else:
            resolved = _resolve_repo_path(root, ref_path)
            if resolved is None or not resolved.is_file():
                raise ValueError(f"artifact_refs[{idx}] repo artifact not found under {root}: '{ref_path}'")
            ref_sha = sha256_file(resolved)
            ref_kind = ref_kind or "repo_artifact"

        normalized_refs.append({"path": ref_path, "sha256": ref_sha, "kind": ref_kind})

    signed["artifact_refs"] = normalized_refs
    signed.pop("integrity_sha256", None)
    signed["integrity_sha256"] = compute_receipt_integrity_sha256(signed)

    errors, _meta = validate_receipt_payload(
        signed, expected_receipt_id=target.stem, repo_root=root, label=str(target)
    )
    if errors:
        raise ValueError("Refusing to write invalid receipt:\n  - " + "\n  - ".join(errors))

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(signed, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    return signed
