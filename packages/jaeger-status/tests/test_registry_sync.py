"""Tests for master_registry.json integrity and jaeger-status requirement derivation."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from jaeger_contracts import Evidence, EvidenceKind, EvidenceOutcome, HealthState, MaturityLevel
from jaeger_status import (
    EvidenceLedger,
    ModuleGraph,
    ModuleStatusService,
    derive_requirement_status,
    find_repo_root,
    sync_master_registry,
)

REPO_ROOT = find_repo_root()
REGISTRY_PATH = REPO_ROOT / "docs" / "requirements" / "master_registry.json"
WAVE3_RECEIPT_PATH = (
    REPO_ROOT / "docs" / "evidence" / "receipts" / "rcpt_wave3_isolated_runtime_qualification.json"
)
SKILL_RECEIPT_REL = "docs/evidence/receipts/rcpt_conversational_skill_activation.json"


def _load_registry() -> dict:
    return json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))


def test_master_registry_metadata_and_all_47_requirements_have_valid_modules() -> None:
    data = _load_registry()
    graph = ModuleGraph.from_repo(REPO_ROOT, compute_hashes=False)
    valid_modules = set(graph.module_names())

    receipt = REPO_ROOT / "docs/evidence/receipts/rcpt_rc_group_review.json"
    latest = json.loads(receipt.read_text(encoding="utf-8"))
    assert data["updated_utc"] == latest["executed_utc"] == "2027-01-01T17:29:17Z"
    assert latest["requirement_ids"] == ["B-04"] and latest["outcome"] == "pass"
    assert data["status_source"] == "jaeger-status"
    assert len(data["requirements"]) == 47

    for req in data["requirements"]:
        mods = req.get("modules")
        assert isinstance(mods, list) and len(mods) >= 1, f"{req['id']} missing modules"
        for mod in mods:
            assert mod in valid_modules, f"{req['id']} references unknown module {mod!r}"


def test_zero_missing_in_repo_test_evidence_paths_including_a07_and_c01() -> None:
    data = _load_registry()
    reqs_by_id = {req["id"]: req for req in data["requirements"]}

    assert (
        "dev/benchmark/core_agent_parity/test_e2e_runtime_autonomy_ws_parity.py"
        in reqs_by_id["A-07"]["test_evidence"]
    )
    assert (
        "packages/jaeger-gateway/tests/test_e2e_runtime_autonomy_ws_parity.py"
        not in reqs_by_id["A-07"]["test_evidence"]
    )
    assert (
        "packages/jaeger-gateway/tests/test_mail_steward_service.py"
        not in reqs_by_id["C-01"]["test_evidence"]
    )
    assert "packages/jaeger-gateway/tests/test_mail_steward_action_path.py" in reqs_by_id["C-01"]["test_evidence"]
    assert "packages/jaeger-gateway/tests/test_mail_steward_control_path.py" in reqs_by_id["C-01"]["test_evidence"]
    assert "packages/jaeger-macos/tests/test_mail_steward_core.py" in reqs_by_id["C-01"]["test_evidence"]

    missing: list[str] = []
    for req in data["requirements"]:
        for rel in req.get("test_evidence") or []:
            if rel.startswith("/") or rel.startswith("~"):
                continue
            if not (REPO_ROOT / rel).exists():
                missing.append(f"{req['id']}:{rel}")
    assert missing == []


def test_skill_activation_receipt_linked_to_a09_and_b05_without_inflating_maturity() -> None:
    data = _load_registry()
    reqs_by_id = {req["id"]: req for req in data["requirements"]}

    for rid in ("A-09", "B-05"):
        req = reqs_by_id[rid]
        assert SKILL_RECEIPT_REL in req["verification_receipts"]
        assert req["maturity_ops"] != "live_verified"


def test_zero_stale_wave3_blockers_remain_on_wave3_covered_requirements() -> None:
    data = _load_registry()
    w3_receipt = json.loads(WAVE3_RECEIPT_PATH.read_text(encoding="utf-8"))
    w3_ids = set(w3_receipt["requirement_ids"])

    stale: list[str] = []
    for req in data["requirements"]:
        if req["id"] not in w3_ids:
            continue
        for blocker in req.get("remaining_blockers") or []:
            if "in wave 3" in blocker.lower():
                stale.append(f"{req['id']}:{blocker}")
    assert stale == []


def test_linked_issues_contains_backlog_and_qualification_gates_with_valid_links() -> None:
    data = _load_registry()
    graph = ModuleGraph.from_repo(REPO_ROOT, compute_hashes=False)
    valid_modules = set(graph.module_names())
    valid_req_ids = {req["id"] for req in data["requirements"]}

    issues = data.get("linked_issues")
    assert isinstance(issues, list) and len(issues) >= 30

    by_id = {issue["issue_id"]: issue for issue in issues}
    assert len(by_id) == len(issues)

    # Dec 27 reliability parity backlog items
    for expected_id in ("R1-01", "R1-05", "R1-09", "R2-01", "R2-05", "R2-07", "R3-01", "R3-02"):
        assert expected_id in by_id
        assert by_id[expected_id]["source"] == "2026-12-27-reliability-parity-backlog"

    # Qualification framework P0 photo contract + Gates 01..13
    assert "P0-PHOTO" in by_id
    assert by_id["P0-PHOTO"]["source"] == "jaegerai-010-qualification-framework"
    for gate_num in range(1, 14):
        gid = f"GATE-{gate_num:02d}"
        assert gid in by_id
        assert by_id[gid]["source"] == "jaegerai-010-qualification-framework"

    for issue in issues:
        assert issue["source"] in {
            "2026-12-27-reliability-parity-backlog",
            "jaegerai-010-qualification-framework",
        }
        assert issue["title"]
        assert issue["priority"]
        assert issue["status"]
        assert issue["requirement_ids"]
        assert issue["modules"]
        for rid in issue["requirement_ids"]:
            assert rid in valid_req_ids, f"{issue['issue_id']} unknown req {rid}"
        for mod in issue["modules"]:
            assert mod in valid_modules, f"{issue['issue_id']} unknown module {mod}"


def test_sync_master_registry_derives_status_with_evidence_ids(tmp_path: Path) -> None:
    graph = ModuleGraph.from_repo(REPO_ROOT, compute_hashes=True)
    ledger = EvidenceLedger(db_path=tmp_path / "status.sqlite3")
    service = ModuleStatusService(graph=graph, ledger=ledger)

    try:
        now = time.time()
        # Record passing unit-test evidence for jaeger-models and live receipt for jaeger-gateway
        models_hash = graph.compute_package_hash("jaeger-models")
        gateway_hash = graph.compute_package_hash("jaeger-gateway")

        ev_models = Evidence(
            evidence_id="",
            module="jaeger-models",
            kind=EvidenceKind.PACKAGE_TEST_RESULT,
            outcome=EvidenceOutcome.PASS,
            timestamp=now,
            commit_sha="abc1234",
            package_hash=models_hash,
            source="pytest",
            producer="test_registry_sync",
            details={"summary": "jaeger-models unit tests passed"},
        )
        ev_gateway = Evidence(
            evidence_id="",
            module="jaeger-gateway",
            kind=EvidenceKind.READINESS_RECEIPT,
            outcome=EvidenceOutcome.PASS,
            timestamp=now,
            commit_sha="abc1234",
            package_hash=gateway_hash,
            source="readiness",
            producer="test_registry_sync",
            details={"summary": "jaeger-gateway live soak passed"},
        )
        service.record_evidence(ev_models)
        service.record_evidence(ev_gateway)

        derived = sync_master_registry(REGISTRY_PATH, service, repo_root=REPO_ROOT)
        assert len(derived) == 47

        by_id = {entry["id"]: entry for entry in derived}
        a02 = by_id["A-02"]
        # A-02 owns ["jaeger-models", "jaeger-gateway"] -> weakest maturity is unit_tested
        assert a02["status_source"] == "jaeger-status"
        assert a02["maturity"] == MaturityLevel.UNIT_TESTED.value
        assert a02["health"] == HealthState.HEALTHY.value
        assert ev_models.evidence_id in a02["evidence_ids"]
        assert ev_gateway.evidence_id in a02["evidence_ids"]

        # Hand-set fields on requirement never override derived status
        fake_req = {
            "id": "X-99",
            "modules": ["jaeger-models"],
            "maturity_impl": "sustained_proven",
            "maturity_ops": "sustained_proven",
        }
        derived_x99 = derive_requirement_status(fake_req, service)
        assert derived_x99["maturity"] == MaturityLevel.UNIT_TESTED.value
        assert derived_x99["health"] == HealthState.HEALTHY.value
        assert derived_x99["evidence_ids"] == [ev_models.evidence_id]
    finally:
        service.close()


def test_sync_master_registry_rejects_invalid_module_or_missing_evidence(tmp_path: Path) -> None:
    graph = ModuleGraph.from_repo(REPO_ROOT, compute_hashes=False)
    ledger = EvidenceLedger(db_path=tmp_path / "status.sqlite3")
    service = ModuleStatusService(graph=graph, ledger=ledger)

    try:
        bad_reg = tmp_path / "bad_registry.json"
        bad_reg.write_text(
            json.dumps(
                {
                    "schema": "jaeger-master-requirements/v1",
                    "requirements": [
                        {
                            "id": "A-01",
                            "modules": ["jaeger-nonexistent-pkg"],
                            "test_evidence": ["does/not/exist.py"],
                        }
                    ],
                    "linked_issues": [
                        {
                            "issue_id": "BAD-01",
                            "source": "2026-12-27-reliability-parity-backlog",
                            "title": "Bad link",
                            "priority": "P1",
                            "status": "open",
                            "requirement_ids": ["Z-99"],
                            "modules": ["jaeger-missing-mod"],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        with pytest.raises(ValueError) as exc_info:
            sync_master_registry(bad_reg, service, repo_root=REPO_ROOT)
        msg = str(exc_info.value)
        assert "jaeger-nonexistent-pkg" in msg
        assert "does/not/exist.py" in msg
        assert "Z-99" in msg
        assert "jaeger-missing-mod" in msg
    finally:
        service.close()


def test_vh2_historical_commit_hash_fresh_when_unchanged_and_stale_after_edit(
    tmp_path: Path,
) -> None:
    """VH-2: receipt package hash is computed as of its own git commit; missing commit never marks fresh."""
    import subprocess
    from jaeger_status.catalog import (
        compute_package_content_hash,
        compute_package_content_hash_at_commit,
    )
    from jaeger_status.ingestion import StatusEventIngestor

    repo = tmp_path / "repo"
    pkg_dir = repo / "packages" / "jaeger-alpha"
    (pkg_dir / "src" / "jaeger_alpha").mkdir(parents=True)
    (pkg_dir / "pyproject.toml").write_text(
        '[project]\nname = "jaeger-alpha"\nversion = "0.1.0"\n',
        encoding="utf-8",
    )
    mod_file = pkg_dir / "src" / "jaeger_alpha" / "__init__.py"
    mod_file.write_text("VALUE = 1\n", encoding="utf-8")

    def _git(*args: str) -> str:
        res = subprocess.run(
            ["git", "-C", str(repo), *args],
            check=True,
            capture_output=True,
            text=True,
        )
        return res.stdout.strip()

    _git("init", "-q")
    _git("config", "user.name", "Test")
    _git("config", "user.email", "test@example.com")
    _git("add", ".")
    _git("commit", "-q", "-m", "initial")
    commit1 = _git("rev-parse", "HEAD")

    # Historical hash at commit1 must match live disk hash identically.
    disk_hash_1 = compute_package_content_hash(pkg_dir)
    git_hash_1 = compute_package_content_hash_at_commit(repo, "packages/jaeger-alpha", commit1)
    assert git_hash_1 == disk_hash_1

    # Missing / unavailable commit (e.g. shallow CI) must return "" and never mark fresh.
    assert compute_package_content_hash_at_commit(
        repo, "packages/jaeger-alpha", "deadbeef0123456789abcdef0123456789abcdef"
    ) == ""

    rcpt_path = repo / "docs" / "evidence" / "receipts" / "rcpt_alpha.json"
    rcpt_path.parent.mkdir(parents=True, exist_ok=True)
    rcpt_path.write_text(
        json.dumps(
            {
                "receipt_id": "rcpt_alpha",
                "outcome": "pass",
                "evidence_tier": "direct_module",
                "git_commit": commit1,
                "executed_utc": "2026-12-28T00:00:00Z",
                "modules": ["jaeger-alpha"],
            }
        ),
        encoding="utf-8",
    )

    graph = ModuleGraph.from_repo(repo, compute_hashes=False)
    ledger = EvidenceLedger(db_path=tmp_path / "status1.sqlite3")
    try:
        ingestor = StatusEventIngestor(graph=graph, ledger=ledger, commit_sha="other-commit")
        inserted = ingestor.ingest_receipt_file(rcpt_path)
        assert len(inserted) == 1
        assert inserted[0].package_hash == disk_hash_1
        service = ModuleStatusService(graph=graph, ledger=ledger)
        st = service.status_answer("jaeger-alpha")[0]
        assert st.health == HealthState.HEALTHY
    finally:
        ledger.close()

    # Now mutate jaeger-alpha and commit; the receipt from commit1 must become STALE with drift reason.
    mod_file.write_text("VALUE = 2\n", encoding="utf-8")
    _git("add", ".")
    _git("commit", "-q", "-m", "change alpha")

    ledger2 = EvidenceLedger(db_path=tmp_path / "status2.sqlite3")
    try:
        ingestor2 = StatusEventIngestor(graph=graph, ledger=ledger2, commit_sha="other-commit")
        ingestor2.ingest_receipt_file(rcpt_path)
        service2 = ModuleStatusService(graph=graph, ledger=ledger2)
        st2 = service2.status_answer("jaeger-alpha")[0]
        assert st2.health == HealthState.STALE
        assert any("package hash drift" in r for r in st2.reasons)
    finally:
        ledger2.close()

    # Missing commit receipt must be STALE (never HEALTHY).
    missing_rcpt = repo / "docs" / "evidence" / "receipts" / "rcpt_missing.json"
    missing_rcpt.write_text(
        json.dumps(
            {
                "receipt_id": "rcpt_missing",
                "outcome": "pass",
                "evidence_tier": "direct_module",
                "git_commit": "deadbeef0123456789abcdef0123456789abcdef",
                "executed_utc": "2026-12-28T00:00:00Z",
                "modules": ["jaeger-alpha"],
            }
        ),
        encoding="utf-8",
    )
    ledger3 = EvidenceLedger(db_path=tmp_path / "status3.sqlite3")
    try:
        ingestor3 = StatusEventIngestor(graph=graph, ledger=ledger3, commit_sha="other-commit")
        inserted3 = ingestor3.ingest_receipt_file(missing_rcpt)
        assert len(inserted3) == 1
        assert inserted3[0].package_hash == ""
        service3 = ModuleStatusService(graph=graph, ledger=ledger3)
        st3 = service3.status_answer("jaeger-alpha")[0]
        assert st3.health == HealthState.STALE
    finally:
        ledger3.close()


def test_vh3_partial_receipt_scoped_to_named_requirements_only(tmp_path: Path) -> None:
    """VH-3: partial receipt degrades only the requirement_ids it names, not unrelated requirements."""
    import importlib.util
    import subprocess

    repo = tmp_path / "repo"
    pkg_dir = repo / "packages" / "jaeger-gateway"
    (pkg_dir / "src" / "jaeger_gateway").mkdir(parents=True)
    (pkg_dir / "pyproject.toml").write_text(
        '[project]\nname = "jaeger-gateway"\nversion = "0.1.0"\n',
        encoding="utf-8",
    )
    (pkg_dir / "src" / "jaeger_gateway" / "__init__.py").write_text("X = 1\n", encoding="utf-8")
    test_ev = repo / "packages" / "jaeger-gateway" / "tests" / "test_ok.py"
    test_ev.parent.mkdir(parents=True)
    test_ev.write_text("def test_ok(): pass\n", encoding="utf-8")

    def _git(*args: str) -> str:
        res = subprocess.run(
            ["git", "-C", str(repo), *args],
            check=True,
            capture_output=True,
            text=True,
        )
        return res.stdout.strip()

    _git("init", "-q")
    _git("config", "user.name", "Test")
    _git("config", "user.email", "test@example.com")
    _git("add", ".")
    _git("commit", "-q", "-m", "initial")
    commit1 = _git("rev-parse", "HEAD")

    receipts_dir = repo / "docs" / "evidence" / "receipts"
    receipts_dir.mkdir(parents=True)
    (receipts_dir / "rcpt_pass.json").write_text(
        json.dumps(
            {
                "receipt_id": "rcpt_pass",
                "outcome": "pass",
                "evidence_tier": "gateway_api_integration",
                "git_commit": commit1,
                "executed_utc": "2026-12-28T00:00:00Z",
                "modules": ["jaeger-gateway"],
                "requirement_ids": ["R-1", "R-2"],
            }
        ),
        encoding="utf-8",
    )
    (receipts_dir / "rcpt_partial_r1.json").write_text(
        json.dumps(
            {
                "receipt_id": "rcpt_partial_r1",
                "outcome": "partial",
                "evidence_tier": "conversational_model_execution",
                "git_commit": commit1,
                "executed_utc": "2026-12-28T01:00:00Z",
                "modules": ["jaeger-gateway"],
                "requirement_ids": ["R-1"],
                "remaining_limitations": ["Only R-1 skill exclusion failed."],
            }
        ),
        encoding="utf-8",
    )

    reg_path = repo / "docs" / "requirements" / "master_registry.json"
    reg_path.parent.mkdir(parents=True)
    reg_path.write_text(
        json.dumps(
            {
                "schema": "jaeger-master-requirements/v1",
                "status_source": "jaeger-status",
                "requirements": [
                    {
                        "id": "R-1",
                        "modules": ["jaeger-gateway"],
                        "test_evidence": ["packages/jaeger-gateway/tests/test_ok.py"],
                    },
                    {
                        "id": "R-2",
                        "modules": ["jaeger-gateway"],
                        "test_evidence": ["packages/jaeger-gateway/tests/test_ok.py"],
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    scorer_path = Path(__file__).resolve().parents[3] / "scripts" / "score_readiness.py"
    spec = importlib.util.spec_from_file_location("score_readiness_vh3", scorer_path)
    assert spec and spec.loader
    scorer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(scorer)

    snapshot = scorer.derive_module_status_snapshot(reg_path, repo_root=repo)
    by_id = {entry["id"]: entry for entry in snapshot}
    assert by_id["R-1"]["health"] == "degraded"
    assert any("rcpt_partial_r1" in r for r in by_id["R-1"].get("reasons", []))
    assert by_id["R-2"]["health"] == "healthy"
    assert "reasons" not in by_id["R-2"]
