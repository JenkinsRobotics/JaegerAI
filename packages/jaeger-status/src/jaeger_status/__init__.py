"""jaeger-status: module catalog, dependency graph, and evidence-backed status."""

from .catalog import (
    build_module_nodes,
    compute_package_content_hash,
    discover_repo_packages,
    find_repo_root,
    parse_architecture_section8,
    parse_pyproject_jaeger_deps,
)
from .evaluator import compute_all_statuses, compute_module_status
from .graph import ModuleGraph
from .ingestion import StatusEventIngestor
from .ledger import DEFAULT_LEDGER_PATH, EvidenceConflictError, EvidenceLedger, compute_evidence_id
from .registry_sync import derive_requirement_status, sync_master_registry
from .service import (
    DEFAULT_TOOL_MODULE_PREFIXES,
    OWNER_APPROVAL_MODULES,
    ModuleStatusService,
    learning_gaps_to_failure_records,
)

__all__ = [
    "DEFAULT_LEDGER_PATH",
    "DEFAULT_TOOL_MODULE_PREFIXES",
    "EvidenceConflictError",
    "EvidenceLedger",
    "ModuleGraph",
    "ModuleStatusService",
    "OWNER_APPROVAL_MODULES",
    "StatusEventIngestor",
    "build_module_nodes",
    "compute_all_statuses",
    "compute_evidence_id",
    "compute_module_status",
    "compute_package_content_hash",
    "derive_requirement_status",
    "discover_repo_packages",
    "find_repo_root",
    "learning_gaps_to_failure_records",
    "parse_architecture_section8",
    "parse_pyproject_jaeger_deps",
    "sync_master_registry",
]
