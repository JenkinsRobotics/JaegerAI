#!/usr/bin/env python3
"""Offline license-consistency gate for JaegerAI.

Checks:
1. Every first-party pyproject.toml declares Apache-2.0.
2. Every first-party package.json declares Apache-2.0 and private=true
   (vendored third-party subtrees must be listed in scripts/license_allowlist.json
   with a non-empty reason and permissive license).
3. Every tracked package-lock.json has zero AGPL, GPL, LGPL (unless allowlisted),
   or unknown/unlicensed dependencies.
4. Optional --scan-env checks installed Python distributions offline via
   importlib.metadata (optionally scoped to the transitive dependency closure
   of a requirements file via --requirements).
"""

from __future__ import annotations

import argparse
import importlib.metadata as importlib_metadata
import json
import re
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ALLOWLIST = Path(__file__).resolve().parent / "license_allowlist.json"

FIRST_PARTY_EXPECTED = "Apache-2.0"

_AGPL_RE = re.compile(r"(?<![a-z0-9])agpl|affero", re.IGNORECASE)
_LGPL_RE = re.compile(
    r"(?<![a-z0-9])lgpl|lesser general public license|library or lesser general public license",
    re.IGNORECASE,
)
_GPL_RE = re.compile(r"(?<![a-z0-9])gpl|gnu general public license", re.IGNORECASE)
_UNKNOWN_VALUES = {
    "",
    "unknown",
    "none",
    "unlicensed",
    "proprietary",
    "see license",
    "see license in license",
}
_REQ_NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


@dataclass(frozen=True)
class Finding:
    scope: str
    target: str
    license: str
    category: str
    message: str


def normalize_pkg_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.strip().lower())


def load_allowlist(path: Path) -> dict[str, dict[str, dict[str, str]]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    out: dict[str, dict[str, dict[str, str]]] = {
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
            out[section][norm_key] = {
                "license": str(entry["license"]).strip(),
                "reason": str(entry["reason"]).strip(),
            }
    return out


def classify_license(raw: str) -> str:
    """Return 'ok', 'unknown', 'agpl', 'gpl', or 'lgpl'."""
    text = (raw or "").strip()
    low = text.lower()
    if low in _UNKNOWN_VALUES:
        return "unknown"
    # Handle SPDX OR expressions: if any disjunctive branch is clean ('ok'), allow it.
    if re.search(r"\s+OR\s+", text):
        branches = [b.strip(" ()") for b in re.split(r"\s+OR\s+", text) if b.strip()]
        branch_classes = [classify_license(b) for b in branches]
        if "ok" in branch_classes:
            return "ok"
        if "lgpl" in branch_classes:
            return "lgpl"
    if _AGPL_RE.search(text):
        return "agpl"
    cleaned_without_lgpl = _LGPL_RE.sub("", text)
    if _GPL_RE.search(cleaned_without_lgpl):
        return "gpl"
    if _LGPL_RE.search(text):
        return "lgpl"
    return "ok"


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


def check_package_jsons(repo_root: Path, allowlist: dict[str, dict[str, dict[str, str]]]) -> list[Finding]:
    findings: list[Finding] = []
    vendored = allowlist["vendored_packages"]
    for path in sorted(repo_root.rglob("package.json")):
        if any(part in {"node_modules", ".git", "dist", "build", ".worktrees"} for part in path.parts):
            continue
        rel = path.relative_to(repo_root).as_posix()
        data = json.loads(path.read_text(encoding="utf-8"))
        lic = str(data.get("license") or "").strip()
        if rel in vendored:
            cls = classify_license(lic)
            if cls != "ok":
                findings.append(
                    Finding(
                        scope="vendored_package_json",
                        target=rel,
                        license=lic or "MISSING",
                        category=cls,
                        message=f"Vendored package has non-permissive or missing license: {lic or 'MISSING'!r}",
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
    allowlist: dict[str, dict[str, dict[str, str]]],
    *,
    allow_lgpl: bool = False,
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
            lic = entry.get("license")
            lic_str = ", ".join(str(x) for x in lic) if isinstance(lic, list) else str(lic or "").strip()
            cls = classify_license(lic_str)
            if cls == "ok" or (cls == "lgpl" and allow_lgpl):
                continue
            if normalize_pkg_name(pkg_name) in npm_allow:
                continue
            findings.append(
                Finding(
                    scope="npm_lockfile",
                    target=f"{rel}::{pkg_name}@{entry.get('version', '?')}",
                    license=lic_str or "UNKNOWN",
                    category=cls,
                    message=f"Disallowed or unknown npm dependency license ({cls}): {lic_str or 'UNKNOWN'!r}",
                )
            )
    return scanned, findings


def resolve_dist_license(dist: importlib_metadata.Distribution) -> str:
    meta = dist.metadata
    lic_expr = (meta.get("License-Expression") or "").strip()
    if lic_expr and lic_expr.lower() not in _UNKNOWN_VALUES:
        return lic_expr
    lic = (meta.get("License") or "").strip()
    if lic:
        first_line = lic.splitlines()[0].strip()
        if first_line.lower() not in _UNKNOWN_VALUES:
            return first_line
    classifiers = [c for c in (meta.get_all("Classifier") or []) if c.startswith("License ::")]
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
    allowlist: dict[str, dict[str, dict[str, str]]],
    *,
    requirements_files: list[Path] | None = None,
    allow_lgpl: bool = False,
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
        cls = classify_license(lic)
        if cls == "ok" or (cls == "lgpl" and allow_lgpl):
            continue
        if norm_name in py_allow:
            continue
        findings.append(
            Finding(
                scope="python_env",
                target=f"{dist.metadata.get('Name')}=={dist.version}",
                license=lic,
                category=cls,
                message=f"Disallowed or unknown Python dependency license ({cls}): {lic!r}",
            )
        )
    return scanned, findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify JaegerAI license metadata and dependency compliance offline.")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--allowlist", type=Path, default=DEFAULT_ALLOWLIST)
    parser.add_argument(
        "--scan-env",
        action="store_true",
        help="Also scan installed Python distributions via importlib.metadata.",
    )
    parser.add_argument(
        "--requirements",
        type=Path,
        action="append",
        default=[],
        help="Scope --scan-env to transitive closure of requirements file(s).",
    )
    parser.add_argument(
        "--allow-lgpl",
        action="store_true",
        help="Allow LGPL dependencies without individual allowlist entries.",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON summary.")
    args = parser.parse_args(argv)

    allowlist = load_allowlist(args.allowlist)
    findings: list[Finding] = []
    findings.extend(check_first_party_pyprojects(args.repo_root))
    findings.extend(check_package_jsons(args.repo_root, allowlist))
    npm_scanned, npm_findings = check_npm_lockfiles(args.repo_root, allowlist, allow_lgpl=args.allow_lgpl)
    findings.extend(npm_findings)

    py_scanned = 0
    if args.scan_env:
        py_scanned, py_findings = check_python_env(
            allowlist,
            requirements_files=args.requirements or None,
            allow_lgpl=args.allow_lgpl,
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
