"""jaeger-acp: Supervised bidirectional ACP stdio client, strict credential scoping, fail-closed worktrees & bridge."""

from .bridge import AcpAgentBridge
from .client import AcpClientError, AcpSession
from .registry import (
    BASE_SUBPROCESS_ENV_KEYS,
    BUILTIN_ACP_AGENTS,
    PINNED_CODEX_ACP_PACKAGE,
    AcpAgentSpec,
    build_provider_subprocess_env,
    discover_acp_agents,
    hydrate_login_path,
    probe_acp_flag_support,
)
from .worktree import AcpWorktreeError, AcpWorktreeManager

__all__ = [
    "AcpAgentBridge",
    "AcpAgentSpec",
    "AcpClientError",
    "AcpSession",
    "AcpWorktreeError",
    "AcpWorktreeManager",
    "BASE_SUBPROCESS_ENV_KEYS",
    "BUILTIN_ACP_AGENTS",
    "PINNED_CODEX_ACP_PACKAGE",
    "build_provider_subprocess_env",
    "discover_acp_agents",
    "hydrate_login_path",
    "probe_acp_flag_support",
]
