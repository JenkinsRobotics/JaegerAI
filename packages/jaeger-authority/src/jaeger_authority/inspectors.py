"""Composable, fail-closed ToolInspector chain (goose + AutoGPT MIT + ag2 + JaegerAI)."""

from __future__ import annotations

import fnmatch
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping, Protocol, Sequence

from jaeger_contracts import ActionProposal, AutonomyMode, DecisionKind, PolicyVerdict

from .canonical import (
    HARDWARE_TOOL_IDS,
    IDENTITY_TOOL_IDS,
    KNOWN_ACTION_TYPES,
    KNOWN_TIERS,
    MEMORY_WRITE_TOOL_IDS,
    MOTORIZED_HARDWARE_TOOL_IDS,
    OWNER_MANAGEMENT_TOOL_IDS,
    PRIVILEGED_TOOL_IDS,
    SHELL_TOOL_IDS,
    canonical_tool_id,
    is_hardware_tool,
    is_owner_actor,
    is_untrusted_actor,
)
from .destructive import destructive_reason, evasion_reason
from .detectors.suite import ShellDetectorSuite, default_evasion_suite
from .safety_floor import catastrophic_reason
import logging

logger = logging.getLogger(__name__)

_SENSITIVE_HOME_DIRS = (".ssh", ".aws", ".gnupg", ".kube", ".jaeger")
_ALWAYS_DENIED_HOME_DIRS = (".ssh", ".aws", ".gnupg", ".kube")
_READ_TOOL_IDS = frozenset({
    "read_file", "read_many_files", "search_offloaded_output",
    "glob", "search_files", "list_skill_dir", "ocr_file",
})
_JAEGER_DENIED_SEGMENTS = frozenset({
    "secrets", "credentials", "caller_tokens", "config", "control", "audit",
})
_JAEGER_DENIED_SUFFIXES = (".env", ".sqlite3", ".sqlite", ".db", ".key", ".pem")
_JAEGER_DENIED_FILENAMES = frozenset({
    "permissions.json", "remote_access.json", "webui_remote_password",
    "agent-network.json", "droid.json", "mcp.json",
})
_PROTECTED_WORKSPACE_SEGMENTS = (".git/hooks", ".git/config", ".jaeger")
_JAEGER_SAFE_SHELL_SUBDIRS = r"(?:venv|offload|minecraft-server|logs|avatars|runtimes|video-intake|reports|skills|wiki|dossiers|pages|MEMORY\.md|USER\.md|HEARTBEAT\.md)"
_SENSITIVE_SHELL_RE = re.compile(
    rf"(?:~|\$HOME|/Users/[^/\s]+|/home/[^/\s]+)/\.(?:ssh|aws|gnupg|kube|jaeger(?!(?:/{_JAEGER_SAFE_SHELL_SUBDIRS}(?:/|\b))))\b"
    r"|(?:~|\$HOME|/Users/[^/\s]+|/home/[^/\s]+)/\.jaeger/\S*\.\."
    r"|(?:/etc/(?:passwd|shadow|sudoers))"
    r"|(?:\.git/(?:hooks|config)\b)",
    re.IGNORECASE,
)


class ToolInspector(Protocol):
    @property
    def name(self) -> str: ...
    def inspect(self, proposal: ActionProposal) -> PolicyVerdict | None: ...


class ControlPlaneInspector:
    """Enforces emergency GlobalStop, embodiment gate, and structural validity."""

    name = "control_plane"

    def __init__(
        self,
        *,
        global_stop_fn: Callable[[], bool] | None = None,
        embodiment_enabled: bool = False,
    ) -> None:
        self._global_stop_fn = global_stop_fn
        self._embodiment_enabled = bool(embodiment_enabled)

    def inspect(self, proposal: ActionProposal) -> PolicyVerdict | None:
        raw_name = str(proposal.tool_name or "").strip().lower()
        embodiment_tool = (
            raw_name.startswith("mc_")
            or "minecraft" in raw_name
            or is_hardware_tool(raw_name, tier=proposal.tier)
        )
        if not self._embodiment_enabled and embodiment_tool:
            return PolicyVerdict(
                DecisionKind.DENY,
                "Embodiment is disabled until the control-plane release gate passes.",
                "embodiment_gate",
                granted_by="control_plane",
                proposal_id=proposal.proposal_id,
            )
        if self._global_stop_fn is not None and self._global_stop_fn():
            return PolicyVerdict(
                DecisionKind.DENY,
                "Global emergency stop is engaged.",
                "global_stop",
                granted_by="control_plane",
                proposal_id=proposal.proposal_id,
            )
        if not canonical_tool_id(proposal.tool_name):
            return PolicyVerdict(
                DecisionKind.DENY,
                "Missing or invalid tool name.",
                "structure",
                granted_by="fail_closed",
                proposal_id=proposal.proposal_id,
            )
        if proposal.action_type not in KNOWN_ACTION_TYPES:
            return PolicyVerdict(
                DecisionKind.DENY,
                f"Unknown action_type {proposal.action_type!r}.",
                "structure",
                granted_by="fail_closed",
                proposal_id=proposal.proposal_id,
            )
        if proposal.tier not in KNOWN_TIERS:
            return PolicyVerdict(
                DecisionKind.DENY,
                f"Unknown tier {proposal.tier!r}.",
                "structure",
                granted_by="fail_closed",
                proposal_id=proposal.proposal_id,
            )
        return None


class ActorTrustInspector:
    """Enforces JaegerAI actor boundaries (owner-only identity, untrusted blocks)."""

    name = "actor_trust"

    def inspect(self, proposal: ActionProposal) -> PolicyVerdict | None:
        tool = canonical_tool_id(proposal.tool_name)
        actor = proposal.actor

        if is_untrusted_actor(actor):
            if (
                tool in PRIVILEGED_TOOL_IDS
                or is_hardware_tool(tool, tier=proposal.tier)
                or tool in ("write_file", "delete_file")
            ):
                return PolicyVerdict(
                    DecisionKind.DENY,
                    f"Untrusted actor {actor!r} cannot run privileged tool {tool!r}.",
                    self.name,
                    proposal_id=proposal.proposal_id,
                )
            if tool in MEMORY_WRITE_TOOL_IDS:
                return PolicyVerdict(
                    DecisionKind.DENY,
                    f"Outside caller {actor!r} cannot mutate durable memory ({tool!r}).",
                    self.name,
                    proposal_id=proposal.proposal_id,
                )

        if tool in IDENTITY_TOOL_IDS or tool in OWNER_MANAGEMENT_TOOL_IDS:
            if not is_owner_actor(actor):
                return PolicyVerdict(
                    DecisionKind.DENY,
                    f"Tool {tool!r} requires an authenticated owner actor (got {actor!r}).",
                    self.name,
                    proposal_id=proposal.proposal_id,
                )
        return None


class BoundaryAndSecretsInspector:
    """Protects secret stores (~/.ssh, ~/.aws, ~/.jaeger), .git/hooks, and workspace bounds."""

    name = "boundary_and_secrets"

    def __init__(
        self,
        *,
        extra_denied_paths: Sequence[Path] = (),
        allowed_roots: Sequence[Path] = (),
        read_allowed_roots: Sequence[Path] = (),
    ) -> None:
        self._extra_denied = tuple(p.expanduser().resolve(strict=False) for p in extra_denied_paths)
        home = Path.home().resolve(strict=False)
        fs_root = Path(os.path.sep).resolve(strict=False)
        clean_allowed: list[Path] = []
        for p in allowed_roots:
            resolved = p.expanduser().resolve(strict=False)
            if resolved not in {home, fs_root}:
                clean_allowed.append(resolved)
        self._allowed_roots = tuple(clean_allowed)
        clean_read_allowed: list[Path] = []
        for p in read_allowed_roots:
            resolved = p.expanduser().resolve(strict=False)
            if resolved not in {home, fs_root}:
                clean_read_allowed.append(resolved)
        self._read_allowed_roots = tuple(clean_read_allowed)

    def _is_explicitly_readable_artifact(
        self,
        resolved: Path,
        *,
        home: Path,
        tool: str,
        tier: str,
    ) -> bool:
        if not self._read_allowed_roots:
            return False
        if tier != "read_only" and tool not in _READ_TOOL_IDS:
            return False
        for hard_dir in _ALWAYS_DENIED_HOME_DIRS:
            hard_root = (home / hard_dir).resolve(strict=False)
            if resolved == hard_root or hard_root in resolved.parents:
                return False
        if resolved.name in _JAEGER_DENIED_FILENAMES or resolved.suffix.lower() in _JAEGER_DENIED_SUFFIXES:
            return False
        if any(part in _JAEGER_DENIED_SEGMENTS for part in resolved.parts):
            return False
        return any(
            resolved == root or root in resolved.parents
            for root in self._read_allowed_roots
        )

    def inspect(self, proposal: ActionProposal) -> PolicyVerdict | None:
        ws = proposal.workspace.expanduser().resolve(strict=False)
        home = Path.home().resolve(strict=False)
        tool = canonical_tool_id(proposal.tool_name)

        candidates: list[str] = []
        if proposal.target_path:
            candidates.append(proposal.target_path)
        for key in ("path", "file_path", "TargetFile", "target", "dest", "destination"):
            val = proposal.arguments.get(key)
            if val:
                candidates.append(str(val))

        protected_roots = [
            (home / d).resolve(strict=False) for d in _SENSITIVE_HOME_DIRS
        ] + list(self._extra_denied)

        for raw in candidates:
            p = Path(os.path.expanduser(raw))
            if not p.is_absolute():
                p = ws / p
            resolved = p.resolve(strict=False)

            for root in protected_roots:
                if resolved == root or root in resolved.parents:
                    if self._is_explicitly_readable_artifact(
                        resolved, home=home, tool=tool, tier=proposal.tier,
                    ):
                        continue
                    return PolicyVerdict(
                        DecisionKind.DENY,
                        f"Access to protected secret/authority store {root} is denied.",
                        self.name,
                        proposal_id=proposal.proposal_id,
                    )

            if tool in ("write_file", "delete_file"):
                try:
                    rel = str(resolved.relative_to(ws))
                except ValueError:
                    rel = ""
                for seg in _PROTECTED_WORKSPACE_SEGMENTS:
                    if rel == seg or rel.startswith(seg + "/"):
                        return PolicyVerdict(
                            DecisionKind.REQUIRE_APPROVAL,
                            f"Modifying governance path {seg!r} requires fresh owner approval.",
                            self.name,
                            proposal_id=proposal.proposal_id,
                        )
                in_ws = resolved == ws or ws in resolved.parents
                ws_in_tmp = str(ws).startswith(("/tmp/", "/private/tmp/"))
                in_tmp = (not ws_in_tmp) and str(resolved).startswith(("/tmp/", "/private/tmp/"))
                in_allowed = any(
                    resolved == root or root in resolved.parents
                    for root in self._allowed_roots
                )
                owner_full_access = (
                    proposal.autonomy_mode == AutonomyMode.FULL_ACCESS
                    and is_owner_actor(proposal.actor)
                )
                owner_direct_order = (
                    bool(proposal.context.get("direct_owner_order"))
                    and is_owner_actor(proposal.actor)
                    and proposal.autonomy_mode != AutonomyMode.ASK_ON_WRITE
                )
                if not in_ws and not in_tmp and not in_allowed and not owner_full_access and not owner_direct_order:
                    return PolicyVerdict(
                        DecisionKind.REQUIRE_APPROVAL,
                        f"Write target {resolved} escapes workspace {ws}.",
                        self.name,
                        proposal_id=proposal.proposal_id,
                    )

        if tool in SHELL_TOOL_IDS:
            cmd = str(proposal.arguments.get("command") or proposal.arguments.get("cmd") or "")
            if _SENSITIVE_SHELL_RE.search(cmd) or any(
                str(denied) in cmd for denied in self._extra_denied
            ):
                return PolicyVerdict(
                    DecisionKind.DENY,
                    "Shell command references protected secret store or governance path.",
                    self.name,
                    proposal_id=proposal.proposal_id,
                )
        return None


class DestructiveAndEvasionInspector:
    """Non-overridable destructive & shell-evasion gate (runs BEFORE standing grants)."""

    name = "destructive_action"

    def __init__(self, *, detector_suite: ShellDetectorSuite | None = None) -> None:
        self._detector_suite = detector_suite if detector_suite is not None else default_evasion_suite()

    @property
    def detector_suite(self) -> ShellDetectorSuite:
        return self._detector_suite

    def inspect(self, proposal: ActionProposal) -> PolicyVerdict | None:
        tool = canonical_tool_id(proposal.tool_name)
        if tool in SHELL_TOOL_IDS:
            cmd = str(proposal.arguments.get("command") or proposal.arguments.get("cmd") or "")
            ev = evasion_reason(cmd)
            if ev:
                return PolicyVerdict(
                    DecisionKind.DENY,
                    ev,
                    "shell_evasion",
                    proposal_id=proposal.proposal_id,
                )
            det_ctx = {
                **(dict(proposal.context) if proposal.context else {}),
                "workspace": str(proposal.workspace),
            }
            deny_finding = self._detector_suite.first_hit(cmd, context=det_ctx, severity="deny")
            if deny_finding is not None:
                return PolicyVerdict(
                    DecisionKind.DENY,
                    deny_finding.reason,
                    f"shell_evasion:{deny_finding.detector}",
                    proposal_id=proposal.proposal_id,
                )
            cat_early = catastrophic_reason(proposal.tool_name, proposal.arguments)
            if cat_early:
                return PolicyVerdict(
                    DecisionKind.REQUIRE_APPROVAL,
                    f"Hard safety floor requires fresh owner approval: {cat_early}",
                    self.name,
                    proposal_id=proposal.proposal_id,
                )
            # Wire tirith pre-exec Unicode/homoglyph/injection scanner when enabled
            try:
                from . import tirith as _tirith
                if _tirith.enabled():
                    scan = _tirith.scan_command(cmd)
                    if scan.blocked:
                        return PolicyVerdict(
                            DecisionKind.DENY,
                            f"Blocked by tirith scanner: {scan.summary or 'security threat detected'}",
                            "tirith",
                            proposal_id=proposal.proposal_id,
                        )
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)

        cat_reason = catastrophic_reason(proposal.tool_name, proposal.arguments)
        if cat_reason:
            return PolicyVerdict(
                DecisionKind.REQUIRE_APPROVAL,
                f"Hard safety floor requires fresh owner approval: {cat_reason}",
                self.name,
                proposal_id=proposal.proposal_id,
            )

        # In FULL_ACCESS for authenticated owner on non-tainted turns, ordinary dev/file cleanup
        # runs without nagging (OpenMausBot / Rakazo / Codync model); non-FULL modes keep full gating.
        tainted = bool((getattr(proposal, "context", None) or {}).get("tainted"))
        if proposal.autonomy_mode == AutonomyMode.FULL_ACCESS and is_owner_actor(proposal.actor) and not tainted:
            return None

        reason = destructive_reason(proposal.tool_name, proposal.arguments)
        if reason:
            return PolicyVerdict(
                DecisionKind.REQUIRE_APPROVAL,
                f"Destructive or irreversible action requires fresh owner approval: {reason}",
                self.name,
                proposal_id=proposal.proposal_id,
            )
        if tool in SHELL_TOOL_IDS:
            approval_finding = self._detector_suite.first_hit(cmd, context=det_ctx, severity="require_approval")
            if approval_finding is not None:
                return PolicyVerdict(
                    DecisionKind.REQUIRE_APPROVAL,
                    approval_finding.reason,
                    approval_finding.detector,
                    proposal_id=proposal.proposal_id,
                )
        return None


_EGRESS_SHELL_RE = re.compile(
    r"(?:^|[;&|\n]\s*)(?:sudo\s+)?"
    r"(?:curl\b.*(?:-X\s*(?:POST|PUT|PATCH|DELETE)|--data|-d\b|-F\b|-T\b)"
    r"|scp\b|sftp\b|rsync\b.*:|git\s+push\b|npm\s+publish\b|twine\s+upload\b"
    r"|gh\s+(?:pr\s+create|issue\s+create|release\s+create)\b"
    r"|aws\s+s3\s+(?:cp|sync|mv)\b|gsutil\s+(?:cp|rsync|mv)\b|docker\s+push\b)",
    re.IGNORECASE,
)


class EgressInspector:
    """Monotonic outbound-egress inspector (Goose egress_inspector pattern).

    Detects outbound network mutations, file uploads, and package/git pushes so
    callers can enforce explicit approval even inside relaxed workspace modes.
    Never loosens an earlier DENY/REQUIRE_APPROVAL verdict.
    """

    name = "egress"

    def inspect(self, proposal: ActionProposal) -> PolicyVerdict | None:
        tool = canonical_tool_id(proposal.tool_name)
        if tool in SHELL_TOOL_IDS:
            cmd = str(proposal.arguments.get("command") or proposal.arguments.get("cmd") or "")
            if _EGRESS_SHELL_RE.search(cmd):
                return PolicyVerdict(
                    DecisionKind.REQUIRE_APPROVAL,
                    "Outbound network egress or publish command requires explicit approval.",
                    self.name,
                    proposal_id=proposal.proposal_id,
                )
        return None


@dataclass
class PermissionRules:
    """5-tier precedence (AutoGPT MIT Forge) + source-keyed grants (ag2)."""

    agent_deny: tuple[str, ...] = ()
    workspace_deny: tuple[str, ...] = ()
    agent_allow: tuple[str, ...] = ()
    workspace_allow: tuple[str, ...] = ()
    source_grants: set[tuple[str, str]] = field(default_factory=set)

    @classmethod
    def load_from_files(cls, *paths: Path) -> PermissionRules:
        """Merge glob allow/deny rules from JSON files (e.g. ~/.jaeger/permission_rules_glob.json, .jaeger/permissions.json)."""
        import json as _json

        agent_deny: list[str] = []
        workspace_deny: list[str] = []
        agent_allow: list[str] = []
        workspace_allow: list[str] = []
        for raw_p in paths:
            p = Path(raw_p)
            if not p.is_file():
                continue
            try:
                data = _json.loads(p.read_text(encoding="utf-8"))
            except Exception as exc:  # noqa: BLE001
                logger.debug("load_from_files: suppressed %s: %s", type(exc).__name__, exc, exc_info=True)
                continue
            if not isinstance(data, Mapping):
                continue
            for key, dest in (
                ("agent_deny", agent_deny),
                ("deny", agent_deny),
                ("workspace_deny", workspace_deny),
                ("agent_allow", agent_allow),
                ("allow", agent_allow),
                ("workspace_allow", workspace_allow),
            ):
                vals = data.get(key)
                if isinstance(vals, list):
                    for item in vals:
                        s = str(item or "").strip()
                        if s and s not in dest:
                            dest.append(s)
        return cls(
            agent_deny=tuple(agent_deny),
            workspace_deny=tuple(workspace_deny),
            agent_allow=tuple(agent_allow),
            workspace_allow=tuple(workspace_allow),
        )


class HardwareSafetyInspector:
    """Non-overridable hardware safety gate (runs BEFORE FULL_ACCESS).

    - Rejects any non-owner / untrusted / remote peer actor from invoking hardware tools.
    - Prevents AutonomyMode.FULL_ACCESS from silently bypassing human approval for
      motorized physical actuation (mobility bases, animatronic busts, raw hardware acts)
      unless the proposal carries an explicit owner approval stamp.
    """

    name = "hardware_safety"

    def inspect(self, proposal: ActionProposal) -> PolicyVerdict | None:
        tool = canonical_tool_id(proposal.tool_name)
        if not is_hardware_tool(tool, tier=proposal.tier):
            return None
        actor = proposal.actor
        if is_untrusted_actor(actor):
            return PolicyVerdict(
                DecisionKind.DENY,
                f"Actor {actor!r} is not permitted to control physical hardware ({tool!r}).",
                self.name,
                granted_by="hardware_safety",
                proposal_id=proposal.proposal_id,
            )
        # Raw motor/PWM writes are never allowed directly from the LLM layer
        raw_args = proposal.arguments or {}
        if any(k in raw_args for k in ("raw_pwm", "pwm_duty", "direct_motor_write")):
            return PolicyVerdict(
                DecisionKind.DENY,
                f"Direct raw PWM/motor writes are forbidden from {tool!r}; use bounded typed intents.",
                self.name,
                granted_by="hardware_safety",
                proposal_id=proposal.proposal_id,
            )
        # Motorized actuators require explicit owner approval even under FULL_ACCESS.
        # Only trust server-populated proposal.context, never untrusted LLM tool arguments.
        is_motorized = tool in MOTORIZED_HARDWARE_TOOL_IDS or bool(raw_args.get("motorized"))
        owner_approved = bool((getattr(proposal, "context", None) or {}).get("owner_approved"))
        if is_motorized and not owner_approved:
            return PolicyVerdict(
                DecisionKind.REQUIRE_APPROVAL,
                f"Motorized hardware actuation ({tool!r}) requires explicit owner approval.",
                self.name,
                granted_by="hardware_safety",
                proposal_id=proposal.proposal_id,
            )
        return None


class PrecedenceAndAutonomyInspector:
    """Evaluates 5-tier allow/deny rules and sandbox-backed autonomy modes."""

    name = "precedence_and_autonomy"

    def __init__(self, rules: PermissionRules | None = None) -> None:
        self.rules = rules or PermissionRules()

    @staticmethod
    def _matches(patterns: Sequence[str], sig: str) -> bool:
        return any(fnmatch.fnmatch(sig, pat) for pat in patterns)

    def inspect(self, proposal: ActionProposal) -> PolicyVerdict | None:
        tool = canonical_tool_id(proposal.tool_name)
        arg_candidates: list[str] = []
        for key in ("command", "path", "file_path", "TargetFile", "target_file", "filename"):
            val = proposal.arguments.get(key)
            if isinstance(val, str) and val.strip():
                arg_candidates.append(val.strip())
        sigs = [f"{tool}({c})" for c in dict.fromkeys(arg_candidates)] or [f"{tool}()"]

        for sig in sigs:
            if self._matches(self.rules.agent_deny, sig):
                return PolicyVerdict(DecisionKind.DENY, f"Blocked by agent deny rule: {sig}", self.name, proposal_id=proposal.proposal_id)
            if self._matches(self.rules.workspace_deny, sig):
                return PolicyVerdict(DecisionKind.DENY, f"Blocked by workspace deny rule: {sig}", self.name, proposal_id=proposal.proposal_id)

        if all(self._matches(self.rules.agent_allow, sig) for sig in sigs):
            return PolicyVerdict(DecisionKind.ALLOW, "Allowed by agent allow rule.", self.name, proposal_id=proposal.proposal_id)
        if all(self._matches(self.rules.workspace_allow, sig) for sig in sigs):
            return PolicyVerdict(DecisionKind.ALLOW, "Allowed by workspace allow rule.", self.name, proposal_id=proposal.proposal_id)
        if (tool, proposal.tool_source) in self.rules.source_grants:
            return PolicyVerdict(DecisionKind.ALLOW, "Allowed by source-keyed standing grant.", self.name, proposal_id=proposal.proposal_id)

        if proposal.autonomy_mode == AutonomyMode.READ_ONLY:
            if proposal.tier == "read_only" or tool == "read_file":
                return PolicyVerdict(DecisionKind.ALLOW, "Read-only action allowed.", self.name, proposal_id=proposal.proposal_id)
            return PolicyVerdict(DecisionKind.DENY, "Mutating action blocked in READ_ONLY mode.", self.name, proposal_id=proposal.proposal_id)

        if proposal.autonomy_mode == AutonomyMode.WORKSPACE_SANDBOX:
            direct_local_ok = (
                bool((proposal.context or {}).get("direct_owner_order"))
                and is_owner_actor(proposal.actor)
                and proposal.tier in ("read_only", "write_local")
            )
            if (proposal.tier in ("read_only", "write_local") and proposal.sandboxed) or direct_local_ok:
                return PolicyVerdict(
                    DecisionKind.ALLOW,
                    "Auto-approved inside OS workspace sandbox."
                    if proposal.sandboxed
                    else "Auto-approved for direct owner order.",
                    self.name,
                    proposal_id=proposal.proposal_id,
                )
            return PolicyVerdict(
                DecisionKind.REQUIRE_APPROVAL,
                f"Action outside sandboxed local scope (tier={proposal.tier!r}, sandboxed={proposal.sandboxed}) requires approval.",
                self.name,
                proposal_id=proposal.proposal_id,
            )

        if proposal.autonomy_mode == AutonomyMode.AUTO_ACCEPT_EDITS:
            if proposal.tier == "read_only" or (proposal.tier == "write_local" and tool == "write_file"):
                return PolicyVerdict(DecisionKind.ALLOW, "File edit auto-accepted in AUTO_ACCEPT_EDITS mode.", self.name, proposal_id=proposal.proposal_id)
            return PolicyVerdict(DecisionKind.REQUIRE_APPROVAL, "Non-edit action requires approval in AUTO_ACCEPT_EDITS mode.", self.name, proposal_id=proposal.proposal_id)

        if proposal.autonomy_mode == AutonomyMode.ASK_ON_WRITE:
            if proposal.tier == "read_only":
                return PolicyVerdict(DecisionKind.ALLOW, "Read-only action allowed.", self.name, proposal_id=proposal.proposal_id)
            return PolicyVerdict(DecisionKind.REQUIRE_APPROVAL, "Write/exec requires approval in ASK_ON_WRITE mode.", self.name, proposal_id=proposal.proposal_id)

        return PolicyVerdict(DecisionKind.ALLOW, "Authorized.", self.name, proposal_id=proposal.proposal_id)
