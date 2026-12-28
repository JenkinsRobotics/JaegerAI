#!/usr/bin/env python3
"""Reproducible objective readiness scorer & reconciler for JaegerAI.

Reads ``docs/requirements/master_registry.json``, enforces strict 7-level
evidence-tier anti-inflation rules (requiring on-disk SHA-256-verified
structured JSON receipts under ``docs/evidence/receipts/*.json`` whose declared
``evidence_tier`` qualifies for the claimed maturity level and track), computes
exact weighted Implementation and Operational Readiness scores by Category
(A-E + M) and Qualification Track, and optionally updates
``docs/vision-recovery/DASHBOARD.md``.
"""

from __future__ import annotations

import argparse
import json
import tempfile
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = Path(__file__).resolve().parent
_REPO_ROOT_FOR_IMPORTS = _SCRIPTS_DIR.parent
for _pkg_src in sorted((_REPO_ROOT_FOR_IMPORTS / "packages").glob("jaeger-*/src")):
    _pkg_src_str = str(_pkg_src)
    if _pkg_src_str not in sys.path:
        sys.path.insert(0, _pkg_src_str)
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from readiness_receipts import (  # noqa: E402
    EVIDENCE_TIER_MAX_OPS,
    EVIDENCE_TIER_ORDER,
    EVIDENCE_TIER_RANK,
    REPO_ROOT,
    VALID_OWNER_ACCEPTANCE,
    load_and_validate_receipt_file,
    validate_requirement_receipts,
)

LADDER: dict[str, int] = {
    "missing": 0,
    "designed": 15,
    "implemented": 40,
    "unit_tested": 55,
    "integration_tested": 70,
    "live_verified": 85,
    "sustained_proven": 100,
}

REQUIRED_FIELDS = (
    "id",
    "requirement",
    "source",
    "category",
    "initiative",
    "qualification_track",
    "priority",
    "weight",
    "dependencies",
    "workstream",
    "implementation_status",
    "integration_status",
    "maturity_impl",
    "maturity_ops",
    "test_evidence",
    "runtime_verification",
    "verification_receipts",
    "owner_acceptance",
    "remaining_blockers",
)

CATEGORY_NAMES = {
    "A": "Core AI Agent & Engineering",
    "B": "Complete Hermes Replacement",
    "C": "Personal Assistant & Life Automation",
    "D": "Autonomous Intelligence & Self-Improvement",
    "E": "Physical Droid, Perception & Personality",
    "M": "IGNITION Website, Provenance & Brand",
}

TRACK_NAMES = {
    "software_hermes": "Jaeger Software & Hermes Replacement Readiness",
    "physical_droid": "Physical Droid & Embodiment Readiness",
    "public_distribution": "Public Installation, Brand & Distribution Readiness",
}


def _infer_repo_root(registry_path: Path, repo_root: Path | None) -> Path:
    if repo_root is not None:
        return repo_root.resolve()
    resolved = registry_path.resolve()
    if resolved.parent.name == "requirements" and resolved.parent.parent.name == "docs":
        return resolved.parents[2]
    if (resolved.parent / "docs" / "evidence" / "receipts").exists():
        return resolved.parent
    return REPO_ROOT


def _validate_requirement_item(
    item: dict[str, Any],
    *,
    seen_ids: set[str],
    repo_root: Path,
    receipt_cache: dict[str, tuple[dict[str, Any] | None, list[str]]],
    seen_receipt_ids: dict[str, str],
) -> list[str]:
    errors: list[str] = []
    for field in REQUIRED_FIELDS:
        if field not in item:
            errors.append(f"{item.get('id', '?')}: missing required field '{field}'")

    rid = str(item.get("id") or "")
    if not rid:
        errors.append("Requirement missing non-empty 'id'")
    elif rid in seen_ids:
        errors.append(f"Duplicate requirement ID: {rid}")
    seen_ids.add(rid)

    mi = str(item.get("maturity_impl") or "")
    mo = str(item.get("maturity_ops") or "")
    if mi not in LADDER:
        errors.append(f"{rid}: invalid maturity_impl '{mi}'")
    if mo not in LADDER:
        errors.append(f"{rid}: invalid maturity_ops '{mo}'")
    if mi in LADDER and mo in LADDER and LADDER[mo] > LADDER[mi]:
        errors.append(f"{rid}: maturity_ops ({mo}) cannot exceed maturity_impl ({mi})")

    owner_acc = str(item.get("owner_acceptance") or "")
    if owner_acc not in VALID_OWNER_ACCEPTANCE:
        errors.append(f"{rid}: invalid owner_acceptance '{owner_acc}'")

    if mo in {"live_verified", "sustained_proven"} and not str(item.get("runtime_verification") or "").strip():
        errors.append(f"{rid}: maturity_ops='{mo}' requires non-empty runtime_verification evidence")
    if mi in {"unit_tested", "integration_tested", "live_verified", "sustained_proven"} and not item.get("test_evidence"):
        errors.append(f"{rid}: maturity_impl='{mi}' requires non-empty test_evidence")

    if "verification_receipts" in item:
        errors.extend(
            validate_requirement_receipts(
                item,
                repo_root=repo_root,
                cache=receipt_cache,
                seen_receipt_ids=seen_receipt_ids,
            )
        )
    return errors



def _receipt_artifact_paths(receipt: dict[str, Any]) -> list[str]:
    paths: list[str] = []
    for key in ("paths", "touched_files"):
        value = receipt.get(key)
        if isinstance(value, list):
            paths.extend(str(item) for item in value if str(item).strip())
    refs = receipt.get("artifact_refs")
    if isinstance(refs, list):
        for entry in refs:
            if isinstance(entry, dict) and str(entry.get("path") or "").strip():
                paths.append(str(entry["path"]))
    return paths


def derive_module_status_snapshot(
    registry_path: Path,
    *,
    repo_root: Path | None = None,
) -> list[dict[str, Any]]:
    """Derive module status from committed receipts, using only path-identified packages."""
    from jaeger_status import EvidenceLedger, ModuleGraph, ModuleStatusService, sync_master_registry
    from jaeger_status import StatusEventIngestor

    root = _infer_repo_root(registry_path, repo_root)
    graph = ModuleGraph.from_repo(root, compute_hashes=False)
    registry_data = json.loads(Path(registry_path).read_text(encoding="utf-8"))
    evidence_by_requirement = {
        str(req.get("id") or ""): [str(item) for item in (req.get("test_evidence") or []) if str(item).strip()]
        for req in registry_data.get("requirements") or []
        if isinstance(req, dict)
    }
    with tempfile.TemporaryDirectory(prefix="jaeger-score-status-") as tmpdir:
        ledger = EvidenceLedger(db_path=Path(tmpdir) / "status.sqlite3")
        service = ModuleStatusService(graph=graph, ledger=ledger)
        ingestor = StatusEventIngestor(graph=graph, ledger=ledger, default_producer="score_readiness")
        receipts_dir = root / "docs" / "evidence" / "receipts"
        partial_receipts_by_req: dict[str, list[dict[str, Any]]] = {}
        try:
            for receipt_path in sorted(receipts_dir.glob("*.json")):
                try:
                    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                if not isinstance(receipt, dict):
                    continue
                outcome = str(receipt.get("outcome") or "").strip().lower()
                named_reqs = [
                    str(rid).strip()
                    for rid in (receipt.get("requirement_ids") or [])
                    if str(rid).strip()
                ]
                # VH-3: scope partial receipts to the requirements they name instead of
                # degrading shared modules (e.g. jaeger-gateway) across unrelated requirements.
                if outcome in ("partial", "degraded") and named_reqs:
                    for rid in named_reqs:
                        partial_receipts_by_req.setdefault(rid, []).append(receipt)
                    continue
                # Normal jaeger-status mapping: explicit module fields and artifact paths.
                inserted = ingestor.ingest_receipt_file(receipt_path)
                if inserted:
                    continue
                paths = _receipt_artifact_paths(receipt)
                for rid in named_reqs:
                    paths.extend(evidence_by_requirement.get(rid, []))
                linked_modules = list(graph.modules_for_paths(paths))
                if linked_modules:
                    ingestor.ingest_receipt_file(receipt_path, modules=linked_modules)
            derived = sync_master_registry(registry_path, service, repo_root=root)
            from jaeger_status.registry_sync import apply_requirement_partial_receipts
            return apply_requirement_partial_receipts(derived, partial_receipts_by_req)
        finally:
            ledger.close()


def load_and_validate_registry(path: Path, *, repo_root: Path | None = None) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema") != "jaeger-master-requirements/v1":
        raise ValueError(f"Unsupported registry schema: {data.get('schema')!r}")
    reqs = data.get("requirements")
    if not isinstance(reqs, list) or not reqs:
        raise ValueError("Registry must contain a non-empty requirements list")

    root = _infer_repo_root(path, repo_root)
    seen_ids: set[str] = set()
    receipt_cache: dict[str, tuple[dict[str, Any] | None, list[str]]] = {}
    seen_receipt_ids: dict[str, str] = {}
    errors: list[str] = []

    for item in reqs:
        errors.extend(
            _validate_requirement_item(
                item,
                seen_ids=seen_ids,
                repo_root=root,
                receipt_cache=receipt_cache,
                seen_receipt_ids=seen_receipt_ids,
            )
        )

    for item in reqs:
        for dep in item.get("dependencies") or []:
            if dep not in seen_ids:
                errors.append(f"{item['id']}: unknown dependency '{dep}'")

    if errors:
        raise ValueError("Master requirements registry validation failed:\n  - " + "\n  - ".join(errors))

    if data.get("status_source") == "jaeger-status":
        data["_derived_module_status"] = derive_module_status_snapshot(path, repo_root=root)
    data["_loaded_receipts"] = {
        rel: parsed for rel, (parsed, rcpt_errs) in receipt_cache.items() if parsed is not None and not rcpt_errs
    }
    data["_repo_root"] = str(root)
    return data


_VALID_PRESENCE_OUTCOMES = frozenset({"NOT_RUN", "PASS", "PARTIAL", "FAIL"})


def _load_project_presence_summary(
    data: dict[str, Any],
    *,
    repo_root: Path | None = None,
) -> dict[str, Any] | None:
    """Load additive 27-check Project Presence ledger without altering core category/track scores."""
    root = repo_root.resolve() if repo_root is not None else Path(str(data.get("_repo_root") or REPO_ROOT)).resolve()
    specs = data.get("initiative_specs") if isinstance(data.get("initiative_specs"), dict) else {}
    pp_spec = specs.get("project_presence") if isinstance(specs.get("project_presence"), dict) else {}
    rel_path = str(pp_spec.get("checks_path") or "docs/project-presence/presence_checks.json").strip()
    checks_path = (root / rel_path).resolve()
    if not checks_path.is_file():
        return None

    payload = json.loads(checks_path.read_text(encoding="utf-8"))
    checks = payload.get("checks")
    if not isinstance(checks, list):
        raise ValueError(f"{rel_path}: 'checks' must be a list")

    known_req_ids = {str(r["id"]) for r in data.get("requirements") or []}
    seen_check_ids: set[str] = set()
    outcome_counts = {"PASS": 0, "PARTIAL": 0, "FAIL": 0, "NOT_RUN": 0}
    phase_buckets: dict[str, dict[str, int]] = {
        str(p): {"total": 0, "pass": 0, "partial": 0, "fail": 0, "not_run": 0, "mapped": 0, "unmapped": 0}
        for p in range(5)
    }
    mapped_checks = 0
    unmapped_checks = 0
    mapped_req_set: set[str] = set()

    for entry in checks:
        cid = str(entry.get("id") or "").strip()
        if not cid or cid in seen_check_ids:
            raise ValueError(f"{rel_path}: missing or duplicate check id {cid!r}")
        seen_check_ids.add(cid)
        phase = entry.get("phase")
        if type(phase) is not int or phase not in range(5):
            raise ValueError(f"{rel_path}: {cid} has invalid phase {phase!r}")
        outcome = str(entry.get("outcome") or "").strip().upper()
        if outcome not in _VALID_PRESENCE_OUTCOMES:
            raise ValueError(f"{rel_path}: {cid} has invalid outcome {outcome!r}")
        tier = str(entry.get("evidence_tier") or "").strip()
        if outcome in {"PASS", "PARTIAL"} and tier not in EVIDENCE_TIER_RANK:
            raise ValueError(f"{rel_path}: {cid} outcome={outcome} requires a valid evidence_tier")
        mapped_raw = entry.get("mapped_requirements")
        if not isinstance(mapped_raw, list):
            raise ValueError(f"{rel_path}: {cid} mapped_requirements must be a list")
        for rid in mapped_raw:
            if str(rid) not in known_req_ids:
                raise ValueError(f"{rel_path}: {cid} references unknown requirement {rid!r}")
            mapped_req_set.add(str(rid))

        outcome_counts[outcome] += 1
        pb = phase_buckets[str(phase)]
        pb["total"] += 1
        pb[outcome.lower()] += 1
        if mapped_raw:
            mapped_checks += 1
            pb["mapped"] += 1
        else:
            unmapped_checks += 1
            pb["unmapped"] += 1

    return {
        "schema": str(payload.get("schema") or ""),
        "checks_path": rel_path,
        "updated_utc": str(payload.get("updated_utc") or ""),
        "total_checks": len(checks),
        "mapped_checks": mapped_checks,
        "unmapped_checks": unmapped_checks,
        "mapped_requirements": sorted(mapped_req_set),
        "unmapped_domains": list(payload.get("unmapped_domains") or []),
        "counts_by_outcome": outcome_counts,
        "phases": phase_buckets,
        "alters_core_scores": False,
    }


def _resolve_receipt_map(data: dict[str, Any], repo_root: Path | None) -> dict[str, dict[str, Any]]:
    cached = data.get("_loaded_receipts")
    if isinstance(cached, dict):
        return cached
    root = repo_root.resolve() if repo_root is not None else REPO_ROOT
    resolved: dict[str, dict[str, Any]] = {}
    for req in data["requirements"]:
        for rel in req.get("verification_receipts") or []:
            if rel not in resolved:
                parsed, errs = load_and_validate_receipt_file(rel, repo_root=root)
                if parsed is not None and not errs:
                    resolved[rel] = parsed
    return resolved


def _compute_evidence_tier_breakdown(
    requirements: list[dict[str, Any]],
    receipt_map: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    receipts_by_tier = {t: 0 for t in EVIDENCE_TIER_ORDER}
    passing_receipts_by_tier = {t: 0 for t in EVIDENCE_TIER_ORDER}
    reqs_by_highest_tier: dict[str, int] = {"none": 0, **{t: 0 for t in EVIDENCE_TIER_ORDER}}

    unique_paths = sorted({rel for r in requirements for rel in (r.get("verification_receipts") or [])})
    for rel in unique_paths:
        parsed = receipt_map.get(rel)
        if not parsed:
            continue
        tier = str(parsed.get("evidence_tier") or "")
        if tier in receipts_by_tier:
            receipts_by_tier[tier] += 1
            if parsed.get("outcome") == "pass":
                passing_receipts_by_tier[tier] += 1

    for req in requirements:
        passing_tiers = [
            str(receipt_map[rel]["evidence_tier"])
            for rel in (req.get("verification_receipts") or [])
            if rel in receipt_map
            and receipt_map[rel].get("outcome") == "pass"
            and receipt_map[rel].get("evidence_tier") in EVIDENCE_TIER_RANK
        ]
        if not passing_tiers:
            reqs_by_highest_tier["none"] += 1
        else:
            best = max(passing_tiers, key=lambda t: EVIDENCE_TIER_RANK[t])
            reqs_by_highest_tier[best] += 1

    tier_caps = {
        t: {
            "max_ops_maturity": EVIDENCE_TIER_MAX_OPS[t][0],
            "max_ops_score": EVIDENCE_TIER_MAX_OPS[t][1],
            **({"scope": "software_only"} if t == "conversational_model_execution" else {}),
        }
        for t in EVIDENCE_TIER_ORDER
    }
    return {
        "receipts_by_tier": receipts_by_tier,
        "passing_receipts_by_tier": passing_receipts_by_tier,
        "requirements_by_highest_passing_tier": reqs_by_highest_tier,
        "tier_max_ops_credit": tier_caps,
    }


def compute_scores(data: dict[str, Any], *, repo_root: Path | None = None) -> dict[str, Any]:
    by_cat: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_track: dict[str, list[dict[str, Any]]] = defaultdict(list)
    unique_receipts: set[str] = set()
    reqs_with_receipts = 0

    for req in data["requirements"]:
        by_cat[req["category"]].append(req)
        by_track[req["qualification_track"]].append(req)
        rcpts = req.get("verification_receipts") or []
        if rcpts:
            reqs_with_receipts += 1
            unique_receipts.update(rcpts)

    def _agg(items: list[dict[str, Any]]) -> dict[str, Any]:
        total_w = sum(float(i["weight"]) for i in items)
        impl_w = sum(float(i["weight"]) * LADDER[i["maturity_impl"]] for i in items)
        ops_w = sum(float(i["weight"]) * LADDER[i["maturity_ops"]] for i in items)
        impl_pct = round(impl_w / total_w, 2) if total_w else 0.0
        ops_pct = round(ops_w / total_w, 2) if total_w else 0.0
        return {
            "count": len(items),
            "weight_sum": total_w,
            "impl_pct": impl_pct,
            "ops_pct": ops_pct,
            "passes_80_gate": impl_pct > 80.0 and ops_pct > 80.0,
        }

    categories = {cat: _agg(items) for cat, items in sorted(by_cat.items())}
    tracks = {tr: _agg(items) for tr, items in sorted(by_track.items())}
    core_five = [categories[c] for c in ("A", "B", "C", "D", "E") if c in categories]
    all_five_pass = bool(core_five) and all(c["passes_80_gate"] for c in core_five)
    sw_ready = tracks.get("software_hermes", {}).get("passes_80_gate", False)
    receipt_map = _resolve_receipt_map(data, repo_root)
    tier_breakdown = _compute_evidence_tier_breakdown(data["requirements"], receipt_map)
    presence_summary = _load_project_presence_summary(data, repo_root=repo_root)

    out: dict[str, Any] = {
        "schema": data["schema"],
        "updated_utc": data["updated_utc"],
        "total_requirements": len(data["requirements"]),
        "categories": categories,
        "qualification_tracks": tracks,
        "receipt_summary": {
            "unique_verified_receipts": len(unique_receipts),
            "requirements_with_receipts": reqs_with_receipts,
        },
        "evidence_tier_breakdown": tier_breakdown,
        "all_five_categories_above_80": all_five_pass,
        "software_hermes_track_above_80": sw_ready,
    }
    if presence_summary is not None:
        out["project_presence"] = presence_summary
    derived = data.get("_derived_module_status")
    if isinstance(derived, list):
        out["derived_module_status"] = {
            "status_source": "jaeger-status",
            "evidence_scope": "committed_receipts_only",
            "mapping": "receipt module fields and artifact paths, otherwise requirement test_evidence paths that identify a package",
            "requirement_count": len(derived),
            "by_id": {entry["id"]: entry for entry in derived if isinstance(entry, dict) and "id" in entry},
        }
    return out


def render_dashboard_markdown(data: dict[str, Any], scores: dict[str, Any]) -> str:
    rs = scores["receipt_summary"]
    etb = scores["evidence_tier_breakdown"]
    lines = [
        "# JaegerAI — Master Requirements & Objective Readiness Dashboard",
        "",
        f"> **Auto-generated from** `docs/requirements/master_registry.json` via `scripts/score_readiness.py` (`{scores['updated_utc']}`).",
        "> **Acceptance Bar:** Every core category (A–E) must independently exceed **80.0%** in both Implementation and Operational Readiness with reproducible evidence.",
        f"> **7-Tier Receipt Integrity Gate:** `live_verified` (85) and `sustained_proven` (100) require SHA-256-verified structured JSON receipts under `docs/evidence/receipts/*.json` with qualifying `evidence_tier` ({rs['unique_verified_receipts']} unique receipts linked across {rs['requirements_with_receipts']} requirements). Checksums verify artifact integrity, not independent proof across tiers.",
        "",
        "## 1. Core Category Readiness (A–E + M)",
        "",
        "| Category | Reqs | Implementation % | Operational Readiness % | >80% Both Gate |",
        "|---|---:|---:|---:|---|",
    ]
    for cid, stats in scores["categories"].items():
        name = CATEGORY_NAMES.get(cid, cid)
        gate = "PASS" if stats["passes_80_gate"] else "OPEN"
        lines.append(
            f"| **{cid}. {name}** | {stats['count']} | **{stats['impl_pct']:.2f}%** | **{stats['ops_pct']:.2f}%** | {gate} |"
        )

    lines.extend([
        "",
        "## 2. Separate Qualification Tracks (Amendment F)",
        "",
        "| Qualification Track | Reqs | Implementation % | Operational Readiness % | >80% Gate |",
        "|---|---:|---:|---:|---|",
    ])
    for tid, stats in scores["qualification_tracks"].items():
        name = TRACK_NAMES.get(tid, tid)
        gate = "PASS" if stats["passes_80_gate"] else "OPEN"
        lines.append(
            f"| **{name}** (`{tid}`) | {stats['count']} | **{stats['impl_pct']:.2f}%** | **{stats['ops_pct']:.2f}%** | {gate} |"
        )

    lines.extend([
        "",
        "## 3. Evidence-Tier Breakdown (7-Level Anti-Inflation Gate)",
        "",
        "| Evidence Tier | Max Ops Credit | Total Linked Receipts | Passing Receipts | Reqs Backed (Highest Passing Tier) |",
        "|---|---|---:|---:|---:|",
        f"| `none` *(no passing receipt)* | `integration_tested` (70) | 0 | 0 | {etb['requirements_by_highest_passing_tier']['none']} |",
    ])
    for tier in EVIDENCE_TIER_ORDER:
        cap = etb["tier_max_ops_credit"][tier]
        scope_note = " *(software only)*" if cap.get("scope") == "software_only" else ""
        lines.append(
            f"| `{tier}` | `{cap['max_ops_maturity']}` ({cap['max_ops_score']}){scope_note} | "
            f"{etb['receipts_by_tier'][tier]} | {etb['passing_receipts_by_tier'][tier]} | "
            f"{etb['requirements_by_highest_passing_tier'][tier]} |"
        )

    lines.extend([
        "",
        "## 4. Active Unfinished Requirements Carry-Forward Ledger",
        "",
        "| ID | Initiative | Track | Impl | Ops | Receipts | Workstream | Top Remaining Blocker |",
        "|---|---|---|---|---|---:|---|---|",
    ])
    for r in data["requirements"]:
        if r["owner_acceptance"] == "accepted" and not r["remaining_blockers"]:
            continue
        blocker = (r["remaining_blockers"][0] if r["remaining_blockers"] else "—").replace("|", "/")
        rcpt_count = len(r.get("verification_receipts") or [])
        lines.append(
            f"| `{r['id']}` | `{r['initiative']}` | `{r['qualification_track']}` | "
            f"`{r['maturity_impl']}` | `{r['maturity_ops']}` | {rcpt_count} | `{r['workstream']}` | {blocker} |"
        )

    pp = scores.get("project_presence")
    if isinstance(pp, dict):
        co = pp["counts_by_outcome"]
        lines.extend([
            "",
            "## 5. Project Presence — 27-Check Additive Acceptance Ledger",
            "",
            f"> **Source:** `{pp['checks_path']}` (tracked separately; does NOT alter or inflate A–E / M / `software_hermes` scores).",
            f"> **Totals:** {pp['total_checks']} checks ({pp['mapped_checks']} mapped to `{', '.join(pp['mapped_requirements'])}`; {pp['unmapped_checks']} unmapped Fitness/pose feasibility checks) — **PASS:** {co['PASS']}, **PARTIAL:** {co['PARTIAL']}, **FAIL:** {co['FAIL']}, **NOT_RUN:** {co['NOT_RUN']}.",
            "",
            "| Phase | Total | PASS | PARTIAL | FAIL | NOT_RUN | Mapped | Unmapped |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ])
        for phase_key in ("0", "1", "2", "3", "4"):
            pb = pp["phases"][phase_key]
            lines.append(
                f"| **Phase {phase_key}** | {pb['total']} | {pb['pass']} | {pb['partial']} | "
                f"{pb['fail']} | {pb['not_run']} | {pb['mapped']} | {pb['unmapped']} |"
            )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score JaegerAI readiness from master_registry.json")
    parser.add_argument("--registry", default="docs/requirements/master_registry.json")
    parser.add_argument("--write-dashboard", default="")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    data = load_and_validate_registry(Path(args.registry))
    scores = compute_scores(data)
    if args.write_dashboard:
        Path(args.write_dashboard).write_text(render_dashboard_markdown(data, scores), encoding="utf-8")
    if args.json:
        print(json.dumps(scores, indent=2))
    else:
        print(render_dashboard_markdown(data, scores))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
