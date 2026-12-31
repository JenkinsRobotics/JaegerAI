#!/usr/bin/env python3
"""Strict commercial-OK offline license-consistency gate for JaegerAI.

Loads the single-source-of-truth SPDX policy from scripts/license_policy.json
(shared with packages/jaeger-skills/src/jaeger_skills/plugin_catalog.py and
scripts/check_assets_licenses.py).

Enforces:
1. Strict SPDX allowlist of permissive, commercial-OK licenses for code/deps.
2. CC-BY-4.0, CC-BY-3.0, and all CC-BY-NC/ND/SA variants are DENIED everywhere
   (code, plugins, model weights, and assets). OFL-1.1 is allowed for non-code
   font assets only.
3. LGPL (any version) is DENIED by default and allowed ONLY when the allowlist
   or manifest entry explicitly sets unmodified=true with a non-empty reason.
4. Explicitly denies espeak-ng, espeakng-loader, and phonemizer-fork by name.
5. Fails on GPL/AGPL, SSPL, BUSL, Elastic, Commons Clause, RAIL/OpenRAIL,
   Llama/Gemma/NVIDIA-style restricted model licenses, proprietary, custom,
   UNKNOWN, and missing licenses.
6. Full SPDX expression evaluation: parentheses, OR, AND, and WITH exceptions.
"""

from __future__ import annotations

import argparse
import importlib.metadata as importlib_metadata
import json
import re
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_POLICY = Path(__file__).resolve().parent / "license_policy.json"
DEFAULT_ALLOWLIST = Path(__file__).resolve().parent / "license_allowlist.json"

FIRST_PARTY_EXPECTED = "Apache-2.0"
_REQ_NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")
_TOKEN_RE = re.compile(r"\(|\)|\bAND\b|\bOR\b|\bWITH\b|[^\s()]+")


@dataclass(frozen=True)
class LicenseDecision:
    allowed: bool
    normalized: str
    category: str
    reason: str


@dataclass(frozen=True)
class Finding:
    scope: str
    target: str
    license: str
    category: str
    message: str


def normalize_pkg_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.strip().lower())


def load_policy(path: Path = DEFAULT_POLICY) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    code_map = {s.lower(): s for s in data["allowed_code_spdx"]}
    asset_map = {s.lower(): s for s in data.get("allowed_asset_only_spdx", [])}
    exc_map = {s.lower(): s for s in data.get("allowed_with_exceptions", [])}
    aliases = {k.lower(): v for k, v in data.get("spdx_aliases", {}).items()}
    denied = [(d["id"], re.compile(d["pattern"], re.IGNORECASE)) for d in data["denied_families"]]
    denied_pkgs = {normalize_pkg_name(n) for n in data.get("denied_packages", [])}
    return {
        "raw": data,
        "code_map": code_map,
        "asset_map": asset_map,
        "exc_map": exc_map,
        "aliases": aliases,
        "denied": denied,
        "denied_packages": denied_pkgs,
    }


def _classify_atom(
    atom: str,
    policy: dict[str, Any],
    *,
    allow_asset_licenses: bool,
    allow_unmodified_lgpl: bool = False,
) -> LicenseDecision:
    cleaned = " ".join(atom.strip().split())
    low = cleaned.lower()
    if low in policy["aliases"]:
        cleaned = policy["aliases"][low]
        low = cleaned.lower()

    if low in policy["code_map"]:
        canon = policy["code_map"][low]
        return LicenseDecision(True, canon, "ok", f"Allowed commercial-OK permissive license ({canon})")

    if low in policy["asset_map"]:
        canon = policy["asset_map"][low]
        if allow_asset_licenses:
            return LicenseDecision(True, canon, "ok_asset", f"Allowed non-code asset license ({canon})")
        return LicenseDecision(
            False,
            canon,
            "asset_only_in_code",
            f"License {canon!r} is allowed for non-code assets only, not code",
        )

    for fam_id, pat in policy["denied"]:
        if pat.search(cleaned):
            if fam_id == "lgpl" and allow_unmodified_lgpl:
                return LicenseDecision(True, cleaned, "ok_lgpl_unmodified", f"Allowed unmodified LGPL dependency ({cleaned})")
            return LicenseDecision(False, cleaned or "UNKNOWN", fam_id, f"Denied license family ({fam_id}): {cleaned or 'UNKNOWN'!r}")

    return LicenseDecision(False, cleaned or "UNKNOWN", "unapproved", f"License not in commercial-OK allowlist: {cleaned or 'UNKNOWN'!r}")


def _parse_and_eval_spdx(
    expr: str,
    policy: dict[str, Any],
    *,
    allow_asset_licenses: bool,
    allow_unmodified_lgpl: bool = False,
) -> LicenseDecision:
    if " ; " in expr and not re.search(r"\b(?:AND|OR|WITH)\b", expr):
        parts = [p.strip() for p in expr.split(" ; ") if p.strip()]
        decisions = [
            _classify_atom(p, policy, allow_asset_licenses=allow_asset_licenses, allow_unmodified_lgpl=allow_unmodified_lgpl)
            for p in parts
        ]
        bad = [d for d in decisions if not d.allowed]
        if bad:
            return bad[0]
        return LicenseDecision(True, " AND ".join(d.normalized for d in decisions), "ok", "All classifiers allowed")

    low_whole = " ".join(expr.strip().split()).lower()
    if low_whole in policy["aliases"] or low_whole in policy["code_map"] or low_whole in policy["asset_map"]:
        return _classify_atom(
            expr, policy, allow_asset_licenses=allow_asset_licenses, allow_unmodified_lgpl=allow_unmodified_lgpl
        )

    if not re.search(r"[()]|\b(?:AND|OR|WITH)\b", expr):
        return _classify_atom(
            expr, policy, allow_asset_licenses=allow_asset_licenses, allow_unmodified_lgpl=allow_unmodified_lgpl
        )

    tokens = _TOKEN_RE.findall(expr)
    pos = 0

    def parse_or() -> LicenseDecision:
        nonlocal pos
        left = parse_and()
        branches = [left]
        while pos < len(tokens) and tokens[pos] == "OR":
            pos += 1
            branches.append(parse_and())
        if len(branches) == 1:
            return left
        allowed_branches = [b for b in branches if b.allowed]
        if allowed_branches:
            chosen = allowed_branches[0]
            return LicenseDecision(True, chosen.normalized, chosen.category, f"Allowed via OR branch ({chosen.normalized})")
        return LicenseDecision(False, expr, branches[0].category, f"No allowed branch in OR expression: {branches[0].reason}")

    def parse_and() -> LicenseDecision:
        nonlocal pos
        left = parse_primary()
        branches = [left]
        while pos < len(tokens) and tokens[pos] == "AND":
            pos += 1
            branches.append(parse_primary())
        if len(branches) == 1:
            return left
        for b in branches:
            if not b.allowed:
                return LicenseDecision(False, expr, b.category, f"Denied branch in AND expression: {b.reason}")
        return LicenseDecision(True, " AND ".join(b.normalized for b in branches), "ok", "All branches in AND expression allowed")

    def parse_primary() -> LicenseDecision:
        nonlocal pos
        if pos >= len(tokens):
            return LicenseDecision(False, expr, "unapproved", f"Malformed SPDX expression: {expr!r}")
        if tokens[pos] == "(":
            pos += 1
            inner = parse_or()
            if pos < len(tokens) and tokens[pos] == ")":
                pos += 1
            else:
                return LicenseDecision(False, expr, "unapproved", f"Unclosed '(' in SPDX expression: {expr!r}")
            return inner
        atom_tokens: list[str] = []
        while pos < len(tokens) and tokens[pos] not in ("(", ")", "AND", "OR", "WITH"):
            atom_tokens.append(tokens[pos])
            pos += 1
        base = " ".join(atom_tokens)
        base_dec = _classify_atom(
            base, policy, allow_asset_licenses=allow_asset_licenses, allow_unmodified_lgpl=allow_unmodified_lgpl
        )
        if pos < len(tokens) and tokens[pos] == "WITH":
            pos += 1
            if pos >= len(tokens):
                return LicenseDecision(False, expr, "unapproved", f"Missing exception after WITH in {expr!r}")
            exc = tokens[pos]
            pos += 1
            if not base_dec.allowed:
                return LicenseDecision(
                    False,
                    f"{base_dec.normalized} WITH {exc}",
                    base_dec.category,
                    f"Base license denied even with exception {exc!r}: {base_dec.reason}",
                )
            if exc.lower() not in policy["exc_map"]:
                return LicenseDecision(
                    False,
                    f"{base_dec.normalized} WITH {exc}",
                    "unapproved_exception",
                    f"Unapproved SPDX WITH exception: {exc!r}",
                )
            canon_exc = policy["exc_map"][exc.lower()]
            return LicenseDecision(
                True,
                f"{base_dec.normalized} WITH {canon_exc}",
                base_dec.category,
                f"Allowed license with approved exception ({canon_exc})",
            )
        return base_dec

    result = parse_or()
    if pos < len(tokens):
        return LicenseDecision(False, expr, "unapproved", f"Trailing tokens in SPDX expression: {expr!r}")
    return result


def evaluate_license(
    raw: str | None,
    policy: dict[str, Any] | None = None,
    *,
    allow_asset_licenses: bool = False,
    unmodified: bool = False,
) -> LicenseDecision:
    pol = policy if policy is not None else load_policy()
    if raw is None or not isinstance(raw, str):
        return LicenseDecision(False, "UNKNOWN", "proprietary_or_unknown", "Missing or non-string license declaration")
    cleaned = " ".join(raw.strip().split())
    if not cleaned:
        return LicenseDecision(False, "UNKNOWN", "proprietary_or_unknown", "Empty license declaration")
    return _parse_and_eval_spdx(
        cleaned,
        pol,
        allow_asset_licenses=allow_asset_licenses,
        allow_unmodified_lgpl=bool(unmodified),
    )


def load_allowlist(path: Path, policy: dict[str, Any] | None = None) -> dict[str, dict[str, dict[str, Any]]]:
    pol = policy if policy is not None else load_policy()
    data = json.loads(path.read_text(encoding="utf-8"))
    out: dict[str, dict[str, dict[str, Any]]] = {
        "vendored_packages": {},
        "python_packages": {},
        "npm_packages": {},
    }
    for section in out:
        raw = data.get(section, {})
        if not isinstance(raw, dict):
            raise ValueError(f"Allowlist section {section!r} must be an object")
        for key, entry in raw.items():
            if (
                not isinstance(entry, dict)
                or not str(entry.get("reason", "")).strip()
                or not str(entry.get("license", "")).strip()
            ):
                raise ValueError(f"Allowlist entry {section}.{key} must include non-empty 'license' and 'reason'")
            norm_key = key if section == "vendored_packages" else normalize_pkg_name(key)
            if norm_key in pol["denied_packages"]:
                raise ValueError(f"Allowlist entry {section}.{key} is explicitly denied by policy")
            lic_str = str(entry["license"]).strip()
            is_unmodified = entry.get("unmodified") is True
            dec = evaluate_license(lic_str, pol, allow_asset_licenses=False, unmodified=is_unmodified)
            if not dec.allowed:
                raise ValueError(
                    f"Allowlist entry {section}.{key} cannot pass disallowed license {lic_str!r} "
                    f"(LGPL requires unmodified=true; GPL/AGPL/CC-BY never allowed): {dec.reason}"
                )
            out[section][norm_key] = {
                "license": dec.normalized,
                "reason": str(entry["reason"]).strip(),
                "unmodified": is_unmodified,
            }
    return out


def _extract_pyproject_license(project: dict) -> str:
    lic = project.get("license")
    if isinstance(lic, str):
        return lic.strip()
    if isinstance(lic, dict):
        return str(lic.get("text") or lic.get("file") or "").strip()
    return ""


def check_first_party_pyprojects(repo_root: Path) -> list[Finding]:
    findings: list[Finding] = []
    candidates = [repo_root / "pyproject.toml"] + sorted((repo_root / "packages").glob("jaeger-*/pyproject.toml"))
    for path in candidates:
        if not path.is_file():
            continue
        rel = path.relative_to(repo_root).as_posix()
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        lic = _extract_pyproject_license(data.get("project", {}))
        if lic != FIRST_PARTY_EXPECTED:
            findings.append(
                Finding(
                    scope="pyproject",
                    target=rel,
                    license=lic or "MISSING",
                    category="first_party_mismatch",
                    message=f"Expected project.license == {FIRST_PARTY_EXPECTED!r}, found {lic or 'MISSING'!r}",
                )
            )
    return findings


def check_package_jsons(
    repo_root: Path,
    allowlist: dict[str, dict[str, dict[str, Any]]],
    policy: dict[str, Any],
) -> list[Finding]:
    findings: list[Finding] = []
    vendored = allowlist["vendored_packages"]
    for path in sorted(repo_root.rglob("package.json")):
        if any(part in {"node_modules", ".git", "dist", "build", ".worktrees"} for part in path.parts):
            continue
        rel = path.relative_to(repo_root).as_posix()
        data = json.loads(path.read_text(encoding="utf-8"))
        lic = str(data.get("license") or "").strip()
        if rel in vendored:
            dec = evaluate_license(
                lic, policy, allow_asset_licenses=False, unmodified=bool(vendored[rel].get("unmodified"))
            )
            if not dec.allowed:
                findings.append(
                    Finding(
                        scope="vendored_package_json",
                        target=rel,
                        license=lic or "MISSING",
                        category=dec.category,
                        message=f"Vendored package has non-permissive or missing license: {dec.reason}",
                    )
                )
            continue
        if lic != FIRST_PARTY_EXPECTED:
            findings.append(
                Finding(
                    scope="package_json",
                    target=rel,
                    license=lic or "MISSING",
                    category="first_party_mismatch",
                    message=f"Expected license == {FIRST_PARTY_EXPECTED!r}, found {lic or 'MISSING'!r}",
                )
            )
        if data.get("private") is not True:
            findings.append(
                Finding(
                    scope="package_json",
                    target=rel,
                    license=lic or "MISSING",
                    category="not_private",
                    message="First-party workspace package.json must set private: true",
                )
            )
    return findings


def check_npm_lockfiles(
    repo_root: Path,
    allowlist: dict[str, dict[str, dict[str, Any]]],
    policy: dict[str, Any],
) -> tuple[int, list[Finding]]:
    findings: list[Finding] = []
    scanned = 0
    npm_allow = allowlist["npm_packages"]
    for path in sorted(repo_root.rglob("package-lock.json")):
        if any(part in {"node_modules", ".git", "dist", "build", ".worktrees"} for part in path.parts):
            continue
        rel = path.relative_to(repo_root).as_posix()
        data = json.loads(path.read_text(encoding="utf-8"))
        for pkg_path, entry in (data.get("packages") or {}).items():
            if not pkg_path or not isinstance(entry, dict):
                continue
            scanned += 1
            pkg_name = pkg_path.split("node_modules/")[-1]
            norm_name = normalize_pkg_name(pkg_name)
            lic = entry.get("license")
            lic_str = " OR ".join(str(x) for x in lic) if isinstance(lic, list) else str(lic or "").strip()
            if norm_name in policy["denied_packages"]:
                findings.append(
                    Finding("npm_lockfile", f"{rel}::{pkg_name}@{entry.get('version', '?')}", lic_str or "UNKNOWN", "denied_package", f"Package {pkg_name!r} is explicitly denied by policy")
                )
                continue
            allow_entry = npm_allow.get(norm_name)
            dec = evaluate_license(
                lic_str,
                policy,
                allow_asset_licenses=False,
                unmodified=bool(allow_entry and allow_entry.get("unmodified") is True),
            )
            if dec.allowed:
                continue
            if allow_entry and dec.category != "lgpl":
                continue
            findings.append(
                Finding(
                    scope="npm_lockfile",
                    target=f"{rel}::{pkg_name}@{entry.get('version', '?')}",
                    license=lic_str or "UNKNOWN",
                    category=dec.category,
                    message=dec.reason,
                )
            )
    return scanned, findings


def resolve_dist_license(dist: importlib_metadata.Distribution) -> str:
    meta = dist.metadata
    lic_expr = (meta.get("License-Expression") or "").strip()
    if lic_expr and lic_expr.lower() != "unknown":
        return lic_expr
    classifiers = [c for c in (meta.get_all("Classifier") or []) if c.startswith("License ::")]
    lic = (meta.get("License") or "").strip()
    if lic:
        lines = [l.strip() for l in lic.splitlines() if l.strip()]
        first_line = lines[0] if lines else ""
        if len(lines) == 1 and first_line.lower() != "unknown" and not first_line.lower().startswith("copyright"):
            return first_line
        if classifiers:
            return " ; ".join(classifiers)
        if first_line and first_line.lower() != "unknown":
            return first_line
    if classifiers:
        return " ; ".join(classifiers)
    return "UNKNOWN"


def _parse_requirements_roots(req_paths: Iterable[Path]) -> set[str]:
    roots: set[str] = set()
    for req_path in req_paths:
        for line in req_path.read_text(encoding="utf-8").splitlines():
            stripped = line.split("#", 1)[0].strip()
            if not stripped or stripped.startswith("-"):
                continue
            m = _REQ_NAME_RE.match(stripped)
            if m:
                roots.add(normalize_pkg_name(m.group(1)))
    return roots


def _closure_from_roots(
    dists_by_name: dict[str, importlib_metadata.Distribution],
    roots: set[str],
) -> set[str]:
    seen: set[str] = set()
    stack = list(roots)
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        dist = dists_by_name.get(cur)
        if not dist:
            continue
        for req in dist.requires or []:
            if "extra ==" in req or "extra==" in req:
                continue
            m = _REQ_NAME_RE.match(req)
            if m:
                dep = normalize_pkg_name(m.group(1))
                if dep not in seen and dep in dists_by_name:
                    stack.append(dep)
    return seen


def check_python_env(
    allowlist: dict[str, dict[str, dict[str, Any]]],
    policy: dict[str, Any],
    *,
    requirements_files: list[Path] | None = None,
) -> tuple[int, list[Finding]]:
    findings: list[Finding] = []
    py_allow = allowlist["python_packages"]
    dists_by_name: dict[str, importlib_metadata.Distribution] = {}
    for dist in importlib_metadata.distributions():
        name = dist.metadata.get("Name")
        if not name:
            continue
        dists_by_name[normalize_pkg_name(name)] = dist

    target_names = set(dists_by_name.keys())
    if requirements_files:
        roots = _parse_requirements_roots(requirements_files)
        target_names = _closure_from_roots(dists_by_name, roots)

    scanned = 0
    for norm_name in sorted(target_names):
        if norm_name.startswith("jaeger-"):
            continue
        dist = dists_by_name.get(norm_name)
        if not dist:
            continue
        scanned += 1
        lic = resolve_dist_license(dist)
        if norm_name in policy["denied_packages"]:
            findings.append(
                Finding(
                    scope="python_env",
                    target=f"{dist.metadata.get('Name')}=={dist.version}",
                    license=lic,
                    category="denied_package",
                    message=f"Package {dist.metadata.get('Name')!r} is explicitly denied by policy (license={lic!r})",
                )
            )
            continue
        allow_entry = py_allow.get(norm_name)
        dec = evaluate_license(
            lic,
            policy,
            allow_asset_licenses=False,
            unmodified=bool(allow_entry and allow_entry.get("unmodified") is True),
        )
        if dec.allowed:
            continue
        if allow_entry and dec.category != "lgpl":
            continue
        findings.append(
            Finding(
                scope="python_env",
                target=f"{dist.metadata.get('Name')}=={dist.version}",
                license=lic,
                category=dec.category,
                message=dec.reason,
            )
        )
    return scanned, findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify JaegerAI license metadata and dependency compliance offline.")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--policy", type=Path, default=DEFAULT_POLICY)
    parser.add_argument("--allowlist", type=Path, default=DEFAULT_ALLOWLIST)
    parser.add_argument("--scan-env", action="store_true", help="Also scan installed Python distributions via importlib.metadata.")
    parser.add_argument("--requirements", type=Path, action="append", default=[], help="Scope --scan-env to transitive closure of requirements file(s).")
    parser.add_argument("--json", action="store_true", help="Emit JSON summary.")
    args = parser.parse_args(argv)

    policy = load_policy(args.policy)
    allowlist = load_allowlist(args.allowlist, policy)
    findings: list[Finding] = []
    findings.extend(check_first_party_pyprojects(args.repo_root))
    findings.extend(check_package_jsons(args.repo_root, allowlist, policy))
    npm_scanned, npm_findings = check_npm_lockfiles(args.repo_root, allowlist, policy)
    findings.extend(npm_findings)

    py_scanned = 0
    if args.scan_env:
        py_scanned, py_findings = check_python_env(
            allowlist,
            policy,
            requirements_files=args.requirements or None,
        )
        findings.extend(py_findings)

    summary = {
        "ok": len(findings) == 0,
        "npm_scanned": npm_scanned,
        "python_env_scanned": py_scanned,
        "finding_count": len(findings),
        "findings": [asdict(f) for f in findings],
    }
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        status = "PASS" if summary["ok"] else "FAIL"
        print(
            f"[check_licenses] {status}: npm_lockfile_packages={npm_scanned}, "
            f"python_env_packages={py_scanned}, findings={len(findings)}"
        )
        for f in findings:
            print(f"  - [{f.scope}] {f.target}: {f.message}")
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
