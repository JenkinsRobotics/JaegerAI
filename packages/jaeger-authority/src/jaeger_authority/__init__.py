"""jaeger-authority: standalone fail-closed PolicyEngine & swappable SandboxPort backends."""

from .canonical import (
    HARDWARE_TOOL_IDS,
    IDENTITY_TOOL_IDS,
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
from . import guardrails, profiles, tirith
from .profiles import (
    list_seatbelt_profiles,
    load_codex_sbpl,
    load_gemini_policy_rules,
    load_gemini_sb,
)
from .destructive import (
    BANNED_STANDING_GRANT_PREFIXES,
    destructive_reason,
    evasion_reason,
    is_banned_standing_grant,
    shell_command_reason,
)
from .safety_floor import catastrophic_reason
from .engine import PolicyEngine
from .guardrails import GuardrailResult
from .privacy import (
    DataSensitivity,
    PrivacyDecision,
    classify_sensitivity,
    evaluate_cloud_egress,
    filter_items_for_egress,
)
from .redact import SENSITIVE_QUERY_PARAMS, redact_object, redact_text
from .inspectors import (
    ActorTrustInspector,
    BoundaryAndSecretsInspector,
    ControlPlaneInspector,
    DestructiveAndEvasionInspector,
    EgressInspector,
    HardwareSafetyInspector,
    PermissionRules,
    PrecedenceAndAutonomyInspector,
    ToolInspector,
)
from .sandbox import (
    ContainerSandbox,
    DisabledProcessSandbox,
    LinuxBwrapSandbox,
    MacOsSeatbeltSandbox,
    UnconfinedSandbox,
    default_os_sandbox,
)

__all__ = [
    "ActorTrustInspector",
    "BANNED_STANDING_GRANT_PREFIXES",
    "BoundaryAndSecretsInspector",
    "ContainerSandbox",
    "ControlPlaneInspector",
    "DataSensitivity",
    "DisabledProcessSandbox",
    "DestructiveAndEvasionInspector",
    "EgressInspector",
    "GuardrailResult",
    "HARDWARE_TOOL_IDS",
    "HardwareSafetyInspector",
    "IDENTITY_TOOL_IDS",
    "LinuxBwrapSandbox",
    "MEMORY_WRITE_TOOL_IDS",
    "MOTORIZED_HARDWARE_TOOL_IDS",
    "MacOsSeatbeltSandbox",
    "OWNER_MANAGEMENT_TOOL_IDS",
    "PRIVILEGED_TOOL_IDS",
    "PermissionRules",
    "PolicyEngine",
    "PrecedenceAndAutonomyInspector",
    "PrivacyDecision",
    "SENSITIVE_QUERY_PARAMS",
    "SHELL_TOOL_IDS",
    "ToolInspector",
    "UnconfinedSandbox",
    "canonical_tool_id",
    "catastrophic_reason",
    "classify_sensitivity",
    "default_os_sandbox",
    "destructive_reason",
    "evaluate_cloud_egress",
    "evasion_reason",
    "filter_items_for_egress",
    "guardrails",
    "is_banned_standing_grant",
    "is_hardware_tool",
    "is_owner_actor",
    "is_untrusted_actor",
    "redact_object",
    "redact_text",
    "shell_command_reason",
    "tirith",
]
