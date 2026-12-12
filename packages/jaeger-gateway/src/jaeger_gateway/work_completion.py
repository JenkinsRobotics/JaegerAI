"""Deterministic result checks on explicit workspace deliverables."""

from pathlib import Path

from jaeger_contracts.completion import normalize_completion
from jaeger_tools.workspace_receipts import (
    ContentMismatch,
    check_file,
)


def verify_workspace_completion(workspace, value):
    try:
        spec = normalize_completion(value)
    except ValueError as exc:
        return {"status": "failed", "error": str(exc)}
    verified = []
    for name in spec["artifacts"]:
        try:
            verified.append(check_file(Path(workspace).resolve(), name, [c for c in spec.get("checks", []) if c["path"] == name]))
        except ContentMismatch as exc:
            return {"status": "failed", "error": str(exc)}
        except (OSError, ValueError):
            return {"status": "failed", "error": f"Expected artifact is missing, unreadable, or invalid: {name}"}
    return {"status": "verified", "kind": "workspace_files", "artifacts": verified}
