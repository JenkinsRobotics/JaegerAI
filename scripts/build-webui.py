"""Build Jaeger WebUI in an external cache and atomically select the result."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from jaeger_ai.webui import webui_cache


def write_notices(source: Path, dist: Path) -> None:
    notices = [
        ("Hermes Agent workbench", source / "LICENSE"),
        ("Bots plugin", source / "apps/desktop/src/plugins/hermes-bots/LICENSE"),
    ]
    for family in ("JetBrainsMono", "MonaSans", "Oswald"):
        notices.append((family, source / f"apps/desktop/src/fonts/{family}-OFL.txt"))
    text = "\n\n".join(f"{name}\n\n{path.read_text(encoding='utf-8').strip()}" for name, path in notices)
    (dist / "THIRD-PARTY-NOTICES.txt").write_text(text + "\n", encoding="utf-8")


def build(*, verify: bool = False) -> Path:
    cache = webui_cache().resolve()
    if cache == ROOT or ROOT in cache.parents:
        raise ValueError("Jaeger WebUI builds must use a cache outside the checkout.")
    bun = shutil.which("bun")
    if bun is None:
        raise ValueError("The full install needs Bun. Use --profile core for the backend-only install.")
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".build-", dir=cache) as temp:
        stage = Path(temp)
        source = stage / "source"
        shutil.copytree(ROOT / "frontend" / "web", source, ignore=shutil.ignore_patterns(
            "node_modules", "dist", ".git", "coverage", "test-results", "playwright-report",
        ))
        env = {**os.environ, "BUN_INSTALL_CACHE_DIR": str(cache / "bun-cache")}

        def run(*args: str) -> None:
            subprocess.run([bun, *args], cwd=source, env=env, check=True)

        run("install", "--frozen-lockfile", "--ignore-scripts")
        if verify:
            run("run", "typecheck")
            # Keep one CI shard in memory at a time on developer machines.
            for shard in range(1, 5):
                run("run", "test", f"--shard={shard}/4", "--maxWorkers=3")
        dist = stage / "dist"
        run("run", "build", "--outDir", str(dist))
        if not (dist / "index.html").is_file():
            raise ValueError("The WebUI build did not produce an index.")
        write_notices(source, dist)
        installed = cache / f"web-{uuid.uuid4().hex}"
        installed.mkdir()
        os.replace(dist, installed / "dist")
        pointer = stage / "current"
        pointer.write_text(installed.name + "\n", encoding="utf-8")
        os.replace(pointer, cache / "current")
    return installed / "dist"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--verify", action="store_true",
        help="Run typechecking and tests in the clean staging tree before building and activating.",
    )
    args = parser.parse_args()
    try:
        print(build(verify=args.verify))
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        print(f"Jaeger WebUI build failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
