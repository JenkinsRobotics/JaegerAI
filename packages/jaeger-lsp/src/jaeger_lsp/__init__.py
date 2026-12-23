"""jaeger-lsp — Persistent 80ms-grace LSP diagnostics and fail-closed in-process syntax gates."""

from .client import PersistentLSPClient, path_to_uri
from .diagnostics import Diagnostic, DiagnosticReport, check_file_diagnostics
from .manager import (
    WRITE_BUDGET_S,
    DeferredNote,
    EditCheckOutcome,
    LSPManager,
    ServerSpec,
    bind_lsp_owner,
    current_lsp_owner,
    discover_default_servers,
    get_lsp_manager,
    shutdown_lsp_manager,
)
from .protocol import (
    LSPProtocolError,
    LSPRequestError,
    build_line_shift,
    diagnostic_key,
    diff_introduced_diagnostics,
    encode_message,
    read_message,
)
from .syntax_gates import SyntaxDiagnostic, check_syntax_file, check_syntax_text

__all__ = [
    "WRITE_BUDGET_S",
    "DeferredNote",
    "Diagnostic",
    "DiagnosticReport",
    "EditCheckOutcome",
    "LSPManager",
    "LSPProtocolError",
    "LSPRequestError",
    "PersistentLSPClient",
    "ServerSpec",
    "SyntaxDiagnostic",
    "bind_lsp_owner",
    "build_line_shift",
    "check_file_diagnostics",
    "check_syntax_file",
    "check_syntax_text",
    "current_lsp_owner",
    "diagnostic_key",
    "diff_introduced_diagnostics",
    "discover_default_servers",
    "encode_message",
    "get_lsp_manager",
    "path_to_uri",
    "read_message",
    "shutdown_lsp_manager",
]
