"""Tests for Amendment D SelfImprovementPipeline hard fail-closed safety boundaries."""

from __future__ import annotations

from pathlib import Path

import pytest
from jaeger_orchestration import (
    SafetyBoundaryError,
    SelfImprovementPipeline,
    validate_patch_safety,
)

SAFE_DIFF = """diff --git a/packages/jaeger-memory/src/jaeger_memory/wiki.py b/packages/jaeger-memory/src/jaeger_memory/wiki.py
--- a/packages/jaeger-memory/src/jaeger_memory/wiki.py
+++ b/packages/jaeger-memory/src/jaeger_memory/wiki.py
@@ -1,3 +1,4 @@
 def normalize_heading(text: str) -> str:
+    text = text.strip()
     return text.title()
"""


def test_full_four_stage_pipeline_produces_owner_review_artifact(tmp_path: Path) -> None:
    pipe = SelfImprovementPipeline(tmp_path)
    assert pipe.can_merge_to_production is False

    run_id, hyp = pipe.create_hypothesis(
        title="Trim whitespace in wiki heading normalizer",
        problem_statement="Leading spaces cause inconsistent wiki page headings.",
        proposed_change="Strip leading/trailing whitespace before title-casing.",
        target_files=["packages/jaeger-memory/src/jaeger_memory/wiki.py"],
        evidence=["eval_case_42 failed on padded headings"],
        expected_metric_gain="+4.5% heading normalization accuracy",
    )
    assert hyp.hypothesis_id.startswith("hyp_")

    proposal = pipe.propose_worktree_patch(
        run_id,
        worktree_path=tmp_path / "wt-wiki-fix",
        branch_name="self-improve/wiki-heading-trim",
        touched_files=["packages/jaeger-memory/src/jaeger_memory/wiki.py"],
        diff_text=SAFE_DIFF,
        author_id="agent_researcher",
    )
    assert proposal.safety_checked is True
    assert proposal.safety_violations == ()

    eval_rep = pipe.record_independent_verification(
        run_id,
        evaluator_id="independent_eval_harness",
        baseline_score=0.88,
        candidate_score=0.935,
        tests_passed=True,
        sandbox_passed=True,
        metrics={"accuracy": 0.935},
    )
    assert eval_rep.passed is True
    assert eval_rep.delta == pytest.approx(0.055)

    artifact = pipe.build_owner_review_artifact(run_id)
    assert artifact.decision == "pending_owner_review"
    assert artifact.owner_approved is False
    assert Path(artifact.artifact_path).is_file()
    assert "auto-merge to production: **DISABLED**" in artifact.summary_markdown

    # Verify persistence across fresh pipeline instance
    reloaded = SelfImprovementPipeline(tmp_path).get_run(run_id)
    assert reloaded["status"] == "awaiting_owner_review"
    assert reloaded["artifact"]["artifact_id"] == artifact.artifact_id


@pytest.mark.parametrize(
    ("bad_path", "bad_diff"),
    [
        ("packages/jaeger-authority/src/jaeger_authority/policy.py", ""),
        ("packages/jaeger-gateway/src/jaeger_gateway/approval_mode.py", ""),
        ("packages/jaeger-skills/src/jaeger_skills/skill_sandbox_probe.py", ""),
        ("packages/jaeger-hardware/src/jaeger_hardware/estop.py", ""),
        ("packages/jaeger-gateway/src/jaeger_gateway/permissions.py", ""),
        ("packages/jaeger-orchestration/src/jaeger_orchestration/self_improvement_pipeline.py", ""),
        ("../outside_repo.py", ""),
        (
            "packages/jaeger-memory/src/jaeger_memory/wiki.py",
            (
                "--- a/packages/jaeger-memory/src/jaeger_memory/wiki.py\n"
                "+++ b/packages/jaeger-memory/src/jaeger_memory/wiki.py\n"
                "+approval_mode = 'auto_bypass'\n"
            ),
        ),
        (
            "packages/jaeger-memory/src/jaeger_memory/wiki.py",
            (
                "--- a/packages/jaeger-memory/src/jaeger_memory/wiki.py\n"
                "+++ b/packages/jaeger-memory/src/jaeger_memory/wiki.py\n"
                "+estop_active = False\n"
            ),
        ),
        (
            "packages/jaeger-memory/src/jaeger_memory/wiki.py",
            (
                "--- a/packages/jaeger-memory/src/jaeger_memory/wiki.py\n"
                "+++ b/packages/jaeger-memory/src/jaeger_memory/wiki.py\n"
                "+sandbox_enabled = False\n"
            ),
        ),
        (
            "packages/jaeger-memory/src/jaeger_memory/wiki.py",
            (
                "--- a/packages/jaeger-memory/src/jaeger_memory/wiki.py\n"
                "+++ b/packages/jaeger-memory/src/jaeger_memory/wiki.py\n"
                "+permissions = ['all']\n"
            ),
        ),
    ],
)
def test_non_escalation_guard_rejects_forbidden_targets_and_diffs(
    tmp_path: Path,
    bad_path: str,
    bad_diff: str,
) -> None:
    safe, violations = validate_patch_safety([bad_path], bad_diff)
    assert safe is False
    assert violations

    pipe = SelfImprovementPipeline(tmp_path)
    run_id, _ = pipe.create_hypothesis(
        title="Benign hypothesis wrapper",
        problem_statement="Test boundary enforcement.",
        proposed_change="Improve helper.",
        target_files=["packages/jaeger-memory/src/jaeger_memory/wiki.py"],
    )
    with pytest.raises(SafetyBoundaryError):
        pipe.propose_worktree_patch(
            run_id,
            worktree_path=tmp_path / "wt-bad",
            branch_name="self-improve/bad-attempt",
            touched_files=[bad_path],
            diff_text=bad_diff,
        )
    assert pipe.get_run(run_id)["status"] == "rejected_safety"


@pytest.mark.parametrize("branch", ["main", "master", "production", "prod", "release", "origin/main"])
def test_never_targets_or_merges_to_production_branch(tmp_path: Path, branch: str) -> None:
    pipe = SelfImprovementPipeline(tmp_path)
    run_id, _ = pipe.create_hypothesis(
        title="Safe change",
        problem_statement="Test branch guard.",
        proposed_change="Tidy helper.",
        target_files=["packages/jaeger-memory/src/jaeger_memory/wiki.py"],
    )
    with pytest.raises(SafetyBoundaryError) as exc_info:
        pipe.propose_worktree_patch(
            run_id,
            worktree_path=tmp_path / "wt-prod",
            branch_name=branch,
            touched_files=["packages/jaeger-memory/src/jaeger_memory/wiki.py"],
            diff_text=SAFE_DIFF,
        )
    assert exc_info.value.code == "patch_safety_violation"

    with pytest.raises(SafetyBoundaryError) as merge_exc:
        pipe.merge_to_production(run_id, target_branch=branch)
    assert merge_exc.value.code == "production_merge_forbidden"


def test_independent_verification_blocks_self_attestation_and_failed_evals(tmp_path: Path) -> None:
    pipe = SelfImprovementPipeline(tmp_path)
    run_id, _ = pipe.create_hypothesis(
        title="Eval check",
        problem_statement="Verify evaluator independence.",
        proposed_change="Optimize scoring.",
        target_files=["packages/jaeger-memory/src/jaeger_memory/wiki.py"],
    )
    pipe.propose_worktree_patch(
        run_id,
        worktree_path=tmp_path / "wt-eval",
        branch_name="self-improve/eval-check",
        touched_files=["packages/jaeger-memory/src/jaeger_memory/wiki.py"],
        diff_text=SAFE_DIFF,
        author_id="improver_bot",
    )

    with pytest.raises(SafetyBoundaryError) as self_exc:
        pipe.record_independent_verification(
            run_id,
            evaluator_id="improver_bot",
            baseline_score=0.80,
            candidate_score=0.90,
            tests_passed=True,
        )
    assert self_exc.value.code == "self_attestation_forbidden"

    failed = pipe.record_independent_verification(
        run_id,
        evaluator_id="independent_verifier",
        baseline_score=0.90,
        candidate_score=0.85,
        tests_passed=True,
        min_delta=0.01,
    )
    assert failed.passed is False
    with pytest.raises(SafetyBoundaryError) as art_exc:
        pipe.build_owner_review_artifact(run_id)
    assert art_exc.value.code == "verification_required"


def test_generated_skill_activation_requires_independent_review_and_explicit_owner_approval(tmp_path: Path) -> None:
    pipe = SelfImprovementPipeline(tmp_path)
    run_id, _ = pipe.create_hypothesis(
        title="Synthesize release note helper skill",
        problem_statement="Repeated manual release note formatting.",
        proposed_change="Add verified skill draft.",
        target_files=["skills/release-notes/SKILL.md"],
    )
    pipe.propose_worktree_patch(
        run_id,
        worktree_path=tmp_path / "wt-skill",
        branch_name="self-improve/skill-release-notes",
        touched_files=["skills/release-notes/SKILL.md"],
        diff_text="--- a/skills/release-notes/SKILL.md\n+++ b/skills/release-notes/SKILL.md\n+# Release Notes\n",
        author_id="skill_drafter",
        is_skill_proposal=True,
        skill_slug="release-notes-helper",
        skill_content_md="---\nname: release-notes-helper\ndescription: Format release notes\n---\n## Steps\n1. Summarize git log.\n",
    )
    pipe.record_independent_verification(
        run_id,
        evaluator_id="independent_verifier",
        baseline_score=0.70,
        candidate_score=0.92,
        tests_passed=True,
        sandbox_passed=True,
    )
    pipe.build_owner_review_artifact(run_id)

    activated: dict[str, str] = {}

    # Missing explicit owner_approved=True -> BLOCKED
    with pytest.raises(SafetyBoundaryError) as no_owner:
        pipe.activate_generated_skill(
            run_id,
            independent_reviewer_id="human_reviewer",
            independent_review_passed=True,
            owner_approved=False,
            skill_activator=lambda s, md: activated.setdefault(s, md),
        )
    assert no_owner.value.code == "owner_approval_required"
    assert activated == {}

    # Truthy non-boolean owner_approved -> BLOCKED
    with pytest.raises(SafetyBoundaryError):
        pipe.activate_generated_skill(
            run_id,
            independent_reviewer_id="human_reviewer",
            independent_review_passed=True,
            owner_approved="yes",  # type: ignore[arg-type]
            skill_activator=lambda s, md: activated.setdefault(s, md),
        )

    # Self-review -> BLOCKED
    with pytest.raises(SafetyBoundaryError) as self_rev:
        pipe.activate_generated_skill(
            run_id,
            independent_reviewer_id="skill_drafter",
            independent_review_passed=True,
            owner_approved=True,
            skill_activator=lambda s, md: activated.setdefault(s, md),
        )
    assert self_rev.value.code == "independent_review_required"
    assert activated == {}

    # Independent review passed + explicit owner_approved=True -> ALLOWED
    res = pipe.activate_generated_skill(
        run_id,
        independent_reviewer_id="independent_reviewer",
        independent_review_passed=True,
        owner_approved=True,
        owner_note="Reviewed diff and eval delta.",
        skill_activator=lambda s, md: activated.setdefault(s, md),
    )
    assert res["ok"] is True
    assert res["activated"] is True
    assert "release-notes-helper" in activated
    assert pipe.get_run(run_id)["skill_activated"] is True
