"""Tests for the permanent master requirements registry, 7-tier receipts, and readiness scorer."""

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
    qualification_track: str = "software_hermes",
    runtime_verification: str = "Live verified in isolated test fixture",
    req_owner_acceptance: str = "pending",
    req_extra: dict[str, Any] | None = None,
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
            "evidence_tier": "conversational_model_execution",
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

    req_item: dict[str, Any] = {
        "id": "A-01",
        "requirement": "Sample requirement",
        "source": "docs/test.md",
        "category": "A",
        "initiative": "core_agent_fundamentals",
        "qualification_track": qualification_track,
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
    if req_extra:
        req_item.update(req_extra)

    reg_data = {
        "schema": "jaeger-master-requirements/v1",
        "updated_utc": "2026-12-24T22:30:00Z",
        "initiatives": ["core_agent_fundamentals"],
        "requirements": [req_item],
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
    spec_initiatives = set((data.get("initiative_specs") or {}).keys())
    assert set(data["initiatives"]) == (present_initiatives | spec_initiatives)
    assert len(data["requirements"]) == 47
    assert "project_presence" in data["initiatives"]
    assert "project_presence" in spec_initiatives

    checked_receipts = 0
    for req in data["requirements"]:
        rcpts = req["verification_receipts"]
        assert isinstance(rcpts, list)
        for rel in rcpts:
            parsed, errs = receipts_mod.load_and_validate_receipt_file(rel, repo_root=ROOT)
            assert errs == []
            assert parsed is not None
            assert parsed["evidence_tier"] in receipts_mod.VALID_EVIDENCE_TIERS
            assert req["id"] in parsed["requirement_ids"]
            assert parsed["integrity_sha256"] == receipts_mod.compute_receipt_integrity_sha256(parsed)
            checked_receipts += 1
        if req["maturity_impl"] in {"live_verified", "sustained_proven"} or req["maturity_ops"] in {
            "live_verified",
            "sustained_proven",
        }:
            assert len(rcpts) >= 1

    room = next(req for req in data["requirements"] if req["id"] == "B-04")
    assert room["maturity_ops"] == "live_verified"
    assert "docs/evidence/receipts/rcpt_rc_group_review.json" in room["verification_receipts"]
    assert checked_receipts >= 6
    assert scores["receipt_summary"]["unique_verified_receipts"] == 6
    etb = scores["evidence_tier_breakdown"]
    assert etb["receipts_by_tier"]["gateway_api_integration"] == 1
    assert etb["receipts_by_tier"]["conversational_model_execution"] == 4
    assert etb["receipts_by_tier"]["production_verification"] == 1
    assert sum(etb["requirements_by_highest_passing_tier"].values()) == len(data["requirements"])
    md = scorer.render_dashboard_markdown(data, scores)
    assert "Evidence-Tier Breakdown" in md
    assert "Project Presence" in md

    pp = scores["project_presence"]
    assert pp["total_checks"] == 27
    assert pp["mapped_checks"] + pp["unmapped_checks"] == 27
    assert pp["unmapped_checks"] >= 7
    assert pp["alters_core_scores"] is False
    assert sum(pp["counts_by_outcome"].values()) == 27
    assert pp["phases"]["0"]["total"] == 7
    assert pp["phases"]["1"]["total"] == 8
    assert pp["phases"]["2"]["total"] == 4
    assert pp["phases"]["3"]["total"] == 6
    assert pp["phases"]["4"]["total"] == 2
    # Existing A-E / M scores are never inflated by Project Presence additive checks
    assert scores["categories"]["B"]["ops_pct"] == 53.1
    assert scores["qualification_tracks"]["software_hermes"]["ops_pct"] == 62.81


def test_scorer_rejects_inflated_ops_credit_without_runtime_verification(tmp_path: Path) -> None:
    scorer = _load_scorer()
    bad = copy.deepcopy(json.loads(REGISTRY_PATH.read_text(encoding="utf-8")))
    bad["requirements"][0]["maturity_ops"] = "live_verified"
    bad["requirements"][0]["runtime_verification"] = ""
    p = tmp_path / "bad_registry.json"
    p.write_text(json.dumps(bad), encoding="utf-8")

    with pytest.raises(ValueError, match="requires non-empty runtime_verification"):
        scorer.load_and_validate_registry(p, repo_root=ROOT)


@pytest.mark.parametrize(("maturity_impl", "maturity_ops"), [("live_verified", "live_verified"), ("live_verified", "integration_tested")])
def test_non_empty_runtime_verification_without_receipt_is_rejected_for_live_verified(
    tmp_path: Path, maturity_impl: str, maturity_ops: str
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
    tampered = json.loads(rcpt_path.read_text(encoding="utf-8"))
    tampered["methodology"] = "Post-hoc tampered methodology text"
    rcpt_path.write_text(json.dumps(tampered, indent=2), encoding="utf-8")

    with pytest.raises(ValueError, match="integrity_sha256 mismatch"):
        scorer.load_and_validate_registry(reg_path, repo_root=repo)


def test_irrelevant_receipt_mismatched_requirement_ids_is_rejected(tmp_path: Path) -> None:
    scorer = _load_scorer()
    repo, reg_path, _rcpt, _art = _make_isolated_registry(tmp_path, receipt_overrides={"requirement_ids": ["B-99"]})
    with pytest.raises(ValueError, match="does not include 'A-01' in requirement_ids"):
        scorer.load_and_validate_registry(reg_path, repo_root=repo)


@pytest.mark.parametrize("bad_outcome", ["fail", "partial"])
def test_non_passing_receipt_outcome_is_rejected_for_live_verified(tmp_path: Path, bad_outcome: str) -> None:
    scorer = _load_scorer()
    repo, reg_path, _rcpt, _art = _make_isolated_registry(tmp_path, receipt_overrides={"outcome": bad_outcome})
    with pytest.raises(ValueError, match="requires at least one linked verification receipt with outcome=='pass'"):
        scorer.load_and_validate_registry(reg_path, repo_root=repo)


def test_altered_repo_artifact_sha256_is_rejected(tmp_path: Path) -> None:
    scorer = _load_scorer()
    repo, reg_path, _rcpt, artifact_path = _make_isolated_registry(tmp_path)
    artifact_path.write_text("# Sample verified evidence\nok=false (altered)\n", encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        scorer.load_and_validate_registry(reg_path, repo_root=repo)


@pytest.mark.parametrize("low_tier", ["synthetic_fixture", "direct_module", "gateway_api_integration"])
def test_lower_evidence_tiers_with_valid_sha256_rejected_for_live_verified_ops(tmp_path: Path, low_tier: str) -> None:
    scorer = _load_scorer()
    repo, reg_path, _rcpt, _art = _make_isolated_registry(
        tmp_path,
        maturity_impl="live_verified",
        maturity_ops="live_verified",
        receipt_overrides={"evidence_tier": low_tier, "environment_class": "isolated_runtime"},
    )
    with pytest.raises(ValueError, match="lower evidence tiers cannot grant live_verified ops credit"):
        scorer.load_and_validate_registry(reg_path, repo_root=repo)


def test_gateway_api_integration_allows_live_impl_with_integration_tested_ops(tmp_path: Path) -> None:
    scorer = _load_scorer()
    repo, reg_path, _rcpt, _art = _make_isolated_registry(
        tmp_path,
        maturity_impl="live_verified",
        maturity_ops="integration_tested",
        receipt_overrides={"evidence_tier": "gateway_api_integration", "environment_class": "isolated_runtime"},
    )
    validated = scorer.load_and_validate_registry(reg_path, repo_root=repo)
    scores = scorer.compute_scores(validated)
    assert scores["categories"]["A"]["impl_pct"] == 85.0
    assert scores["categories"]["A"]["ops_pct"] == 70.0


@pytest.mark.parametrize("low_tier", ["synthetic_fixture", "direct_module"])
def test_synthetic_and_direct_module_rejected_even_for_live_verified_impl(tmp_path: Path, low_tier: str) -> None:
    scorer = _load_scorer()
    repo, reg_path, _rcpt, _art = _make_isolated_registry(
        tmp_path,
        maturity_impl="live_verified",
        maturity_ops="unit_tested",
        receipt_overrides={"evidence_tier": low_tier, "environment_class": "ci_clean_runner"},
    )
    with pytest.raises(ValueError, match="maturity_impl='live_verified' requires a passing receipt with evidence_tier"):
        scorer.load_and_validate_registry(reg_path, repo_root=repo)


def test_conversational_model_execution_accepted_for_software_hermes_ops(tmp_path: Path) -> None:
    scorer = _load_scorer()
    repo, reg_path, _rcpt, _art = _make_isolated_registry(
        tmp_path,
        maturity_impl="live_verified",
        maturity_ops="live_verified",
        qualification_track="software_hermes",
        receipt_overrides={"evidence_tier": "conversational_model_execution", "environment_class": "live_production"},
    )
    validated = scorer.load_and_validate_registry(reg_path, repo_root=repo)
    scores = scorer.compute_scores(validated)
    assert scores["categories"]["A"]["ops_pct"] == 85.0


def test_conversational_model_execution_rejected_for_physical_droid_and_external_tagged(tmp_path: Path) -> None:
    scorer = _load_scorer()
    # Physical droid rejects conversational_model_execution even in live_production
    repo1, reg1, _r1, _a1 = _make_isolated_registry(
        tmp_path / "droid_model_tier",
        maturity_impl="live_verified",
        maturity_ops="live_verified",
        qualification_track="physical_droid",
        receipt_overrides={"evidence_tier": "conversational_model_execution", "environment_class": "live_production"},
    )
    with pytest.raises(ValueError, match="physical_droid maturity_ops='live_verified' requires"):
        scorer.load_and_validate_registry(reg1, repo_root=repo1)

    # Physical droid also rejects real_external_integration in isolated_runtime
    repo2, reg2, _r2, _a2 = _make_isolated_registry(
        tmp_path / "droid_iso_env",
        maturity_impl="live_verified",
        maturity_ops="live_verified",
        qualification_track="physical_droid",
        receipt_overrides={"evidence_tier": "real_external_integration", "environment_class": "isolated_runtime"},
    )
    with pytest.raises(ValueError, match="physical_droid maturity_ops='live_verified' requires"):
        scorer.load_and_validate_registry(reg2, repo_root=repo2)

    # Physical droid accepts real_external_integration in physical_hardware_hil
    repo3, reg3, _r3, _a3 = _make_isolated_registry(
        tmp_path / "droid_hil_ok",
        maturity_impl="live_verified",
        maturity_ops="live_verified",
        qualification_track="physical_droid",
        receipt_overrides={"evidence_tier": "real_external_integration", "environment_class": "physical_hardware_hil"},
    )
    assert scorer.load_and_validate_registry(reg3, repo_root=repo3)["requirements"][0]["id"] == "A-01"

    # Software requirement tagged requires_external_verification also rejects conversational_model_execution
    repo4, reg4, _r4, _a4 = _make_isolated_registry(
        tmp_path / "ext_tagged",
        maturity_impl="live_verified",
        maturity_ops="live_verified",
        qualification_track="software_hermes",
        req_extra={"requires_external_verification": True},
        receipt_overrides={"evidence_tier": "conversational_model_execution", "environment_class": "live_production"},
    )
    with pytest.raises(ValueError, match="external/physical requirement maturity_ops='live_verified' requires"):
        scorer.load_and_validate_registry(reg4, repo_root=repo4)


def test_missing_or_invalid_evidence_tier_is_rejected(tmp_path: Path) -> None:
    receipts_mod = _load_receipts()
    base = {
        "schema": "jaeger-verification-receipt/v1",
        "receipt_id": "rcpt_bad_tier",
        "requirement_ids": ["A-01"],
        "outcome": "pass",
        "test_identity": "pytest::tier",
        "methodology": "Tier check.",
        "git_commit": "25dc30f0c",
        "runtime_build_id": "jaeger-0.0.9-dev@25dc30f0c",
        "executed_utc": "2026-12-24T22:30:00Z",
        "environment_class": "live_production",
        "artifact_refs": [{"path": "~/.jaeger/report.json", "sha256": "a" * 64, "kind": "external_snapshot"}],
        "remaining_limitations": [],
        "owner_acceptance": "pending",
        "integrity_sha256": "a" * 64,
    }
    errs_missing, _ = receipts_mod.validate_receipt_payload(base, expected_receipt_id="rcpt_bad_tier", repo_root=tmp_path)
    assert any("missing required field 'evidence_tier'" in e for e in errs_missing)

    bad_tier = {**base, "evidence_tier": "unit_mock_magic"}
    errs_invalid, _ = receipts_mod.validate_receipt_payload(bad_tier, expected_receipt_id="rcpt_bad_tier", repo_root=tmp_path)
    assert any("evidence_tier must be one of" in e for e in errs_invalid)


def test_sustained_proven_requires_owner_acceptance_tier_flag_and_live_env(tmp_path: Path) -> None:
    scorer = _load_scorer()

    # Case 1: receipt owner_acceptance is still "pending"
    repo1, reg1, _r1, _a1 = _make_isolated_registry(
        tmp_path / "case1",
        maturity_impl="sustained_proven",
        maturity_ops="sustained_proven",
        req_owner_acceptance="accepted",
        receipt_overrides={"evidence_tier": "owner_acceptance", "owner_acceptance": "pending", "environment_class": "live_production"},
    )
    with pytest.raises(ValueError, match="sustained_proven requires a passing receipt with owner_acceptance=='accepted'"):
        scorer.load_and_validate_registry(reg1, repo_root=repo1)

    # Case 2: requirement owner_acceptance is "pending"
    repo2, reg2, _r2, _a2 = _make_isolated_registry(
        tmp_path / "case2",
        maturity_impl="sustained_proven",
        maturity_ops="sustained_proven",
        req_owner_acceptance="pending",
        receipt_overrides={"evidence_tier": "owner_acceptance", "owner_acceptance": "accepted", "environment_class": "owner_pilot"},
    )
    with pytest.raises(ValueError, match="sustained_proven requires requirement owner_acceptance=='accepted'"):
        scorer.load_and_validate_registry(reg2, repo_root=repo2)

    # Case 3: environment_class is isolated_runtime
    repo3, reg3, _r3, _a3 = _make_isolated_registry(
        tmp_path / "case3",
        maturity_impl="sustained_proven",
        maturity_ops="sustained_proven",
        req_owner_acceptance="accepted",
        receipt_overrides={"evidence_tier": "owner_acceptance", "owner_acceptance": "accepted", "environment_class": "isolated_runtime"},
    )
    with pytest.raises(ValueError, match="environment_class in"):
        scorer.load_and_validate_registry(reg3, repo_root=repo3)

    # Case 4: evidence_tier is production_verification instead of owner_acceptance
    repo4, reg4, _r4, _a4 = _make_isolated_registry(
        tmp_path / "case4",
        maturity_impl="sustained_proven",
        maturity_ops="sustained_proven",
        req_owner_acceptance="accepted",
        receipt_overrides={"evidence_tier": "production_verification", "owner_acceptance": "accepted", "environment_class": "live_production"},
    )
    with pytest.raises(ValueError, match="evidence_tier=='owner_acceptance'"):
        scorer.load_and_validate_registry(reg4, repo_root=repo4)

    # Case 5: valid sustained_proven passes cleanly
    repo5, reg5, _r5, _a5 = _make_isolated_registry(
        tmp_path / "case5",
        maturity_impl="sustained_proven",
        maturity_ops="sustained_proven",
        req_owner_acceptance="accepted",
        receipt_overrides={"evidence_tier": "owner_acceptance", "owner_acceptance": "accepted", "environment_class": "owner_pilot"},
    )
    validated = scorer.load_and_validate_registry(reg5, repo_root=repo5)
    scores = scorer.compute_scores(validated)
    assert scores["categories"]["A"]["impl_pct"] == 100.0
    assert scores["categories"]["A"]["ops_pct"] == 100.0


def test_external_snapshot_artifact_requires_64hex_and_explicit_kind(tmp_path: Path) -> None:
    scorer = _load_scorer()
    receipts_mod = _load_receipts()
    fake_sha = "a" * 64

    repo_ok, reg_ok, _r_ok, _a_ok = _make_isolated_registry(
        tmp_path / "ok",
        receipt_overrides={
            "artifact_refs": [{"path": "~/.jaeger/benchmarks/nonexistent_on_ci_report.json", "sha256": fake_sha, "kind": "external_snapshot"}]
        },
    )
    assert scorer.load_and_validate_registry(reg_ok, repo_root=repo_ok)["requirements"][0]["id"] == "A-01"

    errs, _meta = receipts_mod.validate_receipt_payload(
        {
            "schema": "jaeger-verification-receipt/v1",
            "receipt_id": "rcpt_ext_bad",
            "requirement_ids": ["A-01"],
            "outcome": "pass",
            "evidence_tier": "production_verification",
            "test_identity": "pytest::ext",
            "methodology": "External check.",
            "git_commit": "25dc30f0c",
            "runtime_build_id": "jaeger-0.0.9-dev@25dc30f0c",
            "executed_utc": "2026-12-24T22:30:00Z",
            "environment_class": "live_production",
            "artifact_refs": [{"path": "~/.jaeger/benchmarks/report.json", "sha256": fake_sha, "kind": "qualification_report"}],
            "remaining_limitations": [],
            "owner_acceptance": "pending",
            "integrity_sha256": fake_sha,
        },
        expected_receipt_id="rcpt_ext_bad",
        repo_root=tmp_path,
        label="rcpt_ext_bad",
    )
    assert any("must set kind='external_snapshot'" in e for e in errs)


def test_committed_dashboard_matches_scorer_output() -> None:
    """docs/vision-recovery/DASHBOARD.md must stay in sync with scripts/score_readiness.py."""
    scorer = _load_scorer()
    data = scorer.load_and_validate_registry(REGISTRY_PATH)
    scores = scorer.compute_scores(data)
    expected_md = scorer.render_dashboard_markdown(data, scores)
    dashboard_path = ROOT / "docs" / "vision-recovery" / "DASHBOARD.md"
    assert dashboard_path.is_file()
    assert dashboard_path.read_text(encoding="utf-8") == expected_md


def test_scorer_invokes_sync_master_registry_without_overwriting_receipt_maturity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Scoring master_registry.json invokes jaeger_status.sync_master_registry without altering receipt-gated maturity."""
    import jaeger_status
    scorer = _load_scorer()

    calls: list[Path] = []
    orig_sync = jaeger_status.sync_master_registry

    def _spy_sync(registry_path, service, *, repo_root=None):
        calls.append(Path(registry_path))
        return orig_sync(registry_path, service, repo_root=repo_root)

    monkeypatch.setattr(jaeger_status, "sync_master_registry", _spy_sync)

    raw_before = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    expected_maturities = {
        r["id"]: (r["maturity_impl"], r["maturity_ops"]) for r in raw_before["requirements"]
    }

    data = scorer.load_and_validate_registry(REGISTRY_PATH)
    scores = scorer.compute_scores(data)

    assert len(calls) == 1
    assert calls[0].resolve() == REGISTRY_PATH.resolve()
    dms = scores["derived_module_status"]
    assert dms["status_source"] == "jaeger-status"
    assert dms["requirement_count"] == len(raw_before["requirements"])
    for r in data["requirements"]:
        assert (r["maturity_impl"], r["maturity_ops"]) == expected_maturities[r["id"]]
