"""jaeger-gateway: standalone single-fiber Gateway server, runtime, zombie-fenced SSE, WAL store & auth."""

from .auth import AuthDecision, GatewayAuthPolicy
from .compat.hermes import install_legacy_import_aliases as _install_hermes_compat_aliases

_install_hermes_compat_aliases()
from .authorized_tasks import (
    AuthorizedGrantStore,
    AuthorizedSettings,
    AuthorizedTaskEngine,
    FolderGrant,
    TaskAttemptReceipt,
    looks_like_provider_refusal,
)
from .client import JaegerClient, JaegerClientError
from .coordinator import RunCoordinator, RunExecutor
from .module_manager import (
    JMA_DOMAINS,
    CapabilityProvider,
    CapabilityRegistry,
    DomainSpec,
    ModuleManager,
)
from .modules import MODULE_CATALOG, MODULE_PRESETS, ModuleToggleRegistry
from .soak import SoakMonitor
from .store import GatewayStore, RequestConflictError
from .stream import SessionEventHub, StaleWriterError, format_sse


def __getattr__(name: str):
    if name in ("ModularGatewayRuntime", "serve_modular_gateway"):
        from . import runtime as _runtime

        return getattr(_runtime, name)
    if name in ("ACTOR_KEY", "create_gateway_app"):
        from . import server as _server

        return getattr(_server, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

__all__ = [
    "ACTOR_KEY",
    "AuthDecision",
    "AuthorizedGrantStore",
    "AuthorizedSettings",
    "AuthorizedTaskEngine",
    "CapabilityProvider",
    "CapabilityRegistry",
    "DomainSpec",
    "FolderGrant",
    "GatewayAuthPolicy",
    "GatewayStore",
    "JMA_DOMAINS",
    "JaegerClient",
    "JaegerClientError",
    "MODULE_CATALOG",
    "MODULE_PRESETS",
    "ModularGatewayRuntime",
    "ModuleManager",
    "ModuleToggleRegistry",
    "RequestConflictError",
    "RunCoordinator",
    "RunExecutor",
    "SessionEventHub",
    "SoakMonitor",
    "StaleWriterError",
    "TaskAttemptReceipt",
    "create_gateway_app",
    "format_sse",
    "looks_like_provider_refusal",
    "serve_modular_gateway",
]
