"""Exercise the real frontend verification entry point with a disposable Bun stand-in."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
INSTALL = "install --frozen-lockfile --ignore-scripts"
TYPECHECK = "run typecheck"
SHARDS = [f"run test --shard={n}/4 --maxWorkers=3" for n in range(1, 5)]
BUILD = "run build"
STEPS = [INSTALL, TYPECHECK, *SHARDS, BUILD]


@pytest.fixture
def frontend(tmp_path):
    root = tmp_path / "checkout"
    for path in ("scripts/verify.sh", "scripts/build-webui.py", "jaeger_ai/webui.py"):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / path, root / path)
    (root / "jaeger_ai/__init__.py").touch()
    source = root / "frontend/web"
    desktop = source / "apps/desktop/src"
    (desktop / "plugins/hermes-bots").mkdir(parents=True)
    (desktop / "fonts").mkdir()
    (source / "LICENSE").write_text("workbench")
    (desktop / "plugins/hermes-bots/LICENSE").write_text("bots")
    for name in ("JetBrainsMono", "MonaSans", "Oswald"):
        (desktop / f"fonts/{name}-OFL.txt").write_text(name)
    cache = tmp_path / "cache"
    cache.mkdir()
    pointer = cache / "current"
    pointer.write_text("previous")
    tools = tmp_path / "tools/bin"
    tools.mkdir(parents=True)
    (tools / "python").symlink_to(sys.executable)
    bun = tools / "bun"
    bun.write_text(
        """#!/bin/sh
set -eu
case "$PWD" in "$JAEGER_UI_CACHE"/.build-*/source) ;; *) exit 47 ;; esac
if [ "$1" = install ]; then mkdir node_modules; else test -d node_modules; fi
step="$*"
if [ "$2" = build ]; then step='run build'; fi
echo "$step" >> "$JAEGER_UI_CACHE/log"
if [ "$step" = "$FAIL_STEP" ]; then exit 9; fi
if [ "$2" = build ]; then mkdir "$4"; echo verified > "$4/index.html"; fi
"""
    )
    bun.chmod(0o700)

    def run(fail="", *, verify=True):
        command = (
            ["bash", str(root / "scripts/verify.sh"), "frontend"]
            if verify
            else [
                sys.executable,
                "-B",
                str(root / "scripts/build-webui.py"),
            ]
        )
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
                "FAIL_STEP": fail,
            },
        )
        assert not (source / "node_modules").exists()
        assert not list(cache.glob(".build-*"))
        assert (cache / "log").exists(), result.stderr
        assert (result.returncode != 0) == bool(fail), result.stderr
        return (cache / "log").read_text().splitlines()

    return run, cache, pointer


@pytest.mark.parametrize("verify", [False, True])
def test_external_build_verifies_only_when_requested(frontend, verify):
    run, cache, pointer = frontend
    assert run(verify=verify) == (STEPS if verify else [INSTALL, BUILD])
    dist = cache / pointer.read_text().strip() / "dist"
    assert (dist / "index.html").read_text() == "verified\n"
    assert "JetBrainsMono" in (dist / "THIRD-PARTY-NOTICES.txt").read_text()


@pytest.mark.parametrize("step", STEPS)
def test_failed_gate_stops_before_promoting_an_unverified_build(frontend, step):
    run, cache, pointer = frontend
    assert run(step) == STEPS[: STEPS.index(step) + 1]
    assert pointer.read_text() == "previous"
    assert not list(cache.glob("web-*"))
