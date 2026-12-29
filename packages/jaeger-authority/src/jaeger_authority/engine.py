"""Fail-closed PolicyEngine implementing PolicyPort with hook-rewrite re-evaluation."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from jaeger_contracts import ActionProposal, AutonomyMode, DecisionKind, PolicyVerdict

from .canonical import is_owner_actor
from .detectors.suite import ShellDetectorSuite
from .smart_approval import SmartApprover, SmartVerdict
from .write_gate import WriteGate, WriteGateInspector
from .inspectors import (
    ActorTrustInspector,
    BoundaryAndSecretsInspector,
    ControlPlaneInspector,
    DestructiveAndEvasionInspector,
    HardwareSafetyInspector,
    PermissionRules,
    PrecedenceAndAutonomyInspector,
    ToolInspector,
)

import logging
logger = logging.getLogger(__name__)

HookFn = Callable[[ActionProposal], Mapping[str, Any] | None]


class PolicyEngine:
    """Composable, strictly fail-closed PolicyPort engine."""

    def __init__(
        self,
        *,
        name: str = "jaeger_authority",
        rules: PermissionRules | None = None,
        global_stop_fn: Callable[[], bool] | None = None,
        embodiment_enabled: bool = False,
        extra_denied_paths: Sequence[Path] = (),
        read_allowed_roots: Sequence[Path] = (),
        pre_hook: HookFn | None = None,
        extra_inspectors: Sequence[ToolInspector] = (),
        detector_suite: ShellDetectorSuite | None = None,
        smart_approver: SmartApprover | None = None,
        write_gate: WriteGate | None = None,
    ) -> None:
        self._name = name
        self._control = ControlPlaneInspector(
            global_stop_fn=global_stop_fn,
            embodiment_enabled=embodiment_enabled,
        )
        self._pre_hook = pre_hook
        self._smart_approver = smart_approver
        self._write_gate = write_gate
        gate_inspectors: tuple[ToolInspector, ...] = (
            (WriteGateInspector(write_gate),) if write_gate is not None else ()
        )
        self._safety_inspectors: tuple[ToolInspector, ...] = (
            ActorTrustInspector(),
            HardwareSafetyInspector(),
            BoundaryAndSecretsInspector(
                extra_denied_paths=extra_denied_paths,
                read_allowed_roots=read_allowed_roots,
            ),
            DestructiveAndEvasionInspector(detector_suite=detector_suite),
            *gate_inspectors,
            *extra_inspectors,
        )
        self._precedence = PrecedenceAndAutonomyInspector(rules)

    @property
    def name(self) -> str:
        return self._name

    def evaluate(self, proposal: ActionProposal, *, dry_run: bool = False) -> PolicyVerdict:
        trace: list[dict[str, Any]] = []
        ran: list[str] = []

        def _run_inspector(insp: ToolInspector, prop: ActionProposal) -> PolicyVerdict | None:
            ran.append(insp.name)
            verdict = insp.inspect(prop)
            trace.append({
                "check": insp.name,
                "outcome": "pass" if verdict is None else verdict.decision.value,
                "reason": "" if verdict is None else verdict.reason,
            })
            return verdict

        try:
            # 0. Control plane (GlobalStop, embodiment, structural validity) — NEVER bypassed
            if (v := _run_inspector(self._control, proposal)) is not None:
                return replace(v, inspector_chain=tuple(ran), trace=tuple(trace))

            def _maybe_smart_triage(verdict: PolicyVerdict, prop: ActionProposal) -> PolicyVerdict:
                if self._smart_approver is None or dry_run:
                    return verdict
                if verdict.decision != DecisionKind.REQUIRE_APPROVAL:
                    return verdict
                # Never allow smart_approver to override hard safety floor, shell evasion, or write_gate
                if (
                    verdict.policy_name in {"shell_evasion", "tirith", "write_gate", "control_plane", "hardware_safety"}
                    or verdict.policy_name.startswith("shell_evasion:")
                    or verdict.reason.startswith("Hard safety floor")
                ):
                    return verdict
                res = self._smart_approver.evaluate_proposal(prop, verdict.reason)
                ran.append("smart_approver")
                trace.append({
                    "check": "smart_approver",
                    "outcome": res.verdict.value,
                    "reason": res.reason,
                    "overridden_by_safety_floor": res.overridden_by_safety_floor,
                })
                if res.overridden_by_safety_floor:
                    return replace(verdict, inspector_chain=tuple(ran), trace=tuple(trace))
                if res.verdict == SmartVerdict.APPROVE:
                    return PolicyVerdict(
                        decision=DecisionKind.ALLOW,
                        reason=res.reason,
                        policy_name="smart_approver",
                        granted_by="smart_approver",
                        authorized_arguments=dict(prop.arguments),
                        proposal_id=prop.proposal_id,
                        inspector_chain=tuple(ran),
                        trace=tuple(trace),
                    )
                if res.verdict == SmartVerdict.DENY:
                    return PolicyVerdict(
                        decision=DecisionKind.DENY,
                        reason=res.reason,
                        policy_name="smart_approver",
                        granted_by="smart_approver",
                        proposal_id=prop.proposal_id,
                        inspector_chain=tuple(ran),
                        trace=tuple(trace),
                    )
                return replace(verdict, inspector_chain=tuple(ran), trace=tuple(trace))

            # 1. Core non-overridable safety inspectors (run BEFORE FULL_ACCESS so
            #    destructive/evasion/secret-store invariants can NEVER be silently bypassed)
            for insp in self._safety_inspectors:
                if (v := _run_inspector(insp, proposal)) is not None:
                    v = replace(v, inspector_chain=tuple(ran), trace=tuple(trace))
                    return _maybe_smart_triage(v, proposal)

            # 1a. Explicit glob deny rules ALWAYS win (even in FULL_ACCESS mode)
            if self._precedence.rules.agent_deny or self._precedence.rules.workspace_deny:
                deny_check = self._precedence.inspect(proposal)
                if deny_check is not None and deny_check.decision == DecisionKind.DENY:
                    ran.append(self._precedence.name)
                    trace.append({"check": self._precedence.name, "outcome": "deny", "reason": deny_check.reason})
                    return replace(deny_check, inspector_chain=tuple(ran), trace=tuple(trace))

            # 1b. Authenticated owner FULL_ACCESS bypass (for non-destructive/non-evasion actions)
            if proposal.autonomy_mode == AutonomyMode.FULL_ACCESS and is_owner_actor(proposal.actor):
                trace.append({"check": "owner_full_access", "outcome": "allow", "reason": "Owner full access"})
                return PolicyVerdict(
                    decision=DecisionKind.ALLOW,
                    reason="Authorized by owner FULL_ACCESS mode.",
                    policy_name="owner_full_access",
                    granted_by="owner",
                    authorized_arguments=dict(proposal.arguments),
                    proposal_id=proposal.proposal_id,
                    inspector_chain=tuple(ran) + ("owner_full_access",),
                    trace=tuple(trace),
                )

            # 2. Optional pre-tool hook rewrite (skipped on dry_run; re-judged if modified!)
            current = proposal
            modified = False
            if self._pre_hook is not None and not dry_run:
                rewritten_args = self._pre_hook(current)
                if rewritten_args is not None:
                    modified = True
                    target = rewritten_args.get("path") or rewritten_args.get("TargetFile") or current.target_path
                    current = replace(
                        current,
                        arguments=dict(rewritten_args),
                        target_path=str(target) if target else None,
                    )
                    for insp in self._safety_inspectors:
                        if (v := _run_inspector(insp, current)) is not None:
                            return replace(v, inspector_chain=tuple(ran), trace=tuple(trace))

            # 3. 5-tier precedence & autonomy mode
            v = _run_inspector(self._precedence, current)
            if v is not None:
                if modified and v.decision == DecisionKind.ALLOW:
                    return replace(
                        v,
                        decision=DecisionKind.MODIFY,
                        authorized_arguments=dict(current.arguments),
                        inspector_chain=tuple(ran),
                        trace=tuple(trace),
                    )
                v = replace(
                    v,
                    authorized_arguments=dict(current.arguments) if v.is_authorized else None,
                    inspector_chain=tuple(ran),
                    trace=tuple(trace),
                )
                return _maybe_smart_triage(v, current)

            return PolicyVerdict(
                decision=DecisionKind.MODIFY if modified else DecisionKind.ALLOW,
                reason="Authorized by PolicyEngine.",
                policy_name=self._name,
                authorized_arguments=dict(current.arguments),
                proposal_id=current.proposal_id,
                inspector_chain=tuple(ran),
                trace=tuple(trace),
            )

        except Exception as exc:
            # Strict fail-closed invariant
            logger.debug("evaluate: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
            trace.append({"check": "fail_closed", "outcome": "deny", "reason": str(exc)})
            return PolicyVerdict(
                decision=DecisionKind.DENY,
                reason=f"Policy evaluation error (fail-closed): {exc}",
                policy_name="fail_closed_sentinel",
                granted_by="fail_closed",
                proposal_id=proposal.proposal_id,
                inspector_chain=tuple(ran),
                trace=tuple(trace),
            )
