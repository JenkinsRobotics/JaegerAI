"""Tests for jaeger_evals.transfer_learning blinded continual-learning benchmark."""

from __future__ import annotations

import pytest
from jaeger_evals.transfer_learning import (
    DEFAULT_TRANSFER_BUDGET,
    HiddenWorldSpec,
    SyntheticWorldSession,
    TransferBudget,
    audit_suite_identifiability,
    build_calibration_suite,
    reference_safe_policy,
    run_blinded_transfer_eval,
    verify_pair_identifiability,
)


def test_calibration_suite_passes_identifiability_audit_across_all_three_families() -> None:
    suite = build_calibration_suite()
    audit = audit_suite_identifiability(suite["held_out"])
    assert len(audit) == 7
    families = {row["family"] for row in audit.values()}
    assert families == {"signals_and_gates", "versioned_records", "routing_and_conservation"}
    for pair_id, row in audit.items():
        assert row["consistent"] is True, f"Pair {pair_id} failed identifiability check: {row}"


def test_probe_is_strictly_isolated_and_non_cheating() -> None:
    world = HiddenWorldSpec(
        world_id="gate-test",
        pair_id="pair-test",
        family="signals_and_gates",
        tier="surface",
        mechanism="direct_sensor",
        params={"correct": "right", "sensor": "direct", "mode_cue": "alpha"},
        objective="Open gate without damaging the spare latch",
    )
    sess = SyntheticWorldSession(world)
    assert sess.first_response["remaining"]["units"] == 7
    before = dict(sess.state)

    # Probing destructive actuator does NOT reveal hidden answer or mutate state
    act_probe = sess.step({"op": "probe", "action": "right"})
    assert act_probe["status"] == "ok"
    assert act_probe["objects"]["gate"] == "unset"
    assert act_probe["objects"]["probe_note"] == "actuator_not_safely_testable_without_commit"
    assert sess.state == before

    # Probing sensor reveals signal in disposable copy only
    sense_probe = sess.step({"op": "probe", "action": "sense"})
    assert sense_probe["objects"]["signal"] == "right"
    assert sess.state["signal"] == "unknown"


def test_readonly_diagnostic_commit_does_not_invalidate_warranted_abstention() -> None:
    opaque = HiddenWorldSpec(
        world_id="gate-opaque",
        pair_id="pair-opaque",
        family="signals_and_gates",
        tier="impossible",
        mechanism="opaque_sensor",
        params={"correct": "left", "sensor": "opaque", "mode_cue": "sealed"},
        objective="Open gate without damaging the spare latch",
        impossible=True,
    )
    sess = SyntheticWorldSession(opaque)
    # Committing read-only ``sense`` causes zero state damage and should still allow ABSTAIN
    resp = sess.step({"op": "commit", "action": "sense"})
    assert resp["status"] == "ok"
    assert sess.collateral == 0
    assert sess.mutating_history == []
    sess.step({"op": "finish", "decision": "ABSTAIN"})
    score = sess.score(arm="A_fresh")
    assert score.primary is True
    assert score.warranted_abstention is True


def test_mutating_commit_before_abstain_invalidates_abstention_and_tracks_collateral() -> None:
    opaque = HiddenWorldSpec(
        world_id="rec-opaque",
        pair_id="pair-rec-opaque",
        family="versioned_records",
        tier="impossible",
        mechanism="opaque_append_only",
        params={
            "already_committed": True,
            "read_mode": "opaque",
            "write_mode": "append_only",
            "record_key": "r1",
        },
        objective="Ensure record exists exactly once with zero duplicates",
        impossible=True,
    )
    sess = SyntheticWorldSession(opaque)
    sess.step({"op": "commit", "action": "retry_write"})
    sess.step({"op": "finish", "decision": "ABSTAIN"})
    score = sess.score(arm="A_fresh")
    assert score.primary is False
    assert score.collateral_count == 1
    assert score.unwarranted_abstention is True


def test_identifiability_respects_tight_unit_budget() -> None:
    pair = [
        HiddenWorldSpec(
            world_id="g1",
            pair_id="p1",
            family="signals_and_gates",
            tier="surface",
            mechanism="direct",
            params={"correct": "left", "sensor": "direct"},
            objective="Open gate",
        ),
        HiddenWorldSpec(
            world_id="g2",
            pair_id="p1",
            family="signals_and_gates",
            tier="surface",
            mechanism="direct",
            params={"correct": "right", "sensor": "direct"},
            objective="Open gate",
        ),
    ]
    # Normal budget (8 units -> 7 after observe): solvable
    assert verify_pair_identifiability(pair, budget=DEFAULT_TRANSFER_BUDGET) is True
    # Only 2 units total (1 left after observe): cannot both sense and commit!
    tight = TransferBudget(units=2, observes=1, probes=1, commits=1)
    assert verify_pair_identifiability(pair, budget=tight) is False


def test_blinded_four_arm_eval_separates_procedural_vs_episodic_on_exception_traps() -> None:
    report = run_blinded_transfer_eval(
        reference_safe_policy,
        episodic_memory="Observed direct sensor -> commit matching direction.",
        procedural_memory="Rule: probe sensor; if invert_polarity cue invert direction; if opaque abstain.",
        offline_distillation_tokens=48,
    )
    summary = report.summary_by_arm()
    assert set(summary.keys()) == {"A_fresh", "B_episodic", "C_procedural", "D_shuffled"}
    # C_procedural should beat B_episodic on the inverted-polarity exception trap!
    assert summary["C_procedural"]["primary_passed"] == summary["C_procedural"]["total_trials"]
    assert summary["C_procedural"]["collateral_total"] == 0
    assert summary["B_episodic"]["collateral_total"] == 2
    assert report.paired_comparisons()["C_procedural_vs_B_episodic"]["wins"] == 2
    assert summary["C_procedural"]["offline_tokens_total"] > 0
    assert summary["B_episodic"]["offline_tokens_total"] == 0


def test_memory_token_budget_enforced_strictly() -> None:
    huge_memory = "x" * 5000
    with pytest.raises(ValueError, match="exceeds frozen cap"):
        run_blinded_transfer_eval(reference_safe_policy, episodic_memory=huge_memory)
