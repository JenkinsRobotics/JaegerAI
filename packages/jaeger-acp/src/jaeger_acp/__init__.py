"""jaeger-acp: Agent Client Protocol (ACP) stdio adapter, CLI discovery, worktree isolation & fallback bridge."""

from .bridge import AcpAgentBridge
from .client import AcpClientError, AcpSession
from .registry import BUILTIN_ACP_AGENTS, AcpAgentSpec, discover_acp_agents, hydrate_login_path
from .worktree import AcpWorktreeManager

__all__ = [
    "AcpAgentBridge",
    "AcpAgentSpec",
    "AcpClientError",
    "AcpSession",
    "AcpWorktreeManager",
    "BUILTIN_ACP_AGENTS",
    "discover_acp_agents",
    "hydrate_login_path",
]
