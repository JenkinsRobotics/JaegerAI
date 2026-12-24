"""Tests for the permanent master requirements registry, receipts, and readiness scorer."""

from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
REGISTRY_PATH = ROOT / "docs" / "requirements" / "master_registry.json"
SCORER_PATH = ROOT / "scripts" / "score_readiness.py"
RECEIPTS_PATH = ROOT / "scripts" / "readiness_receipts.py"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def _load_scorer():
    return _load_module("score_readiness", SCORER_PATH)


def _load_receipts():
    return _load_module("readiness_receipts", RECEIPTS_PATH)


def _make_isolated_registry(
    tmp_path: Path,
    *,
    maturity_impl: str = "live_verified",
    maturity_ops: str = "live_verified",
    runtime_verification: str = "Live verified in isolated test fixture",
    req_owner_acceptance: str = "pending",
    receipt_overrides: dict[str, Any] | None = None,
    include_receipt: bool = True,
) -> tuple[Path, Path, Path | None, Path]:
    """Build a self-contained mini repo with a real repo artifact, signed receipt, and registry."""
    receipts_mod = _load_receipts()
    repo = tmp_path / "repo"
    artifact_rel = "docs/evidence/sample_report.md"
    artifact_path = repo / artifact_rel
    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    artifact_path.write_text("# Sample verified evidence\nok=true\n", encoding="utf-8")

    receipt_rel = "docs/evidence/receipts/rcpt_sample_a01.json"
    receipt_path: Path | None = None
    linked_receipts: list[str] = []

    if include_receipt:
        payload: dict[str, Any] = {
            "requirement_ids": ["A-01"],
            "outcome": "pass",
            "test_identity": "pytest::test_sample_live",
            "methodology": "Executed real check against fixture artifact.",
            "git_commit": "25dc30f0c",
            "runtime_build_id": "jaeger-0.0.9-dev@25dc30f0c",
            "executed_utc": "2026-12-24T22:30:00Z",
            "environment_class": "live_production",
            "artifact_refs": [{"path": artifact_rel, "kind": "qualification_report"}],
            "remaining_limitations": ["Fixture test scope only."],
            "owner_acceptance": "pending",
        }
        if receipt_overrides:
            payload.update(receipt_overrides)
        receipt_path = repo / receipt_rel
        receipts_mod.write_signed_receipt(receipt_path, payload, repo_root=repo)
        linked_receipts = [receipt_rel]

    reg_data = {
        "schema": "jaeger-master-requirements/v1",
        "updated_utc": "2026-12-24T22:30:00Z",
        "initiatives": ["core_agent_fundamentals"],
        "requirements": [
            {
                "id": "A-01",
                "requirement": "Sample requirement",
                "source": "docs/test.md",
                "category": "A",
                "initiative": "core_agent_fundamentals",
                "qualification_track": "software_hermes",
                "priority": "critical",
                "weight": 100,
                "dependencies": [],
                "workstream": "Core",
                "implementation_status": "done",
                "integration_status": "integrated",
                "maturity_impl": maturity_impl,
                "maturity_ops": maturity_ops,
                "test_evidence": ["tests/test_master_requirements_registry.py"],
                "runtime_verification": runtime_verification,
                "verification_receipts": linked_receipts,
                "owner_acceptance": req_owner_acceptance,
                "remaining_blockers": [],
            }
        ],
    }
    reg_path = repo / "docs" / "requirements" / "master_registry.json"
    reg_path.parent.mkdir(parents=True, exist_ok=True)
    reg_path.write_text(json.dumps(reg_data, indent=2), encoding="utf-8")
    return repo, reg_path, receipt_path, artifact_path


def test_master_registry_validates_all_receipts_integrity_and_weights() -> None:
    scorer = _load_scorer()
    receipts_mod = _load_receipts()
    data = scorer.load_and_validate_registry(REGISTRY_PATH, repo_root=ROOT)
    scores = scorer.compute_scores(data)

    for cat in ("A", "B", "C", "D", "E", "M"):
        assert cat in scores["categories"]
        assert scores["categories"][cat]["weight_sum"] == 100.0

    for track in ("software_hermes", "physical_droid", "public_distribution"):
        assert track in scores["qualification_tracks"]

    present_initiatives = {r["initiative"] for r in data["requirements"]}
    assert set(data["initiatives"]) == present_initiatives

    # Verify every live_verified / sustained_proven requirement has >=1 valid passing receipt
    checked_receipts = 0
    for req in data["requirements"]:
        rcpts = req["verification_receipts"]
        assert isinstance(rcpts, list)
        for rel in rcpts:
            parsed, errs = receipts_mod.load_and_validate_receipt_file(rel, repo_root=ROOT)
            assert errs == []
            assert parsed is not None
            assert req["id"] in parsed["requirement_ids"]
            assert parsed["integrity_sha256"] == receipts_mod.compute_receipt_integrity_sha256(parsed)
            checked_receipts += 1
        if req["maturity_impl"] in {"live_verified", "sustained_proven"} or req["maturity_ops"] in {
            "live_verified",
            "sustained_proven",
        }:
            assert len(rcpts) >= 1

    assert checked_receipts >= 5
    assert scores["receipt_summary"]["unique_verified_receipts"] >= 3


def test_scorer_rejects_inflated_ops_credit_without_runtime_verification(tmp_path: Path) -> None:
    scorer = _load_scorer()
    data = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    bad = copy.deepcopy(data)
    bad["requirements"][0]["maturity_ops"] = "live_verified"
    bad["requirements"][0]["runtime_verification"] = ""
    p = tmp_path / "bad_registry.json"
    p.write_text(json.dumps(bad), encoding="utf-8")

    with pytest.raises(ValueError, match="requires non-empty runtime_verification"):
        scorer.load_and_validate_registry(p, repo_root=ROOT)


@pytest.mark.parametrize(
    ("maturity_impl", "maturity_ops"),
    [
        ("live_verified", "live_verified"),
        ("live_verified", "integration_tested"),
    ],
)
def test_non_empty_runtime_verification_without_receipt_is_rejected_for_live_verified(
    tmp_path: Path,
    maturity_impl: str,
    maturity_ops: str,
) -> None:
    scorer = _load_scorer()
    repo, reg_path, _rcpt, _art = _make_isolated_registry(
        tmp_path,
        maturity_impl=maturity_impl,
        maturity_ops=maturity_ops,
        runtime_verification="Claimed live verified in prose without any structured receipt",
        include_receipt=False,
    )

    with pytest.raises(ValueError, match="requires at least one valid structured verification receipt"):
        scorer.load_and_validate_registry(reg_path, repo_root=repo)


def test_tampered_receipt_integrity_sha256_mismatch_is_rejected(tmp_path: Path) -> None:
    scorer = _load_scorer()
    repo, reg_path, rcpt_path, _art = _make_isolated_registry(tmp_path)
    assert rcpt_path is not None

    # Tamper with a receipt field after signing without updating integrity_sha256
    tampered = json.loads(rcpt_path.read_text(encoding="utf-8"))
    tampered["methodology"] = "Post-hoc tampered methodology text"
    rcpt_path.write_text(json.dumps(tampered, indent=2), encoding="utf-8")

    with pytest.raises(ValueError, match="integrity_sha256 mismatch"):
        scorer.load_and_validate_registry(reg_path, repo_root=repo)


def test_irrelevant_receipt_mismatched_requirement_ids_is_rejected(tmp_path: Path) -> None:
    scorer = _load_scorer()
    repo, reg_path, _rcpt, _art = _make_isolated_registry(
        tmp_path,
        receipt_overrides={"requirement_ids": ["B-99"]},
    )

    with pytest.raises(ValueError, match="does not include 'A-01' in requirement_ids"):
        scorer.load_and_validate_registry(reg_path, repo_root=repo)


@pytest.mark.parametrize("bad_outcome", ["fail", "partial"])
def test_non_passing_receipt_outcome_is_rejected_for_live_verified(
    tmp_path: Path,
    bad_outcome: str,
) -> None:
    scorer = _load_scorer()
    repo, reg_path, _rcpt, _art = _make_isolated_registry(
        tmp_path,
        receipt_overrides={"outcome": bad_outcome},
    )

    with pytest.raises(ValueError, match="requires at least one linked verification receipt with outcome=='pass'"):
        scorer.load_and_validate_registry(reg_path, repo_root=repo)


def test_altered_repo_artifact_sha256_is_rejected(tmp_path: Path) -> None:
    scorer = _load_scorer()
    repo, reg_path, _rcpt, artifact_path = _make_isolated_registry(tmp_path)

    # Modify the referenced repo artifact after receipt signing
    artifact_path.write_text("# Sample verified evidence\nok=false (altered)\n", encoding="utf-8")

    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        scorer.load_and_validate_registry(reg_path, repo_root=repo)


def test_sustained_proven_without_owner_acceptance_or_live_env_is_rejected(tmp_path: Path) -> None:
    scorer = _load_scorer()

    # Case 1: receipt owner_acceptance is still "pending"
    repo1, reg1, _rcpt1, _art1 = _make_isolated_registry(
        tmp_path / "case1",
        maturity_impl="sustained_proven",
        maturity_ops="sustained_proven",
        req_owner_acceptance="accepted",
        receipt_overrides={"owner_acceptance": "pending", "environment_class": "live_production"},
    )
    with pytest.raises(ValueError, match="sustained_proven requires a passing receipt with owner_acceptance=='accepted'"):
        scorer.load_and_validate_registry(reg1, repo_root=repo1)

    # Case 2: requirement owner_acceptance is "pending" even if receipt is "accepted"
    repo2, reg2, _rcpt2, _art2 = _make_isolated_registry(
        tmp_path / "case2",
        maturity_impl="sustained_proven",
        maturity_ops="sustained_proven",
        req_owner_acceptance="pending",
        receipt_overrides={"owner_acceptance": "accepted", "environment_class": "owner_pilot"},
    )
    with pytest.raises(ValueError, match="sustained_proven requires requirement owner_acceptance=='accepted'"):
        scorer.load_and_validate_registry(reg2, repo_root=repo2)

    # Case 3: environment_class is isolated_runtime instead of live_production/physical_hardware_hil/owner_pilot
    repo3, reg3, _rcpt3, _art3 = _make_isolated_registry(
        tmp_path / "case3",
        maturity_impl="sustained_proven",
        maturity_ops="sustained_proven",
        req_owner_acceptance="accepted",
        receipt_overrides={"owner_acceptance": "accepted", "environment_class": "isolated_runtime"},
    )
    with pytest.raises(ValueError, match="environment_class in"):
        scorer.load_and_validate_registry(reg3, repo_root=repo3)

    # Case 4: valid sustained_proven passes cleanly
    repo4, reg4, _rcpt4, _art4 = _make_isolated_registry(
        tmp_path / "case4",
        maturity_impl="sustained_proven",
        maturity_ops="sustained_proven",
        req_owner_acceptance="accepted",
        receipt_overrides={"owner_acceptance": "accepted", "environment_class": "owner_pilot"},
    )
    validated = scorer.load_and_validate_registry(reg4, repo_root=repo4)
    scores = scorer.compute_scores(validated)
    assert scores["categories"]["A"]["impl_pct"] == 100.0
    assert scores["categories"]["A"]["ops_pct"] == 100.0


def test_external_snapshot_artifact_requires_64hex_and_explicit_kind(tmp_path: Path) -> None:
    scorer = _load_scorer()
    receipts_mod = _load_receipts()
    fake_sha = "a" * 64

    # Valid external_snapshot (even though file does not exist on clean CI runner) passes via self-hash
    repo_ok, reg_ok, _r_ok, _a_ok = _make_isolated_registry(
        tmp_path / "ok",
        receipt_overrides={
            "artifact_refs": [
                {
                    "path": "~/.jaeger/benchmarks/nonexistent_on_ci_report.json",
                    "sha256": fake_sha,
                    "kind": "external_snapshot",
                }
            ]
        },
    )
    validated = scorer.load_and_validate_registry(reg_ok, repo_root=repo_ok)
    assert validated["requirements"][0]["id"] == "A-01"

    # External path without kind='external_snapshot' is rejected
    errs, _meta = receipts_mod.validate_receipt_payload(
        {
            "schema": "jaeger-verification-receipt/v1",
            "receipt_id": "rcpt_ext_bad",
            "requirement_ids": ["A-01"],
            "outcome": "pass",
            "test_identity": "pytest::ext",
            "methodology": "External check.",
            "git_commit": "25dc30f0c",
            "runtime_build_id": "jaeger-0.0.9-dev@25dc30f0c",
            "executed_utc": "2026-12-24T22:30:00Z",
            "environment_class": "live_production",
            "artifact_refs": [
                {
                    "path": "~/.jaeger/benchmarks/report.json",
                    "sha256": fake_sha,
                    "kind": "qualification_report",
                }
            ],
            "remaining_limitations": [],
            "owner_acceptance": "pending",
            "integrity_sha256": fake_sha,
        },
        expected_receipt_id="rcpt_ext_bad",
        repo_root=tmp_path,
        label="rcpt_ext_bad",
    )
    assert any("must set kind='external_snapshot'" in e for e in errs)

