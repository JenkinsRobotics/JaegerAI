"""Build the Nexus WebUI in an external cache and atomically select the result.

Nexus (``frontend/nexus``) is the only web UI in the 0.0.8 release; the
Hermes-derived workbench that used to live under ``frontend/web`` is gone.
The build copies the sources into a temporary staging tree inside the cache
(so the development ``node_modules`` symlink never reaches the product),
installs dependencies from ``package-lock.json`` with ``npm ci``, runs
``npm run build`` and publishes the build to both locations by default.
CI uses --cache-only to leave the checkout untouched.

* ``<checkout>/frontend/nexus/dist`` — the default the Gateway reads for
  ``JAEGER_WEBUI_DIR``;
* ``<cache>/web-<id>/dist`` with a ``current`` pointer — the location that
  ``jaeger_ai.webui.installed_webui()`` hands to ``./jaeger start`` and
  ``./jaeger app``. The cache is ``JAEGER_UI_CACHE`` or ``~/.cache/jaeger/web``
  and must live outside the checkout.
"""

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

NEXUS = ROOT / "frontend" / "nexus"
DESIGN_TOKENS = ROOT / "packages" / "jaeger-design-tokens"
IGNORED = ("node_modules", "dist", ".git", "coverage", "test-results", "playwright-report")


def stage_source(stage: Path) -> Path:
    if not (NEXUS / "package-lock.json").is_file():
        raise ValueError(f"Missing Nexus lockfile: {NEXUS / 'package-lock.json'}")
    source = stage / "frontend" / "nexus"
    shutil.copytree(NEXUS, source, symlinks=True, ignore=shutil.ignore_patterns(*IGNORED))
    if DESIGN_TOKENS.is_dir():
        tokens_dst = stage / "packages" / "jaeger-design-tokens"
        shutil.copytree(
            DESIGN_TOKENS,
            tokens_dst,
            symlinks=True,
            ignore=shutil.ignore_patterns("node_modules", ".git"),
        )
    links = [path for path in stage.rglob("*") if path.is_symlink()]
    if links:
        raise ValueError(f"Symlinks must not reach the WebUI build: {links[0]}")
    return source


def publish(dist: Path, target: Path) -> None:
    """Replace ``target`` with ``dist`` without leaving a partially copied tree."""
    pending = target.with_name(f".{target.name}-{uuid.uuid4().hex}")
    shutil.copytree(dist, pending)
    previous = None
    if target.exists() or target.is_symlink():
        previous = target.with_name(f".{target.name}-old-{uuid.uuid4().hex}")
        os.replace(target, previous)
    os.replace(pending, target)
    if previous is not None:
        shutil.rmtree(previous, ignore_errors=True)


def build(*, verify: bool = False, cache_only: bool = False) -> tuple[Path, Path]:
    cache = webui_cache().resolve()
    if cache == ROOT or ROOT in cache.parents:
        raise ValueError("Jaeger WebUI builds must use a cache outside the checkout.")
    npm = shutil.which("npm")
    if npm is None:
        raise ValueError("The full install needs Node.js and npm. Use --profile core for the backend-only install.")
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".build-", dir=cache) as temp:
        stage = Path(temp)
        source = stage_source(stage)
        env = {
            **os.environ,
            # Keep npm's download cache with the WebUI cache, not in the home directory.
            "npm_config_cache": str(cache / "npm-cache"),
            "npm_config_update_notifier": "false",
        }

        def run(*args: str) -> None:
            subprocess.run([npm, *args], cwd=source, env=env, check=True)

        run("ci", "--ignore-scripts", "--no-audit", "--no-fund")
        if verify:
            run("test")
        run("run", "build")
        dist = source / "dist"
        if not (dist / "index.html").is_file():
            raise ValueError("The Nexus build did not produce an index.")
        if any(path.is_symlink() for path in dist.rglob("*")):
            raise ValueError("The Nexus build must not contain symlinks.")
        installed = cache / f"web-{uuid.uuid4().hex}"
        installed.mkdir()
        shutil.copytree(dist, installed / "dist")
        pointer = stage / "current"
        pointer.write_text(installed.name + "\n", encoding="utf-8")
        os.replace(pointer, cache / "current")
        if cache_only:
            return installed / "dist", installed / "dist"
        publish(dist, NEXUS / "dist")
    return installed / "dist", NEXUS / "dist"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--verify", action="store_true",
        help="Run the Nexus test suite (npm test) in the clean staging tree before building and activating.",
    )
    parser.add_argument(
        "--cache-only", action="store_true", help="Leave the checkout unchanged and use only the external build."
    )
    args = parser.parse_args()
    try:
        installed, webui_dir = build(verify=args.verify, cache_only=args.cache_only)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        print(f"Jaeger WebUI build failed: {error}", file=sys.stderr)
        return 1
    print(f"installed: {installed}")
    print(f"webui_dir: {webui_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
