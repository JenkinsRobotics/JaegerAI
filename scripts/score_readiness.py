#!/usr/bin/env python3
"""Reproducible objective readiness scorer & reconciler for JaegerAI.

Reads ``docs/requirements/master_registry.json``, enforces strict anti-inflation
rules (requiring on-disk SHA-256-verified structured JSON receipts under
``docs/evidence/receipts/*.json`` before awarding ``live_verified`` or
``sustained_proven`` credit in either ``maturity_impl`` or ``maturity_ops``),
computes exact weighted Implementation and Operational Readiness scores by
Category (A-E + M) and by Qualification Track (``software_hermes``,
``physical_droid``, ``public_distribution``), and optionally updates
``docs/vision-recovery/DASHBOARD.md``.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from readiness_receipts import (  # noqa: E402
    REPO_ROOT,
    VALID_OWNER_ACCEPTANCE,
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
    return data


def compute_scores(data: dict[str, Any]) -> dict[str, Any]:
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

    return {
        "schema": data["schema"],
        "updated_utc": data["updated_utc"],
        "total_requirements": len(data["requirements"]),
        "categories": categories,
        "qualification_tracks": tracks,
        "receipt_summary": {
            "unique_verified_receipts": len(unique_receipts),
            "requirements_with_receipts": reqs_with_receipts,
        },
        "all_five_categories_above_80": all_five_pass,
        "software_hermes_track_above_80": sw_ready,
    }


def render_dashboard_markdown(data: dict[str, Any], scores: dict[str, Any]) -> str:
    rs = scores["receipt_summary"]
    lines = [
        "# JaegerAI — Master Requirements & Objective Readiness Dashboard",
        "",
        f"> **Auto-generated from** `docs/requirements/master_registry.json` via `scripts/score_readiness.py` (`{scores['updated_utc']}`).",
        "> **Acceptance Bar:** Every core category (A–E) must independently exceed **80.0%** in both Implementation and Operational Readiness with reproducible evidence.",
        f"> **Receipt Integrity Gate:** `live_verified` (85) and `sustained_proven` (100) require SHA-256-verified structured JSON receipts under `docs/evidence/receipts/*.json` ({rs['unique_verified_receipts']} unique receipts linked across {rs['requirements_with_receipts']} requirements).",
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

    lines.extend(
        [
            "",
            "## 2. Separate Qualification Tracks (Amendment F)",
            "",
            "| Qualification Track | Reqs | Implementation % | Operational Readiness % | >80% Gate |",
            "|---|---:|---:|---:|---|",
        ]
    )
    for tid, stats in scores["qualification_tracks"].items():
        name = TRACK_NAMES.get(tid, tid)
        gate = "PASS" if stats["passes_80_gate"] else "OPEN"
        lines.append(
            f"| **{name}** (`{tid}`) | {stats['count']} | **{stats['impl_pct']:.2f}%** | **{stats['ops_pct']:.2f}%** | {gate} |"
        )

    lines.extend(
        [
            "",
            "## 3. Active Unfinished Requirements Carry-Forward Ledger",
            "",
            "| ID | Initiative | Track | Impl | Ops | Receipts | Workstream | Top Remaining Blocker |",
            "|---|---|---|---|---|---:|---|---|",
        ]
    )
    for r in data["requirements"]:
        if r["owner_acceptance"] == "accepted" and not r["remaining_blockers"]:
            continue
        blocker = (r["remaining_blockers"][0] if r["remaining_blockers"] else "—").replace("|", "/")
        rcpt_count = len(r.get("verification_receipts") or [])
        lines.append(
            f"| `{r['id']}` | `{r['initiative']}` | `{r['qualification_track']}` | "
            f"`{r['maturity_impl']}` | `{r['maturity_ops']}` | {rcpt_count} | `{r['workstream']}` | {blocker} |"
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
