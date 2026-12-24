"""Pytest verification for Wave 3 isolated-runtime qualification harness and signed receipts."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
REQUIRED_RECEIPT_FIELDS = (
    "schema",
    "receipt_id",
    "requirement_ids",
    "outcome",
    "evidence_tier",
    "test_identity",
    "methodology",
    "git_commit",
    "runtime_build_id",
    "executed_utc",
    "environment_class",
    "artifact_refs",
    "integrity_sha256",
    "remaining_limitations",
    "owner_acceptance",
)


def _load_qualify_module() -> Any:
    script_path = REPO_ROOT / "scripts" / "qualify_wave3_isolated.py"
    spec = importlib.util.spec_from_file_location("qualify_wave3_isolated_mod", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_wave3_isolated_qualification_runs_all_10_probes_and_emits_valid_receipt(tmp_path: Path) -> None:
    mod = _load_qualify_module()
    report_path = tmp_path / "wave3_report.json"
    receipt_path = tmp_path / "rcpt_wave3_isolated_runtime_qualification.json"

    report, receipt = mod.run_wave3_qualification(
        report_path=report_path,
        receipt_path=receipt_path,
        repo_root=REPO_ROOT,
    )

    assert report_path.is_file()
    assert receipt_path.is_file()
    assert report["outcome"] == "pass", f"Failed probes: {[p for p in report['probes'] if not p['passed']]}"
    assert report["passed_count"] == 10
    assert report["total_count"] == 10
    assert report["loopback_ephemeral_port"] > 0
    assert report["environment_class"] == "isolated_runtime"

    # Receipt schema and cryptographic integrity
    for field in REQUIRED_RECEIPT_FIELDS:
        assert field in receipt, f"Missing receipt field: {field}"
    assert receipt["schema"] == "jaeger-verification-receipt/v1"
    assert receipt["receipt_id"] == receipt_path.stem
    assert receipt["outcome"] == "pass"
    assert receipt["evidence_tier"] == "gateway_api_integration"
    assert receipt["environment_class"] == "isolated_runtime"
    assert receipt["owner_acceptance"] == "pending"
    assert len(receipt["remaining_limitations"]) >= 2
    assert receipt["integrity_sha256"] == mod.compute_receipt_integrity_sha256(receipt)

    expected_reqs = {
        "A-02", "A-05", "A-07", "A-08", "A-09",
        "B-03", "B-04", "B-05", "B-07", "B-10",
        "C-03", "C-04", "C-05", "C-06", "C-07",
        "D-01", "D-03", "D-04", "D-05",
        "E-02", "E-04",
    }
    assert expected_reqs.issubset(set(receipt["requirement_ids"]))

    assert len(receipt["artifact_refs"]) == 1
    ref = receipt["artifact_refs"][0]
    assert ref["sha256"] == _sha256_file(report_path)


def test_committed_wave3_evidence_and_receipt_integrity() -> None:
    mod = _load_qualify_module()
    report_path = REPO_ROOT / "docs" / "evidence" / "wave3_isolated_qualification_report.json"
    receipt_path = REPO_ROOT / "docs" / "evidence" / "receipts" / "rcpt_wave3_isolated_runtime_qualification.json"

    assert report_path.is_file(), "Run scripts/qualify_wave3_isolated.py to generate report"
    assert receipt_path.is_file(), "Run scripts/qualify_wave3_isolated.py to generate receipt"

    report = json.loads(report_path.read_text(encoding="utf-8"))
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))

    assert report["outcome"] == "pass"
    assert report["passed_count"] == 10 and report["total_count"] == 10
    for field in REQUIRED_RECEIPT_FIELDS:
        assert field in receipt
    assert receipt["schema"] == "jaeger-verification-receipt/v1"
    assert receipt["receipt_id"] == "rcpt_wave3_isolated_runtime_qualification"
    assert receipt["outcome"] == "pass"
    assert receipt["evidence_tier"] == "gateway_api_integration"
    assert receipt["environment_class"] == "isolated_runtime"
    assert receipt["owner_acceptance"] == "pending"
    assert receipt["integrity_sha256"] == mod.compute_receipt_integrity_sha256(receipt)
    assert receipt["artifact_refs"] == [
        {
            "path": "docs/evidence/wave3_isolated_qualification_report.json",
            "sha256": _sha256_file(report_path),
            "kind": "repo_artifact",
        }
    ]
