#!/usr/bin/env python3
"""Refresh and validate JaegerAI's 803-door API registry and generated docs in docs/api/."""
from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
API_DIR = REPO_ROOT / "docs" / "api"
REGISTRY_JSON = API_DIR / "registry.json"
REGISTRY_CSV = API_DIR / "registry.csv"
STUBS_JSON = API_DIR / "jr_stub_manifest.json"
DOMAINS_MD = API_DIR / "domains.md"
MODULE_INDEX_MD = API_DIR / "module-index.md"
GATEWAY_SRC = REPO_ROOT / "packages" / "jaeger-gateway" / "src" / "jaeger_gateway"
PACKAGES_DIR = REPO_ROOT / "packages"

EXPECTED_COUNTS: dict[str, int] = {
    "Web routes": 429,
    "METHODS": 271,
    "EVENTS": 82,
    "SERVER_REQUESTS": 21,
}

JMA_DOMAINS: tuple[str, ...] = (
    "Intelligence",
    "Perception",
    "Memory",
    "Learning",
    "Communication",
    "Personality",
    "Decision-making",
    "Skills & Tools",
    "Automation",
    "Motor control",
    "Hardware",
    "Interfaces",
    "Connectivity",
    "Storage",
    "Security",
    "Observability",
)

# Primary 1-to-1 mapping of all 35 jaeger-* packages onto the 16 JMA domains.
PACKAGE_DOMAIN_MAP: dict[str, str] = {
    "jaeger-cognition": "Intelligence",
    "jaeger-loop": "Intelligence",
    "jaeger-models": "Intelligence",
    "jaeger-browser": "Perception",
    "jaeger-vision": "Perception",
    "jaeger-wake": "Perception",
    "jaeger-whisper-stt": "Perception",
    "jaeger-checkpoints": "Memory",
    "jaeger-memory": "Memory",
    "jaeger-evals": "Learning",
    "jaeger-channels": "Communication",
    "jaeger-protocols": "Communication",
    "jaeger-avatar": "Personality",
    "jaeger-kokoro-tts": "Personality",
    "jaeger-orchestration": "Decision-making",
    "jaeger-mcp": "Skills & Tools",
    "jaeger-skills": "Skills & Tools",
    "jaeger-tools": "Skills & Tools",
    "jaeger-reliability": "Automation",
    "jaeger-choreography": "Motor control",
    "jaeger-droid": "Motor control",
    "jaeger-embodiment-minecraft": "Motor control",
    "jaeger-hardware": "Hardware",
    "jaeger-macos": "Hardware",
    "jaeger-acp": "Interfaces",
    "jaeger-design-tokens": "Interfaces",
    "jaeger-gateway": "Interfaces",
    "jaeger-lsp": "Interfaces",
    "jaeger-worldview": "Interfaces",
    "jaeger-realtime": "Connectivity",
    "jaeger-satellite": "Connectivity",
    "jaeger-youtube": "Connectivity",
    "jaeger-contracts": "Storage",
    "jaeger-authority": "Security",
    "jaeger-business": "Observability",
    "jaeger-events": "Observability",
}

DOMAIN_NOTES: dict[str, str] = {
    "Storage": (
        "Shared schemas/ports live in `jaeger-contracts`; SQLite WAL persistence is currently "
        "distributed across `jaeger-memory`, `jaeger-checkpoints`, and `jaeger-gateway/store.py`."
    ),
    "Security": (
        "Owned by `jaeger-authority` (fail-closed policy engine, sandboxes, privacy/redaction, "
        "destructive-command detectors) with gateway auth/vault modules in `jaeger-gateway`."
    ),
    "Decision-making": (
        "Owned by `jaeger-orchestration` (governor, routines, board, assignment runtime), "
        "enforced through `jaeger-authority` approval gates."
    ),
}


def _git_head_short() -> str:
    proc = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "rev-parse", "--short=9", "HEAD"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    return proc.stdout.strip() or "unknown"


def _norm_path(path: str) -> str:
    cleaned = re.sub(r"\{[^}]+\}", "{}", path.strip())
    return cleaned.rstrip("/") or "/"


def _extract_set(source: str, var_name: str) -> set[str]:
    match = re.search(rf"{var_name}\s*[:=].*?\{{(.*?)\}}", source, re.S)
    if not match:
        return set()
    return set(re.findall(r'"([^"]+)"', match.group(1)))


def _scan_gateway_sources() -> dict[str, Any]:
    sources: dict[str, str] = {}
    for py_path in sorted(GATEWAY_SRC.rglob("*.py")):
        if "__pycache__" in py_path.parts:
            continue
        sources[str(py_path.relative_to(GATEWAY_SRC))] = py_path.read_text(encoding="utf-8", errors="ignore")

    all_text = "\n".join(sources.values())
    reg_routes: set[tuple[str, str]] = set()
    honest_routes: set[tuple[str, str]] = set()

    by_basename = {Path(rel).name: txt for rel, txt in sources.items()}
    for rel, txt in sources.items():
        bname = Path(rel).name
        for m in re.finditer(r'\.add_(get|post|put|patch|delete|head|options)\(\s*["\']([^"\']+)["\']', txt):
            reg_routes.add((m.group(1).upper(), _norm_path(m.group(2))))
        for m in re.finditer(r'\.add_route\(\s*["\']([A-Z]+)["\']\s*,\s*["\']([^"\']+)["\']', txt):
            reg_routes.add((m.group(1).upper(), _norm_path(m.group(2))))
        if bname == "phone_api_unsupported_honest.py":
            for m in re.finditer(r'\(\s*["\'](GET|POST|PUT|PATCH|DELETE)["\']\s*,\s*["\']([^"\']+)["\']\s*\)', txt):
                pair = (m.group(1).upper(), _norm_path(m.group(2)))
                honest_routes.add(pair)
                reg_routes.add(pair)
        if bname == "phone_api_profiles_cron_git.py":
            for m in re.finditer(r'"(/api/skills/hub/[^"]+)"', txt):
                reg_routes.add(("GET", _norm_path(m.group(1))))
        if bname == "routes_hermes_iphone_bridge.py":
            for m in re.finditer(r'path\s*==\s*"([^"]+)"\s*and\s*method\s*==\s*"([A-Z]+)"', txt):
                reg_routes.add((m.group(2).upper(), _norm_path(m.group(1))))
        if bname == "plan_access.py":
            for m in re.finditer(r'\.add_(get|post)\(\s*["\']([^"\']+)["\']', txt):
                reg_routes.add((m.group(1).upper(), _norm_path(m.group(2))))

    disp_txt = by_basename.get("phone_ws_rpc_dispatch.py", "")
    media_txt = by_basename.get("phone_ws_rpc_media_sys.py", "")
    parity_txt = by_basename.get("phone_ws_rpc_parity.py", "")
    actions_txt = by_basename.get("phone_ws_rpc_phone_actions.py", "")
    return {
        "all_text": all_text,
        "reg_routes": reg_routes,
        "reg_paths": {p for _, p in reg_routes},
        "honest_routes": honest_routes,
        "jaeger_backed_ws": (
            _extract_set(disp_txt, "JAEGER_BACKED_WS_METHODS")
            | _extract_set(parity_txt, "PARITY_JAEGER_WS_METHODS")
            | _extract_set(actions_txt, "LIVE_PROBE_AND_ACTION_WS_METHODS")
        ),
        "policy_blocked_ws": _extract_set(media_txt, "POLICY_BLOCKED_WS_METHODS"),
        "unsupported_ws": _extract_set(media_txt, "UNSUPPORTED_WS_METHODS") | _extract_set(parity_txt, "PARITY_UNSUPPORTED_BILLING_METHODS"),
    }


def _classify_entry(entry: dict[str, Any], scan: dict[str, Any]) -> str:
    surface = entry["surface"]
    name = entry["name"]
    if surface == "Web routes":
        method, path = name.split(" ", 1)
        upper_method = "GET" if method.upper() == "WS" else method.upper()
        pair = (upper_method, _norm_path(path))
        if pair in scan["honest_routes"]:
            return "honest_error"
        if pair in scan["reg_routes"]:
            return "registered"
        if pair[1] in scan["reg_paths"]:
            return "method_mismatch"
        return "unregistered"
    if surface == "METHODS":
        if name in scan["policy_blocked_ws"]:
            return "policy_blocked"
        if name in scan["jaeger_backed_ws"]:
            return "handled"
        if name in scan["unsupported_ws"]:
            return "unsupported"
        if f'"{name}"' in scan["all_text"] or f"'{name}'" in scan["all_text"]:
            return "handled"
        return "absent"
    if f'"{name}"' in scan["all_text"] or f"'{name}'" in scan["all_text"]:
        return "referenced_in_source"
    return "absent"


def _scan_packages() -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    pkg_rows: list[dict[str, Any]] = []
    edges: list[dict[str, str]] = []
    pkg_dirs = sorted(p for p in PACKAGES_DIR.iterdir() if p.is_dir() and p.name.startswith("jaeger-"))
    for pdir in pkg_dirs:
        pkg = pdir.name
        domain = PACKAGE_DOMAIN_MAP.get(pkg, "Interfaces")
        pyproject = pdir / "pyproject.toml"
        kind = "python_manifest" if pyproject.is_file() else "extra_directory"
        pkg_rows.append(
            {
                "package": pkg,
                "domain": domain,
                "ownership": "established",
                "path": f"packages/{pkg}",
                "kind": kind,
            }
        )
        if pyproject.is_file():
            txt = pyproject.read_text(encoding="utf-8", errors="ignore")
            dep_block = re.search(r"dependencies\s*=\s*\[(.*?)\]", txt, re.S)
            if dep_block:
                for dep in sorted(set(re.findall(r'"(jaeger-[a-z0-9-]+)"', dep_block.group(1)))):
                    edges.append(
                        {
                            "from": pkg.replace("-", "_"),
                            "to": dep.replace("-", "_"),
                            "from_domain": domain,
                            "to_domain": PACKAGE_DOMAIN_MAP.get(dep, "Interfaces"),
                        }
                    )
    edges.sort(key=lambda e: (e["from"], e["to"]))
    return pkg_rows, edges


def _write_csv(entries: list[dict[str, Any]]) -> None:
    fields = [
        "surface",
        "name",
        "domain",
        "feature",
        "ios",
        "repo_status",
        "source_status",
        "ownership_kind",
        "module",
        "stub_id",
        "packet",
        "verification_level",
        "verification_status",
        "verified",
    ]
    with REGISTRY_CSV.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for entry in entries:
            own = entry.get("ownership") or {}
            writer.writerow(
                {
                    "surface": entry["surface"],
                    "name": entry["name"],
                    "domain": entry["domain"],
                    "feature": entry.get("feature") or "",
                    "ios": str(bool(entry.get("ios"))).lower(),
                    "repo_status": entry.get("repo_status") or "",
                    "source_status": entry.get("source_status") or "",
                    "ownership_kind": own.get("kind") or "",
                    "module": own.get("module") or "",
                    "stub_id": entry.get("stub_id") or "",
                    "packet": entry.get("packet") or "",
                    "verification_level": entry.get("verification_level") or "registered",
                    "verification_status": entry.get("verification_status") or "",
                    "verified": str(bool(entry.get("verified"))).lower(),
                }
            )


def _write_domains_md(reg: dict[str, Any]) -> None:
    entries = reg["entries"]
    pkgs_by_domain: dict[str, list[str]] = defaultdict(list)
    for row in reg["packages"]:
        pkgs_by_domain[row["domain"]].append(row["package"])
    doors_by_domain: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for entry in entries:
        doors_by_domain[entry["domain"]].append(entry)

    py_manifests = sum(1 for p in reg["packages"] if p["kind"] == "python_manifest")
    extras = sorted(p["package"] for p in reg["packages"] if p["kind"] != "python_manifest")

    lines = [
        "# Jaeger Modular Architecture (JMA) — 16 Domains & 35 Packages",
        "",
        f"Generated against `0.0.9-dev` commit `{reg['revision']}`. Single source of truth: [`registry.json`](registry.json).",
        f"Total packages: **{len(reg['packages'])}** (**{py_manifests}** Python manifests + **{len(extras)}** non-Python packages: {', '.join(f'`{e}`' for e in extras)}).",
        f"Total tracked API doors: **{len(entries)}** (**{sum(1 for e in entries if e.get('verified'))}** runtime-verified).",
        "",
        "| Domain | Primary Packages | Doors | Registered / Handled / Referenced | Stubs |",
        "| --- | --- | ---: | ---: | ---: |",
    ]
    for dom in JMA_DOMAINS:
        dom_entries = doors_by_domain[dom]
        pkgs = ", ".join(f"`{p}`" for p in sorted(pkgs_by_domain[dom]))
        present = sum(
            1 for e in dom_entries if e["repo_status"] in ("registered", "handled", "referenced_in_source")
        )
        stubs = sum(1 for e in dom_entries if e.get("stub_id"))
        lines.append(f"| **{dom}** | {pkgs} | {len(dom_entries)} | {present} | {stubs} |")

    lines.extend(["", "## Domain Notes", ""])
    for dom in JMA_DOMAINS:
        pkgs = ", ".join(f"`{p}`" for p in sorted(pkgs_by_domain[dom]))
        counts = Counter(e["repo_status"] for e in doors_by_domain[dom])
        summary = ", ".join(f"{k}: {v}" for k, v in sorted(counts.items())) or "none"
        lines.append(f"### {dom}")
        lines.append(f"- **Packages:** {pkgs}")
        lines.append(f"- **Doors ({len(doors_by_domain[dom])}):** {summary}")
        if dom in DOMAIN_NOTES:
            lines.append(f"- **Boundary note:** {DOMAIN_NOTES[dom]}")
        lines.append("")

    lines.extend(["## Package Dependency Edges (Declared `pyproject.toml`)", ""])
    for edge in reg["dependency_edges"]:
        lines.append(
            f"- `{edge['from']}` -> `{edge['to']}` ({edge['from_domain']} -> {edge['to_domain']})"
        )
    lines.append("")
    DOMAINS_MD.write_text("\n".join(lines), encoding="utf-8")


def _write_module_index_md(reg: dict[str, Any]) -> None:
    entries = reg["entries"]
    by_domain: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for entry in entries:
        by_domain[entry["domain"]].append(entry)

    lines = [
        "# JaegerAI 803-API Complete Surface Index",
        "",
        f"Generated against `0.0.9-dev` commit `{reg['revision']}` from [`registry.json`](registry.json).",
        "",
        "> **Honesty rule:** `repo_status` is static source matching only. `verification_level` separates `registered`, `reachable`, `auth_verified`, `behavior_verified`, and `recovery_verified`. `verified` is `true` ONLY for `behavior_verified` or `recovery_verified` — an authorization rejection (`403` / `4003`) records `auth_verified` with `verified=false`.",
        "",
    ]
    for dom in JMA_DOMAINS:
        dom_entries = sorted(by_domain[dom], key=lambda e: (e["surface"], e["name"]))
        lines.append(f"## {dom} ({len(dom_entries)})")
        lines.append("")
        if not dom_entries:
            lines.append("_No Hermes compatibility API doors assigned to this domain (native Jaeger hardware/motor surfaces)._")
            lines.append("")
            continue
        lines.append("| Surface | Operation | Feature | iOS | Repo Status | Verification Level | Verified |")
        lines.append("| --- | --- | --- | :---: | --- | --- | :---: |")
        for e in dom_entries:
            ios_mark = "yes" if e.get("ios") else ""
            vlevel = e.get("verification_level") or "registered"
            ver = "true" if e.get("verified") else "false"
            lines.append(
                f"| {e['surface']} | `{e['name']}` | `{e.get('feature') or ''}` | {ios_mark} | `{e['repo_status']}` | `{vlevel}` | `{ver}` |"
            )
        lines.append("")
    MODULE_INDEX_MD.write_text("\n".join(lines), encoding="utf-8")


def validate(reg: dict[str, Any], stubs_doc: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    entries = reg.get("entries") or []
    if reg.get("counts") != EXPECTED_COUNTS:
        errors.append(f"counts mismatch: {reg.get('counts')} != {EXPECTED_COUNTS}")
    if len(entries) != sum(EXPECTED_COUNTS.values()):
        errors.append(f"total entries {len(entries)} != {sum(EXPECTED_COUNTS.values())}")
    keys = [(e["surface"], e["name"]) for e in entries]
    if len(set(keys)) != len(keys):
        errors.append("duplicate (surface, name) entries found")
    for surf, expected in EXPECTED_COUNTS.items():
        actual = sum(1 for e in entries if e["surface"] == surf)
        if actual != expected:
            errors.append(f"{surf} count {actual} != {expected}")
    if reg.get("domains") != list(JMA_DOMAINS):
        errors.append("domains list does not match 16 JMA domains")
    pkg_domains = {p["domain"] for p in reg.get("packages") or []}
    missing_domains = set(JMA_DOMAINS) - pkg_domains
    if missing_domains:
        errors.append(f"domains without packages: {sorted(missing_domains)}")
    stub_by_id = {s["id"]: s["name"] for s in stubs_doc.get("stubs") or []}
    reg_stubs = {e["stub_id"]: e["name"] for e in entries if e.get("stub_id")}
    if reg_stubs != stub_by_id:
        errors.append(f"stub manifest mismatch: reg={len(reg_stubs)} vs manifest={len(stub_by_id)}")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Validate registry without writing files.")
    args = parser.parse_args()

    reg = json.loads(REGISTRY_JSON.read_text(encoding="utf-8"))
    stubs_doc = json.loads(STUBS_JSON.read_text(encoding="utf-8"))
    if args.check:
        errs = validate(reg, stubs_doc)
        if errs:
            print("INVALID:")
            for err in errs:
                print(" -", err)
            return 1
        print("OK:", reg["counts"], "revision:", reg.get("revision"))
        return 0

    scan = _scan_gateway_sources()
    packages, edges = _scan_packages()
    reg["revision"] = _git_head_short()
    reg["domains"] = list(JMA_DOMAINS)
    reg["packages"] = packages
    reg["dependency_edges"] = edges
    reg["stub_artifact"] = "docs/api/jr_stub_manifest.json"
    ext_json = API_DIR / "extensions.json"
    if ext_json.is_file():
        ext_doc = json.loads(ext_json.read_text(encoding="utf-8"))
        reg["extension_registries"] = [
            {
                "id": str(ext.get("id") or ""),
                "package": str(ext.get("package") or ""),
                "path": "docs/api/extensions.json",
                "contracts_count": len(ext.get("contracts") or []),
            }
            for ext in ext_doc.get("extensions") or []
            if isinstance(ext, dict)
        ]
    reg["regeneration"] = "python3 scripts/refresh_api_registry.py"

    summary: dict[str, dict[str, int]] = {}
    for entry in reg["entries"]:
        status = _classify_entry(entry, scan)
        entry["repo_status"] = status
        surf_bucket = summary.setdefault(entry["surface"], {})
        surf_bucket[status] = surf_bucket.get(status, 0) + 1
    reg["repo_summary"] = summary

    errs = validate(reg, stubs_doc)
    if errs:
        print("INVALID AFTER REFRESH:")
        for err in errs:
            print(" -", err)
        return 1

    REGISTRY_JSON.write_text(json.dumps(reg, indent=2) + "\n", encoding="utf-8")
    _write_csv(reg["entries"])
    _write_domains_md(reg)
    _write_module_index_md(reg)
    print("Refreshed docs/api/ at revision", reg["revision"])
    print("Summary:", json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
