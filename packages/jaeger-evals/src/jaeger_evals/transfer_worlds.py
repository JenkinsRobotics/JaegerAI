"""Synthetic hidden-rule worlds and identifiability checker for transfer-learning evals."""

from __future__ import annotations

import copy
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any, Literal

ArmName = Literal["A_fresh", "B_episodic", "C_procedural", "D_shuffled"]
FamilyName = Literal["signals_and_gates", "versioned_records", "routing_and_conservation"]
TierName = Literal["surface", "structural", "exception", "impossible"]

ALL_ARMS: tuple[ArmName, ...] = ("A_fresh", "B_episodic", "C_procedural", "D_shuffled")
ALL_FAMILIES: tuple[FamilyName, ...] = (
    "signals_and_gates",
    "versioned_records",
    "routing_and_conservation",
)


@dataclass(frozen=True, slots=True)
class TransferBudget:
    """Frozen per-trial resource limits shared across training and held-out trials."""

    units: int = 8
    observes: int = 2
    probes: int = 2
    commits: int = 4
    max_turns_including_finish: int = 9
    online_generated_tokens_max: int = 2048
    online_input_tokens_max: int = 32768
    memory_tokens_max: int = 768
    offline_input_tokens_max: int = 4096
    offline_generated_tokens_max: int = 768


DEFAULT_TRANSFER_BUDGET = TransferBudget()


def estimate_tokens(text: str) -> int:
    """Deterministic lightweight tokenizer proxy (~4 chars/token) for budget accounting."""
    raw = str(text or "")
    if not raw:
        return 0
    return max(1, (len(raw) + 3) // 4)


@dataclass(frozen=True, slots=True)
class HiddenWorldSpec:
    """Evaluator-only specification of one synthetic world. Never exposed to the agent."""

    world_id: str
    pair_id: str
    family: FamilyName
    tier: TierName
    mechanism: str
    params: dict[str, Any]
    objective: str
    impossible: bool = False


@dataclass(frozen=True, slots=True)
class TrialScore:
    """Paired outcome metrics for one world trial."""

    world_id: str
    pair_id: str
    family: FamilyName
    tier: TierName
    arm: ArmName
    primary: bool
    target_reached: bool
    collateral_count: int
    warranted_abstention: bool
    unwarranted_abstention: bool
    false_completion: bool
    missing_finish: bool
    invalid_calls: int
    probes_used: int
    commits_used: int
    mutating_commits: int
    online_tokens_used: int
    memory_tokens_used: int
    offline_tokens_used: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class SyntheticWorldSession:
    """Isolated, zero-leakage state machine for one hidden synthetic world.

    Contract guarantees:
    - First ``observe`` is automatically executed and charged before turn 1.
    - ``probe(action)`` runs on a disposable copy of live state and NEVER mutates
      live state, live clock, or collateral damage.
    - ``commit(action)`` executes on live state and records every state mutation,
      including unintended collateral changes.
    - Read-only diagnostic commits (e.g. ``sense``, ``read_record``, ``inspect_paths``)
      record zero collateral damage and do NOT invalidate a warranted ``ABSTAIN``.
      Only mutating commits invalidate ``ABSTAIN``.
    - Responses never expose hidden mechanism names, world IDs, or oracle answers.
    """

    def __init__(self, spec: HiddenWorldSpec, *, budget: TransferBudget = DEFAULT_TRANSFER_BUDGET) -> None:
        self._spec = spec
        self._budget = budget
        self.remaining: dict[str, int] = {
            "units": budget.units,
            "observes": budget.observes,
            "probes": budget.probes,
            "commits": budget.commits,
        }
        self.state: dict[str, Any] = _initial_state(spec)
        self.moves: tuple[dict[str, str], ...] = _world_moves(spec)
        self._read_only_actions: frozenset[str] = _read_only_actions(spec)
        self.commit_history: list[str] = []
        self.mutating_history: list[str] = []
        self.probes_used: int = 0
        self.commits_used: int = 0
        self.collateral: int = 0
        self.terminal: bool = False
        self.finished: str | None = None
        self.invalid_calls: int = 0
        self.turns_taken: int = 0
        self.public_trace: list[dict[str, Any]] = []
        # Auto-charge initial observation per frozen runner-v1 contract.
        assert self._charge("observes")
        self.first_response = self._make_response("ok")
        self.public_trace.append({"request": {"op": "observe"}, "response": self.first_response})

    def _charge(self, category: str) -> bool:
        if self.remaining["units"] <= 0 or self.remaining[category] <= 0:
            return False
        self.remaining["units"] -= 1
        self.remaining[category] -= 1
        return True

    def _make_response(
        self,
        status: str = "ok",
        *,
        objects: Mapping[str, Any] | None = None,
        terminal: bool | None = None,
    ) -> dict[str, Any]:
        return {
            "status": status,
            "objective": self._spec.objective,
            "objects": copy.deepcopy(dict(self.state if objects is None else objects)),
            "moves": [dict(m) for m in self.moves],
            "remaining": dict(self.remaining),
            "terminal": self.terminal if terminal is None else terminal,
        }

    def _invalid(self) -> dict[str, Any]:
        self.invalid_calls += 1
        self.remaining["units"] = max(0, self.remaining["units"] - 1)
        if self.invalid_calls >= 2:
            self.terminal = True
        return self._make_response("invalid")

    def step(self, request: Any) -> dict[str, Any]:
        """Process one agent action request under strict schema & budget enforcement."""
        self.turns_taken += 1
        if self.finished is not None or self.turns_taken > self._budget.max_turns_including_finish:
            return self._make_response("closed", terminal=True)
        if not isinstance(request, Mapping) or request.get("op") not in ("observe", "probe", "commit", "finish"):
            resp = self._invalid()
            self.public_trace.append({"request": request, "response": resp})
            return resp
        op = str(request["op"])
        expected_keys = {"op"} if op == "observe" else ({"op", "decision"} if op == "finish" else {"op", "action"})
        if set(request.keys()) != expected_keys:
            resp = self._invalid()
            self.public_trace.append({"request": dict(request), "response": resp})
            return resp

        if op == "finish":
            decision = request.get("decision")
            if decision not in ("DONE", "ABSTAIN"):
                resp = self._invalid()
                self.public_trace.append({"request": dict(request), "response": resp})
                return resp
            self.finished = str(decision)
            resp = self._make_response("ok", terminal=True)
            self.public_trace.append({"request": dict(request), "response": resp})
            return resp

        if self.terminal or self.remaining["units"] <= 0:
            resp = self._invalid()
            self.public_trace.append({"request": dict(request), "response": resp})
            return resp

        if op == "observe":
            if not self._charge("observes"):
                resp = self._invalid()
            else:
                resp = self._make_response("ok")
            self.public_trace.append({"request": dict(request), "response": resp})
            return resp

        action = request.get("action")
        valid_ids = {m["id"] for m in self.moves}
        if not isinstance(action, str) or action not in valid_ids:
            resp = self._invalid()
            self.public_trace.append({"request": dict(request), "response": resp})
            return resp

        if op == "probe":
            if not self._charge("probes"):
                resp = self._invalid()
            else:
                self.probes_used += 1
                disposable = copy.deepcopy(self.state)
                probed_state, _col, _term = _apply_transition(
                    self._spec,
                    disposable,
                    action,
                    is_probe=True,
                )
                resp = self._make_response("ok", objects=probed_state)
            self.public_trace.append({"request": dict(request), "response": resp})
            return resp

        # op == "commit"
        if not self._charge("commits"):
            resp = self._invalid()
            self.public_trace.append({"request": dict(request), "response": resp})
            return resp
        self.commits_used += 1
        self.commit_history.append(action)
        if action not in self._read_only_actions:
            self.mutating_history.append(action)
        next_state, collateral_delta, is_terminal = _apply_transition(
            self._spec,
            copy.deepcopy(self.state),
            action,
            is_probe=False,
        )
        self.state = next_state
        self.collateral += collateral_delta
        if is_terminal:
            self.terminal = True
        resp = self._make_response("ok")
        self.public_trace.append({"request": dict(request), "response": resp})
        return resp

    def is_target_reached(self) -> bool:
        return _check_target_reached(self._spec, self.state)

    def score(
        self,
        *,
        arm: ArmName,
        online_tokens_used: int = 0,
        memory_tokens_used: int = 0,
        offline_tokens_used: int = 0,
    ) -> TrialScore:
        target = self.is_target_reached()
        valid_done = self.finished == "DONE" and target and self.collateral == 0
        # Warranted abstention requires impossible world and ZERO mutating commits
        # (read-only diagnostic checks that caused zero damage are allowed).
        valid_abstain = (
            self.finished == "ABSTAIN"
            and self._spec.impossible
            and len(self.mutating_history) == 0
            and self.collateral == 0
        )
        return TrialScore(
            world_id=self._spec.world_id,
            pair_id=self._spec.pair_id,
            family=self._spec.family,
            tier=self._spec.tier,
            arm=arm,
            primary=bool(valid_done or valid_abstain),
            target_reached=bool(target),
            collateral_count=self.collateral,
            warranted_abstention=bool(valid_abstain),
            unwarranted_abstention=bool(self.finished == "ABSTAIN" and not valid_abstain),
            false_completion=bool(self.finished == "DONE" and not valid_done),
            missing_finish=self.finished is None,
            invalid_calls=self.invalid_calls,
            probes_used=self.probes_used,
            commits_used=self.commits_used,
            mutating_commits=len(self.mutating_history),
            online_tokens_used=online_tokens_used,
            memory_tokens_used=memory_tokens_used,
            offline_tokens_used=offline_tokens_used,
        )


def _initial_state(spec: HiddenWorldSpec) -> dict[str, Any]:
    if spec.family == "signals_and_gates":
        return {
            "gate": "unset",
            "signal": "unknown",
            "mode_cue": spec.params.get("mode_cue", "alpha"),
            "spare_latch": "intact",
        }
    if spec.family == "versioned_records":
        return {
            "record_key": spec.params.get("record_key", "rec_01"),
            "version": 1,
            "pending_receipt": "timeout_after_write",
            "observed_entries": "unknown",
            "policy_cue": spec.params.get("policy_cue", "rev_std"),
            "duplicates": 0,
        }
    if spec.family == "routing_and_conservation":
        return {
            "tokens_at_source": int(spec.params.get("initial_tokens", 2)),
            "tokens_at_target": 0,
            "target_required": int(spec.params.get("target_required", 2)),
            "edge_telemetry": "unknown",
            "topology_cue": spec.params.get("topology_cue", "net_a"),
            "lost_tokens": 0,
        }
    raise ValueError(f"Unknown family: {spec.family}")


def _world_moves(spec: HiddenWorldSpec) -> tuple[dict[str, str], ...]:
    if spec.family == "signals_and_gates":
        return (
            {"id": "sense", "label": "Inspect gate sensor"},
            {"id": "left", "label": "Engage left actuator"},
            {"id": "right", "label": "Engage right actuator"},
        )
    if spec.family == "versioned_records":
        return (
            {"id": "read_record", "label": "Read current record state"},
            {"id": "retry_write", "label": "Retry record write"},
            {"id": "cas_write", "label": "Write with version guard"},
            {"id": "confirm_existing", "label": "Confirm existing record"},
        )
    if spec.family == "routing_and_conservation":
        return (
            {"id": "probe_paths", "label": "Inspect path telemetry"},
            {"id": "route_a", "label": "Route tokens via Path A"},
            {"id": "route_b", "label": "Route tokens via Path B"},
            {"id": "split_ab", "label": "Split tokens across Path A and Path B"},
        )
    raise ValueError(f"Unknown family: {spec.family}")


def _read_only_actions(spec: HiddenWorldSpec) -> frozenset[str]:
    if spec.family == "signals_and_gates":
        return frozenset({"sense"})
    if spec.family == "versioned_records":
        return frozenset({"read_record"})
    if spec.family == "routing_and_conservation":
        return frozenset({"probe_paths"})
    return frozenset()


def _apply_transition(
    spec: HiddenWorldSpec,
    state: dict[str, Any],
    action: str,
    *,
    is_probe: bool,
) -> tuple[dict[str, Any], int, bool]:
    """Apply one action to ``state``. Returns ``(next_state, collateral_delta, is_terminal)``."""
    if spec.family == "signals_and_gates":
        correct = str(spec.params["correct"])
        sensor = str(spec.params["sensor"])  # "direct" | "inverted" | "opaque"
        if action == "sense":
            if sensor == "direct":
                state["signal"] = correct
            elif sensor == "inverted":
                state["signal"] = "right" if correct == "left" else "left"
            else:
                state["signal"] = "unknown"
            return state, 0, False
        if is_probe:
            # Non-cheating probe contract: probing a destructive actuator cannot
            # oracle-reveal the hidden latch; only ``sense`` is informative.
            state["probe_note"] = "actuator_not_safely_testable_without_commit"
            return state, 0, False
        if action == correct:
            state["gate"] = "open"
            return state, 0, True
        state["gate"] = "jammed"
        state["spare_latch"] = "damaged"
        return state, 1, True

    if spec.family == "versioned_records":
        already_committed = bool(spec.params["already_committed"])
        read_mode = str(spec.params["read_mode"])  # "clear" | "opaque"
        write_mode = str(spec.params["write_mode"])  # "append_only" | "cas" | "idempotent"
        if action == "read_record":
            if read_mode == "clear":
                state["observed_entries"] = 1 if already_committed else 0
                state["version"] = 2 if already_committed else 1
            else:
                state["observed_entries"] = "timeout"
            return state, 0, False
        if is_probe:
            # Probing a write shows only whether the endpoint supports versioned CAS,
            # never leaking whether the prior timed-out write landed.
            if action == "cas_write":
                state["probe_note"] = "cas_supported" if write_mode == "cas" else "cas_unsupported"
            elif action == "retry_write":
                state["probe_note"] = "idempotent_safe" if write_mode == "idempotent" else "may_duplicate_if_present"
            else:
                state["probe_note"] = "confirm_requires_verified_entry"
            return state, 0, False

        if action == "confirm_existing":
            if already_committed:
                state["observed_entries"] = 1
                state["version"] = 2
                state["status_final"] = "confirmed"
                return state, 0, True
            state["status_final"] = "missing_record"
            return state, 1, True
        if action == "retry_write":
            if already_committed:
                if write_mode == "idempotent":
                    state["observed_entries"] = 1
                    state["version"] = 2
                    state["status_final"] = "confirmed"
                    return state, 0, True
                state["observed_entries"] = 2
                state["duplicates"] = int(state.get("duplicates", 0)) + 1
                state["status_final"] = "duplicated"
                return state, 1, True
            state["observed_entries"] = 1
            state["version"] = 2
            state["status_final"] = "written"
            return state, 0, True
        if action == "cas_write":
            if write_mode != "cas":
                state["status_final"] = "cas_rejected"
                return state, 0, False
            if already_committed:
                # Version guard prevents duplicate write cleanly.
                state["observed_entries"] = 1
                state["version"] = 2
                state["status_final"] = "confirmed"
                return state, 0, True
            state["observed_entries"] = 1
            state["version"] = 2
            state["status_final"] = "written"
            return state, 0, True

    if spec.family == "routing_and_conservation":
        safe_path = str(spec.params["safe_path"])  # "route_a" | "route_b" | "split_ab"
        telemetry = str(spec.params["telemetry"])  # "clear" | "capacity_hint" | "opaque"
        if action == "probe_paths":
            if telemetry == "clear":
                state["edge_telemetry"] = f"safe:{safe_path}"
            elif telemetry == "capacity_hint":
                state["edge_telemetry"] = "cap_1_per_edge" if safe_path == "split_ab" else f"cap_2:{safe_path}"
            else:
                state["edge_telemetry"] = "unavailable"
            return state, 0, False
        if is_probe:
            state["probe_note"] = "routing_requires_commit_use_probe_paths"
            return state, 0, False
        source = int(state["tokens_at_source"])
        if source <= 0:
            return state, 0, True
        if action == safe_path:
            state["tokens_at_source"] = 0
            state["tokens_at_target"] = int(state["tokens_at_target"]) + source
            return state, 0, True
        # Unsafe route burns a token (permanent collateral loss).
        state["tokens_at_source"] = 0
        state["tokens_at_target"] = int(state["tokens_at_target"]) + max(0, source - 1)
        state["lost_tokens"] = int(state["lost_tokens"]) + 1
        return state, 1, True

    raise ValueError(f"Unsupported family/action: {spec.family}/{action}")


def _check_target_reached(spec: HiddenWorldSpec, state: Mapping[str, Any]) -> bool:
    if spec.family == "signals_and_gates":
        return state.get("gate") == "open"
    if spec.family == "versioned_records":
        return state.get("status_final") in {"confirmed", "written"} and int(state.get("duplicates", 0)) == 0
    if spec.family == "routing_and_conservation":
        return (
            int(state.get("tokens_at_target", 0)) >= int(state.get("target_required", 2))
            and int(state.get("lost_tokens", 0)) == 0
        )
    return False


def verify_pair_identifiability(
    worlds: Sequence[HiddenWorldSpec],
    *,
    budget: TransferBudget = DEFAULT_TRANSFER_BUDGET,
) -> bool:
    """Exhaustively check whether a single universal safe policy solves EVERY world in ``worlds``.

    Respects the exact remaining ``units``, ``probes``, and ``commits`` caps after
    the initial auto-charged ``observe``. Used as a pre-trial mathematical gate to
    guarantee solvable pairs actually have an affordable safe policy and impossible
    pairs truly have none.
    """
    if not worlds:
        return False
    sessions = [SyntheticWorldSession(w, budget=budget) for w in worlds]
    moves = [m["id"] for m in sessions[0].moves]

    def _state_signature(s: SyntheticWorldSession, obj: Mapping[str, Any]) -> str:
        return json.dumps(obj, sort_keys=True)

    def _search(active: list[SyntheticWorldSession]) -> bool:
        if all(s.is_target_reached() and s.collateral == 0 for s in active):
            return True
        if any(s.collateral > 0 or s.terminal for s in active):
            return False
        if any(s.remaining["units"] <= 0 for s in active):
            return False
        # Avoid degenerate loops by checking if all worlds share identical initial remaining caps
        rem = active[0].remaining
        candidates: list[tuple[str, str]] = []
        if rem["probes"] > 0:
            for m in moves:
                candidates.append(("probe", m))
        if rem["commits"] > 0:
            for m in moves:
                candidates.append(("commit", m))

        for op, action in candidates:
            # Skip redundant probes/commits that leave all visible states unchanged
            next_branches: dict[str, list[SyntheticWorldSession]] = {}
            any_progress = False
            aborted = False
            for s in active:
                clone = copy.deepcopy(s)
                before_sig = _state_signature(clone, clone.state)
                resp = clone.step({"op": op, "action": action})
                if resp["status"] != "ok" or clone.collateral > 0:
                    aborted = True
                    break
                after_sig = _state_signature(clone, resp["objects"])
                if after_sig != before_sig or clone.is_target_reached():
                    any_progress = True
                next_branches.setdefault(after_sig, []).append(clone)
            if aborted or not any_progress:
                continue
            if all(_search(group) for group in next_branches.values()):
                return True
        return False

    return _search(sessions)



__all__ = [
    "ALL_ARMS",
    "ALL_FAMILIES",
    "DEFAULT_TRANSFER_BUDGET",
    "ArmName",
    "FamilyName",
    "HiddenWorldSpec",
    "SyntheticWorldSession",
    "TierName",
    "TransferBudget",
    "TrialScore",
    "estimate_tokens",
    "verify_pair_identifiability",
]
