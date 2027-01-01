"""Exercise the real Nexus build entry point with a disposable npm stand-in."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
INSTALL = "ci --ignore-scripts --no-audit --no-fund"
TEST = "test"
BUILD = "run build"
STEPS = [INSTALL, TEST, BUILD]


@pytest.fixture
def nexus(tmp_path):
    root = tmp_path / "checkout"
    for path in ("scripts/verify.sh", "scripts/build-webui.py", "jaeger_ai/webui.py"):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / path, root / path)
    (root / "jaeger_ai/__init__.py").touch()
    source = root / "frontend/nexus"
    (source / "src").mkdir(parents=True)
    (source / "package-lock.json").write_text("{}")
    (source / "src/main.tsx").write_text("export {}\n")
    # The development install is a symlink; it must never reach the build or the product.
    shared = tmp_path / "shared-install"
    shared.mkdir()
    (source / "node_modules").symlink_to(shared)
    cache = tmp_path / "cache"
    cache.mkdir()
    pointer = cache / "current"
    pointer.write_text("previous")
    tools = tmp_path / "tools/bin"
    tools.mkdir(parents=True)
    (tools / "python").symlink_to(sys.executable)
    npm = tools / "npm"
    npm.write_text(
        """#!/bin/sh
set -eu
case "$PWD" in "$JAEGER_UI_CACHE"/.build-*/source|"$JAEGER_UI_CACHE"/.build-*/frontend/nexus) ;; *) exit 47 ;; esac
test -L "$ROOT/frontend/nexus/node_modules"
if [ "$1" = ci ]; then mkdir node_modules; else test -d node_modules; fi
step="$*"
echo "$step" >> "$JAEGER_UI_CACHE/log"
if [ "$step" = "$FAIL_STEP" ]; then exit 9; fi
if [ "$step" = "run build" ]; then mkdir dist; echo verified > dist/index.html; fi
"""
    )
    npm.chmod(0o700)

    def run(fail="", *, verify=True, cache_only=False):
        command = (
            ["bash", str(root / "scripts/verify.sh"), "frontend"]
            if verify
            else [sys.executable, "-B", str(root / "scripts/build-webui.py")]
        )
        if cache_only:
            command.extend(["--verify", "--cache-only"])
        result = subprocess.run(
            command,
            check=False,
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=10,
            env={
                **os.environ,
                "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}",
                "JAEGER_VENV": str(tools.parent),
                "JAEGER_UI_CACHE": str(cache),
                "ROOT": str(root),
                "FAIL_STEP": fail,
            },
        )
        assert (result.returncode != 0) == bool(fail), result.stderr
        if not fail:
            assert result.stdout.startswith("installed: "), result.stderr
            target = cache / pointer.read_text().strip() if cache_only else source
            assert f"webui_dir: {target / 'dist'}" in result.stdout
        assert (source / "node_modules").is_symlink(), "the development symlink was replaced"
        assert not list(shared.iterdir()), "the shared development install was written"
        assert not list(cache.glob(".build-*"))
        assert (cache / "log").exists(), result.stderr
        assert (result.returncode != 0) == bool(fail), result.stderr
        return (cache / "log").read_text().splitlines()

    return run, cache, pointer, source


@pytest.mark.parametrize("verify", [False, True])
def test_external_build_verifies_only_when_requested(nexus, verify):
    run, cache, pointer, source = nexus
    assert run(verify=verify) == (STEPS if verify else [INSTALL, BUILD])
    dist = cache / pointer.read_text().strip() / "dist"
    assert (dist / "index.html").read_text() == "verified\n"
    assert pointer.read_text().strip() != "previous"
    assert (source / "dist/index.html").read_text() == "verified\n"
    assert not (source / "dist/node_modules").exists()


def test_ci_checks_external_dist_without_overwriting_checkout(nexus):
    run, cache, pointer, source = nexus
    (source / "dist").mkdir()
    index = source / "dist/index.html"
    index.write_text("existing")
    assert run(verify=False, cache_only=True) == STEPS
    assert index.read_text() == "existing"
    assert (cache / pointer.read_text().strip() / "dist/index.html").read_text() == "verified\n"


@pytest.mark.parametrize("step", STEPS)
def test_failed_gate_stops_before_promoting_an_unverified_build(nexus, step):
    run, cache, pointer, source = nexus
    assert run(step) == STEPS[: STEPS.index(step) + 1]
    assert pointer.read_text() == "previous"
    assert not list(cache.glob("web-*"))
    assert not (source / "dist").exists()
