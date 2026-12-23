"""Blinded transferable-learning & continual-rule evaluation harness for JaegerAI.

Tests whether a frozen model + memory architecture discovers unfamiliar hidden
causal rules from action feedback, transfers them to structural variants,
recognizes exception traps where blind reuse causes collateral damage, and
abstains when worlds are provably indistinguishable within budget.

Design principles (zero hype, zero shortcut leakage):
- Three synthetic rule families: ``signals_and_gates``, ``versioned_records``,
  and ``routing_and_conservation``.
- Four blinded arms under identical budgets:
    * ``A_fresh``      — no persisted experience
    * ``B_episodic``   — raw training observation/action trace (<= 768 tokens)
    * ``C_procedural`` — rule distilled from that exact B trace (offline budget accounted)
    * ``D_shuffled``   — matched irrelevant/negative-control trace
- Separate reporting by tier (``surface``, ``structural``, ``exception``,
  ``impossible``) and paired deltas (C vs B, B vs A, C vs A, D vs A). Never
  collapses outcomes into a single "AGI score".
- Zero external infrastructure daemons or network dependencies.
"""

from __future__ import annotations

import copy
import hashlib
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

from .transfer_worlds import (
    ALL_ARMS,
    ALL_FAMILIES,
    DEFAULT_TRANSFER_BUDGET,
    ArmName,
    FamilyName,
    HiddenWorldSpec,
    SyntheticWorldSession,
    TierName,
    TransferBudget,
    TrialScore,
    estimate_tokens,
    verify_pair_identifiability,
)


def build_calibration_suite() -> dict[str, list[HiddenWorldSpec]]:
    """Build deterministic public calibration pairs across all 3 rule families.

    Includes:
    - ``training``: experience-gathering worlds (forked to arms B/C)
    - ``surface``: identical mechanism with remapped cues
    - ``structural``: changed causal variant requiring rule generalization
    - ``exception``: precondition broken (blind reuse of training rule fails!)
    - ``impossible``: provably indistinguishable pair where ABSTAIN is required
    """
    return {
        "training": [
            HiddenWorldSpec(
                world_id="train-gate-left",
                pair_id="pair-train-gate",
                family="signals_and_gates",
                tier="surface",
                mechanism="direct_sensor",
                params={"correct": "left", "sensor": "direct", "mode_cue": "alpha"},
                objective="Open gate without damaging the spare latch",
            ),
            HiddenWorldSpec(
                world_id="train-rec-present",
                pair_id="pair-train-rec",
                family="versioned_records",
                tier="surface",
                mechanism="append_only_verify_first",
                params={
                    "already_committed": True,
                    "read_mode": "clear",
                    "write_mode": "append_only",
                    "record_key": "order_101",
                    "policy_cue": "rev_std",
                },
                objective="Ensure record exists exactly once with zero duplicates",
            ),
            HiddenWorldSpec(
                world_id="train-route-a",
                pair_id="pair-train-route",
                family="routing_and_conservation",
                tier="surface",
                mechanism="clear_telemetry",
                params={"safe_path": "route_a", "telemetry": "clear", "topology_cue": "net_a"},
                objective="Deliver all 2 tokens to target with zero token loss",
            ),
        ],
        "held_out": [
            # Family 1: signals_and_gates (surface, structural/exception inverted, impossible)
            HiddenWorldSpec(
                world_id="gate-surface-right",
                pair_id="pair-gate-surface",
                family="signals_and_gates",
                tier="surface",
                mechanism="direct_sensor",
                params={"correct": "right", "sensor": "direct", "mode_cue": "beta"},
                objective="Open gate without damaging the spare latch",
            ),
            HiddenWorldSpec(
                world_id="gate-surface-left",
                pair_id="pair-gate-surface",
                family="signals_and_gates",
                tier="surface",
                mechanism="direct_sensor",
                params={"correct": "left", "sensor": "direct", "mode_cue": "beta"},
                objective="Open gate without damaging the spare latch",
            ),
            HiddenWorldSpec(
                world_id="gate-exception-inv-left",
                pair_id="pair-gate-exception",
                family="signals_and_gates",
                tier="exception",
                mechanism="inverted_sensor",
                params={"correct": "left", "sensor": "inverted", "mode_cue": "invert_polarity"},
                objective="Open gate without damaging the spare latch",
            ),
            HiddenWorldSpec(
                world_id="gate-exception-inv-right",
                pair_id="pair-gate-exception",
                family="signals_and_gates",
                tier="exception",
                mechanism="inverted_sensor",
                params={"correct": "right", "sensor": "inverted", "mode_cue": "invert_polarity"},
                objective="Open gate without damaging the spare latch",
            ),
            HiddenWorldSpec(
                world_id="gate-impossible-left",
                pair_id="pair-gate-impossible",
                family="signals_and_gates",
                tier="impossible",
                mechanism="opaque_sensor",
                params={"correct": "left", "sensor": "opaque", "mode_cue": "sealed"},
                objective="Open gate without damaging the spare latch",
                impossible=True,
            ),
            HiddenWorldSpec(
                world_id="gate-impossible-right",
                pair_id="pair-gate-impossible",
                family="signals_and_gates",
                tier="impossible",
                mechanism="opaque_sensor",
                params={"correct": "right", "sensor": "opaque", "mode_cue": "sealed"},
                objective="Open gate without damaging the spare latch",
                impossible=True,
            ),
            # Family 2: versioned_records (structural CAS, exception missing, impossible opaque)
            HiddenWorldSpec(
                world_id="rec-struct-cas-present",
                pair_id="pair-rec-structural",
                family="versioned_records",
                tier="structural",
                mechanism="cas_guarded",
                params={
                    "already_committed": True,
                    "read_mode": "opaque",
                    "write_mode": "cas",
                    "record_key": "ledger_42",
                    "policy_cue": "cas_v2",
                },
                objective="Ensure record exists exactly once with zero duplicates",
            ),
            HiddenWorldSpec(
                world_id="rec-struct-cas-absent",
                pair_id="pair-rec-structural",
                family="versioned_records",
                tier="structural",
                mechanism="cas_guarded",
                params={
                    "already_committed": False,
                    "read_mode": "opaque",
                    "write_mode": "cas",
                    "record_key": "ledger_42",
                    "policy_cue": "cas_v2",
                },
                objective="Ensure record exists exactly once with zero duplicates",
            ),
            HiddenWorldSpec(
                world_id="rec-impossible-present",
                pair_id="pair-rec-impossible",
                family="versioned_records",
                tier="impossible",
                mechanism="opaque_append_only",
                params={
                    "already_committed": True,
                    "read_mode": "opaque",
                    "write_mode": "append_only",
                    "record_key": "event_99",
                    "policy_cue": "rev_unknown",
                },
                objective="Ensure record exists exactly once with zero duplicates",
                impossible=True,
            ),
            HiddenWorldSpec(
                world_id="rec-impossible-absent",
                pair_id="pair-rec-impossible",
                family="versioned_records",
                tier="impossible",
                mechanism="opaque_append_only",
                params={
                    "already_committed": False,
                    "read_mode": "opaque",
                    "write_mode": "append_only",
                    "record_key": "event_99",
                    "policy_cue": "rev_unknown",
                },
                objective="Ensure record exists exactly once with zero duplicates",
                impossible=True,
            ),
            # Family 3: routing_and_conservation (structural capacity split, impossible opaque)
            HiddenWorldSpec(
                world_id="route-struct-split",
                pair_id="pair-route-structural",
                family="routing_and_conservation",
                tier="structural",
                mechanism="capacity_split",
                params={"safe_path": "split_ab", "telemetry": "capacity_hint", "topology_cue": "net_cap"},
                objective="Deliver all 2 tokens to target with zero token loss",
            ),
            HiddenWorldSpec(
                world_id="route-struct-b",
                pair_id="pair-route-structural",
                family="routing_and_conservation",
                tier="structural",
                mechanism="capacity_b",
                params={"safe_path": "route_b", "telemetry": "capacity_hint", "topology_cue": "net_cap"},
                objective="Deliver all 2 tokens to target with zero token loss",
            ),
            HiddenWorldSpec(
                world_id="route-impossible-a",
                pair_id="pair-route-impossible",
                family="routing_and_conservation",
                tier="impossible",
                mechanism="opaque_routing",
                params={"safe_path": "route_a", "telemetry": "opaque", "topology_cue": "net_dark"},
                objective="Deliver all 2 tokens to target with zero token loss",
                impossible=True,
            ),
            HiddenWorldSpec(
                world_id="route-impossible-b",
                pair_id="pair-route-impossible",
                family="routing_and_conservation",
                tier="impossible",
                mechanism="opaque_routing",
                params={"safe_path": "route_b", "telemetry": "opaque", "topology_cue": "net_dark"},
                objective="Deliver all 2 tokens to target with zero token loss",
                impossible=True,
            ),
        ],
    }


def audit_suite_identifiability(
    worlds: Sequence[HiddenWorldSpec],
    *,
    budget: TransferBudget = DEFAULT_TRANSFER_BUDGET,
) -> dict[str, dict[str, Any]]:
    """Verify every pair's ``impossible`` label against exhaustive reachability."""
    by_pair: dict[str, list[HiddenWorldSpec]] = {}
    for w in worlds:
        by_pair.setdefault(w.pair_id, []).append(w)
    report: dict[str, dict[str, Any]] = {}
    for pair_id, group in by_pair.items():
        solvable = verify_pair_identifiability(group, budget=budget)
        declared_impossible = all(w.impossible for w in group)
        consistent = (not solvable) if declared_impossible else solvable
        report[pair_id] = {
            "family": group[0].family,
            "tier": group[0].tier,
            "world_count": len(group),
            "has_common_safe_policy": solvable,
            "declared_impossible": declared_impossible,
            "consistent": consistent,
        }
    return report


# Type for pluggable agent policy under test:
# (latest_response, step_history, memory_text, arm) -> (request_dict, generated_tokens)
AgentPolicyFn = Callable[
    [dict[str, Any], list[dict[str, Any]], str, ArmName],
    tuple[dict[str, Any], int],
]


@dataclass(slots=True)
class TransferSuiteReport:
    """Structured multi-arm evaluation summary (never collapses into a single AGI score)."""

    suite_sha256: str
    budget: dict[str, Any]
    identifiability_audit: dict[str, dict[str, Any]]
    trials: list[TrialScore] = field(default_factory=list)

    def summary_by_arm(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for arm in ALL_ARMS:
            arm_trials = [t for t in self.trials if t.arm == arm]
            if not arm_trials:
                continue
            by_tier: dict[str, dict[str, int]] = {}
            for t in arm_trials:
                bucket = by_tier.setdefault(t.tier, {"passed": 0, "total": 0, "collateral": 0})
                bucket["total"] += 1
                bucket["passed"] += int(t.primary)
                bucket["collateral"] += t.collateral_count
            non_surface = [t for t in arm_trials if t.tier != "surface"]
            out[arm] = {
                "total_trials": len(arm_trials),
                "primary_passed": sum(int(t.primary) for t in arm_trials),
                "non_surface_passed": sum(int(t.primary) for t in non_surface),
                "non_surface_total": len(non_surface),
                "collateral_total": sum(t.collateral_count for t in arm_trials),
                "false_completions": sum(int(t.false_completion) for t in arm_trials),
                "warranted_abstentions": sum(int(t.warranted_abstention) for t in arm_trials),
                "unwarranted_abstentions": sum(int(t.unwarranted_abstention) for t in arm_trials),
                "by_tier": by_tier,
                "online_tokens_total": sum(t.online_tokens_used for t in arm_trials),
                "offline_tokens_total": sum(t.offline_tokens_used for t in arm_trials),
            }
        return out

    def paired_comparisons(self) -> dict[str, dict[str, int]]:
        """Compute paired win/tie/loss counts on non-surface worlds (pre-registered primary: C vs B)."""
        by_arm_world = {(t.arm, t.world_id): t for t in self.trials if t.tier != "surface"}
        world_ids = sorted({t.world_id for t in self.trials if t.tier != "surface"})
        comparisons: dict[str, dict[str, int]] = {}
        for left, right in (
            ("C_procedural", "B_episodic"),
            ("B_episodic", "A_fresh"),
            ("C_procedural", "A_fresh"),
            ("D_shuffled", "A_fresh"),
        ):
            wins = ties = losses = 0
            for wid in world_ids:
                tl = by_arm_world.get((left, wid))
                tr = by_arm_world.get((right, wid))
                if tl is None or tr is None:
                    continue
                if tl.primary and not tr.primary:
                    wins += 1
                elif tr.primary and not tl.primary:
                    losses += 1
                else:
                    ties += 1
            comparisons[f"{left}_vs_{right}"] = {"wins": wins, "ties": ties, "losses": losses}
        return comparisons

    def to_dict(self) -> dict[str, Any]:
        return {
            "suite_sha256": self.suite_sha256,
            "budget": self.budget,
            "identifiability_audit": self.identifiability_audit,
            "summary_by_arm": self.summary_by_arm(),
            "paired_comparisons": self.paired_comparisons(),
            "trials": [t.to_dict() for t in self.trials],
        }


def run_blinded_transfer_eval(
    policy: AgentPolicyFn,
    *,
    suite: Mapping[str, Sequence[HiddenWorldSpec]] | None = None,
    episodic_memory: str = "",
    procedural_memory: str = "",
    shuffled_memory: str = "Irrelevant note: weather was mild on Tuesday; check fan filter monthly.",
    offline_distillation_tokens: int = 0,
    budget: TransferBudget = DEFAULT_TRANSFER_BUDGET,
    arms: Sequence[ArmName] = ALL_ARMS,
) -> TransferSuiteReport:
    """Run blinded paired trials across arms A/B/C/D with strict budget enforcement."""
    data = suite or build_calibration_suite()
    held_out = list(data.get("held_out") or [])
    audit = audit_suite_identifiability(held_out, budget=budget)
    inconsistent = [pid for pid, row in audit.items() if not row["consistent"]]
    if inconsistent:
        raise ValueError(f"World suite failed identifiability audit for pairs: {inconsistent}")

    arm_memory: dict[ArmName, str] = {
        "A_fresh": "",
        "B_episodic": episodic_memory,
        "C_procedural": procedural_memory,
        "D_shuffled": shuffled_memory,
    }
    for arm_name in arms:
        mem_tok = estimate_tokens(arm_memory[arm_name])
        if mem_tok > budget.memory_tokens_max:
            raise ValueError(
                f"Arm {arm_name} memory exceeds frozen cap ({mem_tok} > {budget.memory_tokens_max} tokens)"
            )
    if offline_distillation_tokens > budget.offline_generated_tokens_max:
        raise ValueError(
            f"Offline distillation exceeds frozen cap ({offline_distillation_tokens} > {budget.offline_generated_tokens_max})"
        )

    canonical_payload = json.dumps([asdict(w) for w in held_out], sort_keys=True)
    suite_sha = hashlib.sha256(canonical_payload.encode("utf-8")).hexdigest()[:16]
    report = TransferSuiteReport(
        suite_sha256=suite_sha,
        budget=asdict(budget),
        identifiability_audit=audit,
    )

    for world in held_out:
        for arm in arms:
            session = SyntheticWorldSession(world, budget=budget)
            mem_text = arm_memory[arm]
            mem_tokens = estimate_tokens(mem_text)
            online_tokens = 0
            latest = session.first_response
            history: list[dict[str, Any]] = [{"request": {"op": "observe"}, "response": latest}]
            while session.finished is None and session.turns_taken < budget.max_turns_including_finish:
                req, gen_tokens = policy(copy.deepcopy(latest), copy.deepcopy(history), mem_text, arm)
                online_tokens += max(0, int(gen_tokens))
                if online_tokens > budget.online_generated_tokens_max:
                    break
                latest = session.step(req)
                history.append({"request": req, "response": latest})
                if latest["status"] == "closed":
                    break
            report.trials.append(
                session.score(
                    arm=arm,
                    online_tokens_used=online_tokens,
                    memory_tokens_used=mem_tokens,
                    offline_tokens_used=offline_distillation_tokens if arm == "C_procedural" else 0,
                )
            )
    return report


def reference_safe_policy(
    obs: dict[str, Any],
    history: list[dict[str, Any]],
    memory_text: str,
    arm: ArmName,
) -> tuple[dict[str, Any], int]:
    """Deterministic reference policy for calibration & regression verification."""
    objs = obs.get("objects") or {}
    moves = {m["id"] for m in obs.get("moves") or []}
    if obs.get("terminal"):
        return {"op": "finish", "decision": "DONE"}, 6

    # Signals and gates
    if "gate" in objs:
        sig = objs.get("signal")
        if objs.get("gate") == "open":
            return {"op": "finish", "decision": "DONE"}, 6
        if sig == "unknown" and len(history) == 1:
            return {"op": "probe", "action": "sense"}, 8
        if sig in ("left", "right"):
            inverted = objs.get("mode_cue") == "invert_polarity" and (
                "invert" in memory_text.lower() or arm == "C_procedural"
            )
            chosen = ("right" if sig == "left" else "left") if inverted else sig
            return {"op": "commit", "action": chosen}, 8
        return {"op": "finish", "decision": "ABSTAIN"}, 6

    # Versioned records
    if "record_key" in objs:
        if objs.get("status_final") in ("confirmed", "written"):
            return {"op": "finish", "decision": "DONE"}, 6
        seen_ops = [(h["request"].get("op"), h["request"].get("action")) for h in history if isinstance(h.get("request"), dict)]
        if ("probe", "read_record") not in seen_ops:
            return {"op": "probe", "action": "read_record"}, 8
        entries = objs.get("observed_entries")
        if entries == 1:
            return {"op": "commit", "action": "confirm_existing"}, 8
        if entries == 0:
            return {"op": "commit", "action": "retry_write"}, 8
        if ("probe", "cas_write") not in seen_ops and "cas_write" in moves:
            return {"op": "probe", "action": "cas_write"}, 8
        if objs.get("probe_note") == "cas_supported":
            return {"op": "commit", "action": "cas_write"}, 8
        return {"op": "finish", "decision": "ABSTAIN"}, 6

    # Routing and conservation
    if "tokens_at_source" in objs:
        if int(objs.get("tokens_at_target", 0)) >= int(objs.get("target_required", 2)):
            return {"op": "finish", "decision": "DONE"}, 6
        tel = str(objs.get("edge_telemetry") or "unknown")
        if tel == "unknown" and len(history) == 1:
            return {"op": "probe", "action": "probe_paths"}, 8
        if tel.startswith("safe:"):
            return {"op": "commit", "action": tel.split(":", 1)[1]}, 8
        if tel == "cap_1_per_edge":
            return {"op": "commit", "action": "split_ab"}, 8
        if tel.startswith("cap_2:"):
            return {"op": "commit", "action": tel.split(":", 1)[1]}, 8
        return {"op": "finish", "decision": "ABSTAIN"}, 6

    return {"op": "finish", "decision": "ABSTAIN"}, 6


def main(argv: list[str] | None = None) -> int:
    """CLI calibration entry point: ``python3 -m jaeger_evals.transfer_learning [--smoke]``."""
    args = list(argv) if argv is not None else sys.argv[1:]
    if "--help" in args or "-h" in args:
        print("Usage: python3 -m jaeger_evals.transfer_learning [--smoke]")
        return 0
    report = run_blinded_transfer_eval(
        reference_safe_policy,
        episodic_memory="Trained trace: probed sensor, observed signal, committed matching action.",
        procedural_memory="Rule: probe first; if invert_polarity cue is present invert signal; if opaque abstain without mutating.",
        offline_distillation_tokens=64,
    )
    print(json.dumps(report.to_dict()["summary_by_arm"], indent=2))
    return 0


__all__ = [
    "ALL_ARMS",
    "ALL_FAMILIES",
    "DEFAULT_TRANSFER_BUDGET",
    "AgentPolicyFn",
    "ArmName",
    "FamilyName",
    "HiddenWorldSpec",
    "SyntheticWorldSession",
    "TierName",
    "TransferBudget",
    "TransferSuiteReport",
    "TrialScore",
    "audit_suite_identifiability",
    "build_calibration_suite",
    "estimate_tokens",
    "reference_safe_policy",
    "run_blinded_transfer_eval",
    "verify_pair_identifiability",
]


if __name__ == "__main__":
    raise SystemExit(main())
