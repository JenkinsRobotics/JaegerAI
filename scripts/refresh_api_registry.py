#!/usr/bin/env python3
"""Refresh and validate JaegerAI's 803-door API registry and generated docs in docs/api/."""
from __future__ import annotations

import argparse
import copy
import csv
import io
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

# Primary 1-to-1 mapping of all 40 jaeger-* packages onto the 16 JMA domains.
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
    "jaeger-finance": "Automation",
    "jaeger-reliability": "Automation",
    "jaeger-shopping": "Automation",
    "jaeger-travel": "Automation",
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
    "jaeger-status": "Observability",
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


def _git_revision_is_valid_ancestor(revision: str) -> tuple[bool, str]:
    """Check the recorded revision format only.

    The revision is provenance metadata. Requiring it to exist locally or to be
    an ancestor of HEAD breaks shallow CI checkouts (actions/checkout defaults to
    depth 1) and squash or rebase merges that rewrite history. Content drift is
    caught by the source, ownership, and CSV comparisons in ``validate``.
    """
    if not revision or revision == 'unknown':
        return False, "revision is missing or 'unknown'"
    if not re.fullmatch(r'[0-9a-f]{7,40}', revision):
        return False, f"revision '{revision}' is not a valid hex commit hash"
    return True, ''


_PROPOSED_FILE_FALLBACKS: dict[str, str] = {
    "billing_disabled.py": "phone_ws_rpc_media_sys.py",
}

_VERIFIED_LEVELS: frozenset[str] = frozenset({"behavior_verified", "recovery_verified"})


def _norm_path(path: str) -> str:
    cleaned = re.sub(r"\{[^}]+\}", "{}", path.strip())
    return cleaned.rstrip("/") or "/"


def _extract_set(source: str, var_name: str) -> set[str]:
    match = re.search(rf"{var_name}\s*[:=].*?\{{(.*?)\}}", source, re.S)
    if not match:
        return set()
    return set(re.findall(r'"([^"]+)"', match.group(1)))


def _module_from_repo_file(repo_rel: str) -> str:
    rel = Path(repo_rel)
    parts = rel.parts
    if "src" in parts:
        idx = parts.index("src")
        mod_parts = list(parts[idx + 1 :])
    else:
        mod_parts = list(parts)
    if mod_parts and mod_parts[-1].endswith(".py"):
        mod_parts[-1] = mod_parts[-1][:-3]
    if mod_parts and mod_parts[-1] == "__init__":
        mod_parts = mod_parts[:-1]
    return ".".join(mod_parts)


def _scan_gateway_sources() -> dict[str, Any]:
    sources: dict[str, str] = {}
    sources_by_repo_rel: dict[str, str] = {}
    basename_to_repo_rel: dict[str, str] = {}
    for py_path in sorted(GATEWAY_SRC.rglob("*.py")):
        if "__pycache__" in py_path.parts:
            continue
        txt = py_path.read_text(encoding="utf-8", errors="ignore")
        rel = str(py_path.relative_to(GATEWAY_SRC))
        repo_rel = str(py_path.relative_to(REPO_ROOT))
        sources[rel] = txt
        sources_by_repo_rel[repo_rel] = txt
        basename_to_repo_rel.setdefault(py_path.name, repo_rel)

    all_text = "\n".join(sources.values())
    reg_routes: set[tuple[str, str]] = set()
    honest_routes: set[tuple[str, str]] = set()
    route_files: dict[tuple[str, str], str] = {}
    honest_route_files: dict[tuple[str, str], str] = {}
    path_files: dict[str, str] = {}

    by_basename = {Path(rel).name: txt for rel, txt in sources.items()}
    for rel, txt in sources.items():
        repo_rel = str((GATEWAY_SRC / rel).relative_to(REPO_ROOT))
        bname = Path(rel).name
        for m in re.finditer(r'\.add_(get|post|put|patch|delete|head|options)\(\s*["\']([^"\']+)["\']', txt):
            pair = (m.group(1).upper(), _norm_path(m.group(2)))
            reg_routes.add(pair)
            route_files.setdefault(pair, repo_rel)
            path_files.setdefault(pair[1], repo_rel)
        for m in re.finditer(r'\.add_route\(\s*["\']([A-Z]+)["\']\s*,\s*["\']([^"\']+)["\']', txt):
            pair = (m.group(1).upper(), _norm_path(m.group(2)))
            reg_routes.add(pair)
            route_files.setdefault(pair, repo_rel)
            path_files.setdefault(pair[1], repo_rel)
        if bname == "phone_api_unsupported_honest.py":
            for m in re.finditer(r'\(\s*["\'](GET|POST|PUT|PATCH|DELETE)["\']\s*,\s*["\']([^"\']+)["\']\s*\)', txt):
                pair = (m.group(1).upper(), _norm_path(m.group(2)))
                honest_routes.add(pair)
                reg_routes.add(pair)
                honest_route_files.setdefault(pair, repo_rel)
                route_files.setdefault(pair, repo_rel)
                path_files.setdefault(pair[1], repo_rel)
        if bname == "phone_api_profiles_cron_git.py":
            for m in re.finditer(r'"(/api/skills/hub/[^"]+)"', txt):
                pair = ("GET", _norm_path(m.group(1)))
                reg_routes.add(pair)
                route_files.setdefault(pair, repo_rel)
                path_files.setdefault(pair[1], repo_rel)
        if bname == "routes_hermes_iphone_bridge.py":
            for m in re.finditer(r'path\s*==\s*"([^"]+)"\s*and\s*method\s*==\s*"([A-Z]+)"', txt):
                pair = (m.group(2).upper(), _norm_path(m.group(1)))
                reg_routes.add(pair)
                route_files.setdefault(pair, repo_rel)
                path_files.setdefault(pair[1], repo_rel)
        if bname == "plan_access.py":
            for m in re.finditer(r'\.add_(get|post)\(\s*["\']([^"\']+)["\']', txt):
                pair = (m.group(1).upper(), _norm_path(m.group(2)))
                reg_routes.add(pair)
                route_files.setdefault(pair, repo_rel)
                path_files.setdefault(pair[1], repo_rel)

    disp_txt = by_basename.get("phone_ws_rpc_dispatch.py", "")
    media_txt = by_basename.get("phone_ws_rpc_media_sys.py", "")
    parity_txt = by_basename.get("phone_ws_rpc_parity.py", "")
    actions_txt = by_basename.get("phone_ws_rpc_phone_actions.py", "")

    ws_method_files: dict[str, str] = {}
    for bname, var_names in (
        ("phone_ws_rpc_dispatch.py", ("JAEGER_BACKED_WS_METHODS",)),
        ("phone_ws_rpc_parity.py", ("PARITY_JAEGER_WS_METHODS", "PARITY_UNSUPPORTED_BILLING_METHODS")),
        ("phone_ws_rpc_phone_actions.py", ("LIVE_PROBE_AND_ACTION_WS_METHODS",)),
        ("phone_ws_rpc_media_sys.py", ("POLICY_BLOCKED_WS_METHODS", "UNSUPPORTED_WS_METHODS")),
    ):
        repo_rel = basename_to_repo_rel.get(bname)
        txt = by_basename.get(bname, "")
        if not repo_rel or not txt:
            continue
        for var_name in var_names:
            for meth in _extract_set(txt, var_name):
                ws_method_files.setdefault(meth, repo_rel)

    return {
        "all_text": all_text,
        "sources_by_repo_rel": sources_by_repo_rel,
        "basename_to_repo_rel": basename_to_repo_rel,
        "reg_routes": reg_routes,
        "reg_paths": {p for _, p in reg_routes},
        "honest_routes": honest_routes,
        "route_files": route_files,
        "honest_route_files": honest_route_files,
        "path_files": path_files,
        "ws_method_files": ws_method_files,
        "jaeger_backed_ws": (
            _extract_set(disp_txt, "JAEGER_BACKED_WS_METHODS")
            | _extract_set(parity_txt, "PARITY_JAEGER_WS_METHODS")
            | _extract_set(actions_txt, "LIVE_PROBE_AND_ACTION_WS_METHODS")
        ),
        "policy_blocked_ws": _extract_set(media_txt, "POLICY_BLOCKED_WS_METHODS"),
        "unsupported_ws": _extract_set(media_txt, "UNSUPPORTED_WS_METHODS") | _extract_set(parity_txt, "PARITY_UNSUPPORTED_BILLING_METHODS"),
    }


def _resolve_entry_file(entry: dict[str, Any], scan: dict[str, Any]) -> str | None:
    surface = entry["surface"]
    name = entry["name"]
    if surface == "Web routes":
        method, path = name.split(" ", 1)
        upper_method = "GET" if method.upper() == "WS" else method.upper()
        pair = (upper_method, _norm_path(path))
        return (
            scan["honest_route_files"].get(pair)
            or scan["route_files"].get(pair)
            or scan["path_files"].get(pair[1])
        )
    if surface == "METHODS":
        direct = scan["ws_method_files"].get(name)
        if direct:
            return direct
    quote_double = f'"{name}"'
    quote_single = f"'{name}'"
    if surface == "EVENTS":
        proto_rel = scan["basename_to_repo_rel"].get("phone_protocol.py")
        if proto_rel:
            proto_txt = scan["sources_by_repo_rel"].get(proto_rel, "")
            if quote_double in proto_txt or quote_single in proto_txt:
                return proto_rel
    for repo_rel, txt in scan["sources_by_repo_rel"].items():
        if quote_double in txt or quote_single in txt:
            return repo_rel
    return None


def _handler_defined(path: str, handler: str) -> bool:
    file_path = REPO_ROOT / path
    if not file_path.is_file() or not handler:
        return False
    text = file_path.read_text(encoding="utf-8", errors="replace")
    if re.search(r"\bdef\s+" + re.escape(handler) + r"\b", text):
        return True
    for name in re.findall(r"\bdef\s+([A-Za-z_][A-Za-z0-9_]*)", text):
        if name.endswith("_" + handler) or handler in name.split("_"):
            return True
    return False

def _route_registered(path: str, entry_name: str) -> bool:
    route = entry_name.split(" ", 1)[1] if " " in entry_name else ""
    file_path = REPO_ROOT / path
    if not route or route == "/" or not file_path.is_file():
        return False
    text = re.sub(r"\{[^}]+\}", "{}", file_path.read_text(encoding="utf-8", errors="replace"))
    return _norm_path(route) in text


def _established_owner_drift(entry: dict[str, Any], scan: dict[str, Any]) -> str | None:
    """Return a drift message when an established owner points at the wrong existing file."""
    own = entry.get("ownership")
    if not isinstance(own, dict) or own.get("kind") != "established":
        return None
    recorded = own.get("file")
    if not recorded or not (REPO_ROOT / str(recorded)).is_file():
        return None
    matched = _resolve_entry_file(entry, scan)
    if not matched or matched == recorded or not (REPO_ROOT / matched).is_file():
        return None
    handler = str(own.get("handler") or "")
    if handler and handler not in {"native", "ticket"}:
        matched_has = _handler_defined(matched, handler) or (
            entry.get("surface") == "Web routes" and _route_registered(matched, str(entry.get("name") or ""))
        )
        recorded_has = _handler_defined(str(recorded), handler) or (
            entry.get("surface") == "Web routes" and _route_registered(str(recorded), str(entry.get("name") or ""))
        )
        if matched_has and not recorded_has:
            return (
                f"{entry['surface']} {entry['name']}: established owner {recorded} "
                f"does not define handler {handler}, source registers it in {matched}"
            )
    return None


def _reconcile_ownership(entry: dict[str, Any], scan: dict[str, Any]) -> None:
    own = entry.get("ownership")
    if not isinstance(own, dict):
        return
    matched_file = _resolve_entry_file(entry, scan)
    existing_file = own.get("file")
    existing_valid = bool(existing_file and (REPO_ROOT / str(existing_file)).is_file())

    if own.get("kind") == "established":
        if existing_valid:
            own["proposed_file"] = None
        elif matched_file and (REPO_ROOT / matched_file).is_file():
            own["file"] = matched_file
            own["module"] = _module_from_repo_file(matched_file)
            own["proposed_file"] = None
        else:
            own["kind"] = "proposed"
            own["file"] = None
    else:
        if matched_file and (REPO_ROOT / matched_file).is_file():
            own["file"] = matched_file
            own["module"] = _module_from_repo_file(matched_file)
            own["proposed_file"] = None
        else:
            own["file"] = None
            proposed_file = own.get("proposed_file")
            if proposed_file and not (REPO_ROOT / str(proposed_file)).is_file():
                base_name = Path(str(proposed_file)).name
                moved = scan["basename_to_repo_rel"].get(base_name)
                if not moved and base_name in _PROPOSED_FILE_FALLBACKS:
                    moved = scan["basename_to_repo_rel"].get(_PROPOSED_FILE_FALLBACKS[base_name])
                if moved:
                    own["proposed_file"] = moved
                    own["module"] = _module_from_repo_file(moved)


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


def _render_csv(entries: list[dict[str, Any]]) -> str:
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
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fields)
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
    return buf.getvalue()


def _write_csv(entries: list[dict[str, Any]]) -> None:
    with REGISTRY_CSV.open("w", encoding="utf-8", newline="") as handle:
        handle.write(_render_csv(entries))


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
        f"# Jaeger Modular Architecture (JMA) — {len(JMA_DOMAINS)} Domains & {len(reg['packages'])} Packages",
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


def _compute_refreshed_registry(
    reg: dict[str, Any],
    *,
    update_revision: bool = True,
) -> dict[str, Any]:
    refreshed = copy.deepcopy(reg)
    scan = _scan_gateway_sources()
    packages, edges = _scan_packages()
    if update_revision:
        head = _git_head_short()
        if head != "unknown":
            refreshed["revision"] = head
        elif not refreshed.get("revision") or refreshed.get("revision") == "unknown":
            refreshed["revision"] = "4384b7bb8"
    refreshed["domains"] = list(JMA_DOMAINS)
    refreshed["packages"] = packages
    refreshed["dependency_edges"] = edges
    refreshed["stub_artifact"] = "docs/api/jr_stub_manifest.json"
    ext_json = API_DIR / "extensions.json"
    if ext_json.is_file():
        ext_doc = json.loads(ext_json.read_text(encoding="utf-8"))
        refreshed["extension_registries"] = [
            {
                "id": str(ext.get("id") or ""),
                "package": str(ext.get("package") or ""),
                "path": "docs/api/extensions.json",
                "contracts_count": len(ext.get("contracts") or []),
            }
            for ext in ext_doc.get("extensions") or []
            if isinstance(ext, dict)
        ]
    refreshed["regeneration"] = "python3 scripts/refresh_api_registry.py"

    summary: dict[str, dict[str, int]] = {}
    for entry in refreshed["entries"]:
        status = _classify_entry(entry, scan)
        entry["repo_status"] = status
        _reconcile_ownership(entry, scan)
        surf_bucket = summary.setdefault(entry["surface"], {})
        surf_bucket[status] = surf_bucket.get(status, 0) + 1
    refreshed["repo_summary"] = summary
    return refreshed


def validate(
    reg: dict[str, Any],
    stubs_doc: dict[str, Any],
    *,
    check_drift: bool = False,
) -> list[str]:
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
    disk_pkgs = sorted(
        p.name for p in PACKAGES_DIR.iterdir() if p.is_dir() and p.name.startswith("jaeger-")
    )
    reg_pkgs = sorted(str(p.get("package") or "") for p in (reg.get("packages") or []))
    if reg_pkgs != disk_pkgs:
        missing = sorted(set(disk_pkgs) - set(reg_pkgs))
        phantom = sorted(set(reg_pkgs) - set(disk_pkgs))
        errors.append(
            f"packages mismatch with disk: missing={missing}, phantom={phantom}"
        )
    unmapped = sorted(set(disk_pkgs) - set(PACKAGE_DOMAIN_MAP))
    if unmapped:
        errors.append(f"packages missing from PACKAGE_DOMAIN_MAP: {unmapped}")
    pkg_domains = {p["domain"] for p in reg.get("packages") or []}
    missing_domains = set(JMA_DOMAINS) - pkg_domains
    if missing_domains:
        errors.append(f"domains without packages: {sorted(missing_domains)}")

    rev_ok, rev_err = _git_revision_is_valid_ancestor(str(reg.get("revision") or ""))
    if not rev_ok:
        errors.append(f"invalid revision: {rev_err}")

    missing_files: list[str] = []
    missing_proposed_files: list[str] = []
    verified_mismatches: list[str] = []
    for entry in entries:
        own = entry.get("ownership") or {}
        own_file = own.get("file")
        if own_file and not (REPO_ROOT / str(own_file)).is_file():
            missing_files.append(f"{entry['surface']} {entry['name']} -> {own_file}")
        proposed_file = own.get("proposed_file")
        if proposed_file and not (REPO_ROOT / str(proposed_file)).is_file():
            missing_proposed_files.append(f"{entry['surface']} {entry['name']} -> {proposed_file}")
        expected_verified = str(entry.get("verification_level") or "") in _VERIFIED_LEVELS
        if bool(entry.get("verified")) != expected_verified:
            verified_mismatches.append(
                f"{entry['surface']} {entry['name']} (verified={entry.get('verified')}, level={entry.get('verification_level')})"
            )
    if missing_files:
        sample = ", ".join(missing_files[:10])
        errors.append(
            f"{len(missing_files)} ownership.file path(s) do not exist on disk (e.g. {sample})"
        )
    if missing_proposed_files:
        sample = ", ".join(missing_proposed_files[:10])
        errors.append(
            f"{len(missing_proposed_files)} ownership.proposed_file path(s) do not exist on disk (e.g. {sample})"
        )
    if verified_mismatches:
        sample = ", ".join(verified_mismatches[:10])
        errors.append(
            f"{len(verified_mismatches)} entry verified/verification_level mismatch(es) (e.g. {sample})"
        )

    stub_by_id = {s["id"]: s["name"] for s in stubs_doc.get("stubs") or []}
    reg_stubs = {e["stub_id"]: e["name"] for e in entries if e.get("stub_id")}
    if reg_stubs != stub_by_id:
        errors.append(f"stub manifest mismatch: reg={len(reg_stubs)} vs manifest={len(stub_by_id)}")

    if check_drift:
        expected_reg = _compute_refreshed_registry(reg, update_revision=False)
        status_drifts: list[str] = []
        ownership_drifts: list[str] = []
        for cur, exp in zip(entries, expected_reg["entries"]):
            if cur.get("repo_status") != exp.get("repo_status"):
                status_drifts.append(
                    f"{cur['surface']} {cur['name']}: {cur.get('repo_status')} != {exp.get('repo_status')}"
                )
            if cur.get("ownership") != exp.get("ownership"):
                ownership_drifts.append(f"{cur['surface']} {cur['name']}")
        if status_drifts:
            sample = ", ".join(status_drifts[:10])
            errors.append(
                f"{len(status_drifts)} entry repo_status drift(s) vs source (e.g. {sample})"
            )
        if ownership_drifts:
            sample = ", ".join(ownership_drifts[:10])
            errors.append(
                f"{len(ownership_drifts)} entry ownership drift(s) vs source (e.g. {sample})"
            )
        established_drifts: list[str] = []
        scan = _scan_gateway_sources()
        for cur in entries:
            drift = _established_owner_drift(cur, scan)
            if drift:
                established_drifts.append(drift)
        if established_drifts:
            sample = ", ".join(established_drifts[:10])
            errors.append(
                f"{len(established_drifts)} established ownership drift(s) vs source (e.g. {sample})"
            )
        if reg.get("repo_summary") != expected_reg.get("repo_summary"):
            errors.append("repo_summary drifted from source scan")
        if reg.get("packages") != expected_reg.get("packages"):
            errors.append("packages metadata drifted from disk")
        if reg.get("dependency_edges") != expected_reg.get("dependency_edges"):
            errors.append("dependency_edges drifted from pyproject.toml declarations")
        if not REGISTRY_CSV.is_file():
            errors.append(f"missing CSV export: {REGISTRY_CSV}")
        else:
            with REGISTRY_CSV.open("r", encoding="utf-8", newline="") as handle:
                actual_csv = handle.read()
            expected_csv = _render_csv(entries)
            if actual_csv != expected_csv:
                errors.append("docs/api/registry.csv drifted from docs/api/registry.json")

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Validate registry without writing files.")
    args = parser.parse_args()

    reg = json.loads(REGISTRY_JSON.read_text(encoding="utf-8"))
    stubs_doc = json.loads(STUBS_JSON.read_text(encoding="utf-8"))
    if args.check:
        errs = validate(reg, stubs_doc, check_drift=True)
        if errs:
            print("INVALID:")
            for err in errs:
                print(" -", err)
            return 1
        print("OK:", reg["counts"], "revision:", reg.get("revision"))
        return 0

    reg = _compute_refreshed_registry(reg, update_revision=True)

    errs = validate(reg, stubs_doc, check_drift=False)
    if errs:
        print("INVALID AFTER REFRESH:")
        for err in errs:
            print(" -", err)
        return 1

    REGISTRY_JSON.write_text(json.dumps(reg, indent=2) + chr(10), encoding="utf-8")
    _write_csv(reg["entries"])
    _write_domains_md(reg)
    _write_module_index_md(reg)
    print("Refreshed docs/api/ at revision", reg["revision"])
    print("Summary:", json.dumps(reg["repo_summary"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
