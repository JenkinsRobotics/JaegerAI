"""Derive requirement status from jaeger-status and validate master_registry.json.

Strictly stdlib + ``jaeger-contracts`` only. Requirement maturity, health, and
supporting evidence IDs are always computed from the owning packages' live
``ModuleStatusService`` state rather than hand-set flags.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from jaeger_contracts import HealthState, MaturityLevel, ModuleStatus

from .catalog import find_repo_root
from .service import ModuleStatusService

_HEALTH_SEVERITY_ORDER: dict[HealthState, int] = {
    HealthState.FAILING: 0,
    HealthState.NOT_INSTALLED: 1,
    HealthState.DISABLED: 2,
    HealthState.DEGRADED: 3,
    HealthState.STALE: 4,
    HealthState.UNKNOWN: 5,
    HealthState.HEALTHY: 6,
}

_REQUIRED_ISSUE_FIELDS: tuple[str, ...] = (
    "issue_id",
    "source",
    "title",
    "priority",
    "status",
    "requirement_ids",
    "modules",
)


def _infer_repo_root(
    registry_path: Path,
    service: ModuleStatusService,
    repo_root: Path | None,
) -> Path:
    if repo_root is not None:
        return Path(repo_root).resolve()
    resolved = Path(registry_path).resolve()
    if resolved.parent.name == "requirements" and resolved.parent.parent.name == "docs":
        return resolved.parents[2]
    graph_root = getattr(service.graph, "_repo_root", None)
    if graph_root is not None:
        return Path(graph_root).resolve()
    return find_repo_root()


def _is_external_path(raw_path: str) -> bool:
    text = raw_path.strip()
    return text.startswith("/") or text.startswith("~")


def derive_requirement_status(
    requirement: Mapping[str, Any],
    service: ModuleStatusService,
    *,
    partial_receipts: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Derive computed maturity, health, and evidence_ids for a requirement from ``jaeger-status``.

    Never reads or trusts hand-set ``maturity_impl`` / ``maturity_ops`` fields on
    the requirement; every returned status is derived from the owning ``modules``
    in ``service``.
    """
    req_id = str(requirement.get("id") or "").strip()
    raw_modules = requirement.get("modules") or ()
    modules = [str(m).strip() for m in raw_modules if str(m).strip()]

    if not modules:
        return {
            "id": req_id,
            "modules": [],
            "maturity": MaturityLevel.MISSING.value,
            "health": HealthState.UNKNOWN.value,
            "evidence_ids": [],
            "module_statuses": {},
            "status_source": "jaeger-status",
        }

    statuses: list[ModuleStatus] = [service.status_answer(mod)[0] for mod in modules]
    worst_maturity = min(statuses, key=lambda st: st.maturity.rank).maturity
    worst_health = min(
        statuses,
        key=lambda st: _HEALTH_SEVERITY_ORDER.get(st.health, 99),
    ).health
    evidence_ids = list(
        dict.fromkeys(eid for st in statuses for eid in st.evidence_ids)
    )

    requirement_reasons: list[str] = []
    if partial_receipts:
        if _HEALTH_SEVERITY_ORDER[HealthState.DEGRADED] < _HEALTH_SEVERITY_ORDER.get(worst_health, 99):
            worst_health = HealthState.DEGRADED
        for rcpt in partial_receipts:
            rcpt_id = str(rcpt.get("receipt_id") or rcpt.get("id") or "partial_receipt").strip()
            lims = rcpt.get("remaining_limitations")
            if isinstance(lims, list) and lims:
                detail = "; ".join(str(x).strip() for x in lims if str(x).strip())
                requirement_reasons.append(f"partial receipt {rcpt_id}: {detail}")
            else:
                requirement_reasons.append(f"partial receipt {rcpt_id} reported partial outcome")

    result: dict[str, Any] = {
        "id": req_id,
        "modules": modules,
        "maturity": worst_maturity.value,
        "health": worst_health.value,
        "evidence_ids": evidence_ids,
        "module_statuses": {
            st.module: {
                "maturity": st.maturity.value,
                "health": st.health.value,
                "evidence_ids": list(st.evidence_ids),
                "reasons": list(st.reasons),
            }
            for st in statuses
        },
        "status_source": "jaeger-status",
    }
    if requirement_reasons:
        result["reasons"] = requirement_reasons
    return result




def apply_requirement_partial_receipts(
    entries: Sequence[dict[str, Any]],
    requirement_partial_receipts: Mapping[str, Sequence[Mapping[str, Any]]] | None,
) -> list[dict[str, Any]]:
    """Attach partial receipts only to the requirement IDs they name (VH-3)."""
    partials = requirement_partial_receipts or {}
    out: list[dict[str, Any]] = []
    for entry in entries:
        req_id = str(entry.get("id") or "").strip()
        req_partials = partials.get(req_id, ())
        if not req_partials:
            out.append(entry)
            continue
        updated = dict(entry)
        try:
            cur_health = HealthState(str(updated.get("health") or "unknown"))
        except ValueError:
            cur_health = HealthState.UNKNOWN
        if _HEALTH_SEVERITY_ORDER[HealthState.DEGRADED] < _HEALTH_SEVERITY_ORDER.get(cur_health, 99):
            updated["health"] = HealthState.DEGRADED.value
        reasons = list(updated.get("reasons") or [])
        for rcpt in req_partials:
            rcpt_id = str(rcpt.get("receipt_id") or rcpt.get("id") or "partial_receipt").strip()
            lims = rcpt.get("remaining_limitations")
            if isinstance(lims, list) and lims:
                detail = "; ".join(str(x).strip() for x in lims if str(x).strip())
                reasons.append(f"partial receipt {rcpt_id}: {detail}")
            else:
                reasons.append(f"partial receipt {rcpt_id} reported partial outcome")
        updated["reasons"] = reasons
        out.append(updated)
    return out


def sync_master_registry(
    registry_path: Path,
    service: ModuleStatusService,
    *,
    repo_root: Path | None = None,
    requirement_partial_receipts: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
) -> list[dict[str, Any]]:
    """Validate ``master_registry.json`` and derive status for every requirement from ``jaeger-status``.

    Validates:
    - Every requirement declares a non-empty ``modules`` list whose entries exist in
      ``service.graph.module_names()``.
    - Every in-repo relative path in ``test_evidence`` exists on disk under ``repo_root``.
    - Every entry in ``linked_issues`` (if present) references valid requirement IDs and
      valid module names in ``service.graph``.
    """
    path = Path(registry_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    requirements = data.get("requirements")
    if not isinstance(requirements, list) or not requirements:
        raise ValueError("Registry must contain a non-empty 'requirements' list")

    root = _infer_repo_root(path, service, repo_root)
    valid_modules = set(service.graph.module_names())
    known_req_ids: set[str] = set()
    errors: list[str] = []

    for req in requirements:
        if not isinstance(req, Mapping):
            errors.append("Requirement entry must be an object")
            continue
        rid = str(req.get("id") or "").strip()
        if not rid:
            errors.append("Requirement missing non-empty 'id'")
            continue
        if rid in known_req_ids:
            errors.append(f"Duplicate requirement ID: {rid}")
        known_req_ids.add(rid)

        mods = req.get("modules")
        if not isinstance(mods, list) or not mods:
            errors.append(f"{rid}: missing or empty 'modules' list")
        else:
            for mod in mods:
                mod_name = str(mod).strip()
                if mod_name not in valid_modules:
                    errors.append(f"{rid}: unknown module '{mod_name}' not in ModuleGraph")

        test_evidence = req.get("test_evidence") or []
        if not isinstance(test_evidence, list):
            errors.append(f"{rid}: 'test_evidence' must be a list")
        else:
            for rel in test_evidence:
                rel_str = str(rel).strip()
                if not rel_str or _is_external_path(rel_str):
                    continue
                if not (root / rel_str).exists():
                    errors.append(f"{rid}: missing in-repo test_evidence path '{rel_str}'")

    linked_issues = data.get("linked_issues")
    if linked_issues is not None:
        if not isinstance(linked_issues, list):
            errors.append("'linked_issues' must be a list")
        else:
            seen_issue_ids: set[str] = set()
            for idx, issue in enumerate(linked_issues):
                if not isinstance(issue, Mapping):
                    errors.append(f"linked_issues[{idx}]: entry must be an object")
                    continue
                iid = str(issue.get("issue_id") or "").strip()
                if not iid:
                    errors.append(f"linked_issues[{idx}]: missing non-empty 'issue_id'")
                elif iid in seen_issue_ids:
                    errors.append(f"linked_issues: duplicate issue_id '{iid}'")
                else:
                    seen_issue_ids.add(iid)

                for field in _REQUIRED_ISSUE_FIELDS:
                    if field not in issue:
                        errors.append(f"linked_issues[{iid or idx}]: missing required field '{field}'")

                req_ids = issue.get("requirement_ids")
                if not isinstance(req_ids, list) or not req_ids:
                    errors.append(f"linked_issues[{iid or idx}]: 'requirement_ids' must be a non-empty list")
                else:
                    for rid in req_ids:
                        if str(rid) not in known_req_ids:
                            errors.append(
                                f"linked_issues[{iid or idx}]: unknown requirement_id '{rid}'"
                            )

                issue_mods = issue.get("modules")
                if not isinstance(issue_mods, list) or not issue_mods:
                    errors.append(f"linked_issues[{iid or idx}]: 'modules' must be a non-empty list")
                else:
                    for mod in issue_mods:
                        mod_name = str(mod).strip()
                        if mod_name not in valid_modules:
                            errors.append(
                                f"linked_issues[{iid or idx}]: unknown module '{mod_name}' not in ModuleGraph"
                            )

    if errors:
        raise ValueError(
            "Master registry sync validation failed:\n  - " + "\n  - ".join(errors)
        )

    partials = requirement_partial_receipts or {}
    return [
        derive_requirement_status(
            req,
            service,
            partial_receipts=partials.get(str(req.get("id") or "").strip(), ()),
        )
        for req in requirements
    ]


__all__ = [
    "derive_requirement_status",
    "apply_requirement_partial_receipts",
    "sync_master_registry",
]
