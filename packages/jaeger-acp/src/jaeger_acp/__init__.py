"""jaeger-acp: Supervised bidirectional ACP stdio client & spec-conformant ACP v1 agent server."""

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
from .server import JaegerAcpServer
from .server_backend import AcpAgentBackend, GatewayAcpBackend, PromptContext
from .server_store import AcpSessionRecord, AcpSessionStore
from .server_transport import StdioJsonRpcTransport
from .server_types import ACP_PROTOCOL_VERSION, JsonRpcError, PermissionDecision
from .worktree import AcpWorktreeError, AcpWorktreeManager

__all__ = [
    "ACP_PROTOCOL_VERSION",
    "BASE_SUBPROCESS_ENV_KEYS",
    "BUILTIN_ACP_AGENTS",
    "PINNED_CODEX_ACP_PACKAGE",
    "AcpAgentBackend",
    "AcpAgentBridge",
    "AcpAgentSpec",
    "AcpClientError",
    "AcpSession",
    "AcpSessionRecord",
    "AcpSessionStore",
    "AcpWorktreeError",
    "AcpWorktreeManager",
    "GatewayAcpBackend",
    "JaegerAcpServer",
    "JsonRpcError",
    "PermissionDecision",
    "PromptContext",
    "StdioJsonRpcTransport",
    "build_provider_subprocess_env",
    "discover_acp_agents",
    "hydrate_login_path",
    "probe_acp_flag_support",
]
