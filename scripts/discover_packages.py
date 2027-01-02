#!/usr/bin/env python3
"""Single source of truth for discovering standalone JaegerAI packages and test suites.

Used by both `scripts/verify.sh` and `.github/workflows/ci.yml` so local
verification and GitHub Actions CI always test the exact same package set.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
EXTRA_TEST_DIRS = ("dev/tests", "dev/benchmark", "tests")


def discover(repo_root: Path = REPO_ROOT) -> dict[str, list[str]]:
    """Return sorted repo-relative source and test directories for all `packages/jaeger-*`."""
    packages_dir = repo_root / "packages"
    src_paths: list[str] = []
    test_paths: list[str] = []
    package_names: list[str] = []

    if packages_dir.is_dir():
        for pkg in sorted(packages_dir.iterdir()):
            if not pkg.is_dir() or not pkg.name.startswith("jaeger-"):
                continue
            src = pkg / "src"
            tests = pkg / "tests"
            # Flat distributions (e.g. Kokoro) import from the package root.
            if not src.is_dir() and (pkg / pkg.name.replace("-", "_") / "__init__.py").is_file():
                src = pkg
            if src.is_dir():
                src_paths.append(src.relative_to(repo_root).as_posix())
                package_names.append(pkg.name)
            if tests.is_dir():
                test_paths.append(tests.relative_to(repo_root).as_posix())

    extra_tests = [d for d in EXTRA_TEST_DIRS if (repo_root / d).is_dir()]
    return {
        "packages": package_names,
        "src_paths": src_paths,
        "package_test_paths": test_paths,
        "all_test_paths": [*test_paths, *extra_tests],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--src-paths", action="store_true", help="Print sep-joined package src paths")
    group.add_argument("--test-paths", action="store_true", help="Print newline-separated test paths")
    group.add_argument("--json", action="store_true", help="Print full discovery metadata as JSON")
    parser.add_argument("--abs", action="store_true", dest="absolute", help="Emit absolute paths")
    parser.add_argument("--sep", default=os.pathsep, help="Separator for --src-paths (default: os.pathsep)")
    parser.add_argument("--include-root", action="store_true", help="Append repo root to --src-paths")
    parser.add_argument("--no-extra", action="store_true", help="Omit dev/tests, dev/benchmark, tests")
    args = parser.parse_args(argv)

    info = discover(REPO_ROOT)
    if args.json:
        print(json.dumps(info, indent=2))
        return 0

    def _fmt(rel: str) -> str:
        return str((REPO_ROOT / rel).resolve()) if args.absolute else rel

    if args.src_paths:
        paths = [_fmt(p) for p in info["src_paths"]]
        if args.include_root:
            paths.append(str(REPO_ROOT.resolve()) if args.absolute else ".")
        print(args.sep.join(paths))
        return 0

    key = "package_test_paths" if args.no_extra else "all_test_paths"
    for p in info[key]:
        print(_fmt(p))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
