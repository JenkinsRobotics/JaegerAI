#!/usr/bin/env python3
"""Local-only release validation and semver release-notes generator for JaegerAI.

Validates version consistency and required community/licensing documents across
the repository, and builds semver release notes from real git history since the
last release tag. Strictly local and read-only unless --output is passed; never
creates tags, pushes commits, or publishes releases.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import tomllib
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")
CONVENTIONAL_RE = re.compile(r"^([a-z]+)(?:\(([^)]+)\))?!?:\s*(.+)$")

REQUIRED_DOCS = (
    "LICENSE",
    "NOTICE",
    "CONTRIBUTING.md",
    "SECURITY.md",
    "CODE_OF_CONDUCT.md",
    "CHANGELOG.md",
    "RELEASE-NOTES.md",
)

SECTION_MAP = {
    "feat": "Features",
    "fix": "Fixes",
    "perf": "Performance & Reliability",
    "security": "Security",
    "refactor": "Architecture & Refactors",
    "test": "Tests & CI",
    "ci": "Tests & CI",
    "docs": "Documentation & Licensing",
    "chore": "Maintenance & Tooling",
    "build": "Maintenance & Tooling",
}


@dataclass(frozen=True)
class ValidationReport:
    ok: bool
    canonical_version: str
    nexus_version: str
    package_versions: dict[str, str]
    errors: list[str]
    since_tag: str | None
    commit_count: int


def read_canonical_version(repo_root: Path) -> str:
    init_py = repo_root / "jaeger_ai" / "__init__.py"
    tree = ast.parse(init_py.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign):
            if any(isinstance(t, ast.Name) and t.id == "__version__" for t in node.targets):
                val = ast.literal_eval(node.value)
                if isinstance(val, str):
                    return val.strip()
    raise ValueError(f"Could not locate __version__ in {init_py}")


def read_package_versions(repo_root: Path) -> dict[str, str]:
    versions: dict[str, str] = {}
    for pyproj in sorted((repo_root / "packages").glob("jaeger-*/pyproject.toml")):
        data = tomllib.loads(pyproj.read_text(encoding="utf-8"))
        proj = data.get("project", {})
        name = str(proj.get("name") or pyproj.parent.name)
        ver = proj.get("version")
        if not ver and "version" in (proj.get("dynamic") or []):
            attr = (data.get("tool", {}).get("setuptools", {}).get("dynamic", {}).get("version") or {}).get("attr", "")
            if attr and "." in attr:
                mod_name, var_name = attr.rsplit(".", 1)
                mod_file = pyproj.parent / mod_name.replace(".", "/") / "__init__.py"
                if mod_file.is_file():
                    tree = ast.parse(mod_file.read_text(encoding="utf-8"))
                    for node in tree.body:
                        if isinstance(node, ast.Assign) and any(
                            isinstance(t, ast.Name) and t.id == var_name for t in node.targets
                        ):
                            ver = str(ast.literal_eval(node.value))
                            break
        versions[name] = str(ver or "MISSING")
    return versions


def find_latest_semver_tag(repo_root: Path) -> str | None:
    try:
        out = subprocess.check_output(
            ["git", "describe", "--tags", "--abbrev=0", "--match", "v[0-9]*.[0-9]*.[0-9]*"],
            cwd=repo_root,
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        if out:
            return out
    except subprocess.CalledProcessError:
        pass
    try:
        out = subprocess.check_output(
            ["git", "tag", "--list", "v[0-9]*.[0-9]*.[0-9]*", "--sort=-creatordate"],
            cwd=repo_root,
            text=True,
        )
    except subprocess.CalledProcessError:
        return None
    tags = [line.strip() for line in out.splitlines() if line.strip()]
    return tags[0] if tags else None


def collect_commits(repo_root: Path, since_tag: str | None) -> list[tuple[str, str]]:
    rev_range = f"{since_tag}..HEAD" if since_tag else "HEAD"
    out = subprocess.check_output(
        ["git", "log", rev_range, "--format=%h%x1f%s"],
        cwd=repo_root,
        text=True,
    )
    commits: list[tuple[str, str]] = []
    for line in out.splitlines():
        if "\x1f" in line:
            sha, subj = line.split("\x1f", 1)
            commits.append((sha.strip(), subj.strip()))
    return commits


def validate_release(repo_root: Path, since_tag: str | None = None) -> ValidationReport:
    errors: list[str] = []
    canonical = read_canonical_version(repo_root)
    if not SEMVER_RE.match(canonical):
        errors.append(f"Canonical version {canonical!r} in jaeger_ai/__init__.py is not valid semver")

    nexus_pkg = repo_root / "frontend" / "nexus" / "package.json"
    nexus_version = "MISSING"
    if nexus_pkg.is_file():
        nexus_version = str(json.loads(nexus_pkg.read_text(encoding="utf-8")).get("version") or "MISSING")
        if nexus_version != canonical:
            errors.append(f"frontend/nexus/package.json version {nexus_version!r} != canonical {canonical!r}")
    else:
        errors.append("Missing frontend/nexus/package.json")

    pkg_versions = read_package_versions(repo_root)
    for name, ver in sorted(pkg_versions.items()):
        if not SEMVER_RE.match(ver):
            errors.append(f"Package {name} has invalid/missing semver version: {ver!r}")

    for doc in REQUIRED_DOCS:
        if not (repo_root / doc).is_file():
            errors.append(f"Missing required community/release document: {doc}")

    rn = repo_root / "RELEASE-NOTES.md"
    if rn.is_file() and canonical not in rn.read_text(encoding="utf-8"):
        errors.append(f"RELEASE-NOTES.md does not reference canonical version {canonical!r}")

    cl = repo_root / "CHANGELOG.md"
    if cl.is_file() and canonical not in cl.read_text(encoding="utf-8"):
        errors.append(f"CHANGELOG.md does not contain an entry for canonical version {canonical!r}")

    tag = since_tag if since_tag is not None else find_latest_semver_tag(repo_root)
    commits = collect_commits(repo_root, tag)
    return ValidationReport(
        ok=len(errors) == 0,
        canonical_version=canonical,
        nexus_version=nexus_version,
        package_versions=pkg_versions,
        errors=errors,
        since_tag=tag,
        commit_count=len(commits),
    )


def render_release_notes(
    repo_root: Path,
    version: str,
    since_tag: str | None,
    commits: list[tuple[str, str]],
    *,
    max_per_section: int = 15,
) -> str:
    head_sha = subprocess.check_output(["git", "rev-parse", "--short=9", "HEAD"], cwd=repo_root, text=True).strip()
    grouped: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for sha, subj in commits:
        m = CONVENTIONAL_RE.match(subj)
        if m:
            section = SECTION_MAP.get(m.group(1), "Other Changes")
        else:
            section = "Other Changes"
        grouped[section].append((sha, subj))

    lines = [
        f"# JaegerAI v{version} Semver Release Notes (Local Draft)",
        "",
        f"- **Version:** {version}",
        f"- **Generated:** {date.today().isoformat()} (local-only; not tagged or published)",
        f"- **Revision:** {head_sha}",
        f"- **Commit Range:** {since_tag or 'root'}..{head_sha} ({len(commits)} commits)",
        "",
        "## Summary by Category",
        "",
    ]
    for section in (
        "Features",
        "Fixes",
        "Security",
        "Performance & Reliability",
        "Architecture & Refactors",
        "Tests & CI",
        "Documentation & Licensing",
        "Maintenance & Tooling",
        "Other Changes",
    ):
        items = grouped.get(section)
        if not items:
            continue
        lines.append(f"### {section} ({len(items)})")
        lines.append("")
        for sha, subj in items[:max_per_section]:
            lines.append(f"- {subj} ({sha})")
        if len(items) > max_per_section:
            lines.append(f"- ... and {len(items) - max_per_section} additional commits in git log")
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate JaegerAI release metadata and build local semver notes.")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--since", default=None, help="Override base git tag for release notes.")
    parser.add_argument("--check", action="store_true", help="Validate version consistency and required docs only.")
    parser.add_argument("--output", type=Path, default=None, help="Write generated release notes markdown to path.")
    parser.add_argument("--json", action="store_true", help="Emit validation summary as JSON.")
    args = parser.parse_args(argv)

    report = validate_release(args.repo_root, since_tag=args.since)
    if args.output is not None and report.ok:
        commits = collect_commits(args.repo_root, report.since_tag)
        notes = render_release_notes(args.repo_root, report.canonical_version, report.since_tag, commits)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(notes, encoding="utf-8")

    if args.json:
        print(json.dumps(asdict(report), indent=2))
    else:
        status = "PASS" if report.ok else "FAIL"
        print(
            f"[prepare_release] {status}: version={report.canonical_version}, "
            f"nexus={report.nexus_version}, packages={len(report.package_versions)}, "
            f"since={report.since_tag}, commits={report.commit_count}, errors={len(report.errors)}"
        )
        for err in report.errors:
            print(f"  - {err}")
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
