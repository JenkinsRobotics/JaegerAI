#!/usr/bin/env python3
"""JaegerAI Cross-Platform Reproducible Installer (Windows, macOS, Linux).

Creates the external virtual environment outside the repo (~/.jaeger/venv or
~/.jaeger/core-venv), installs selected standalone packages in editable mode,
seeds starter skills, optionally builds the external WebUI bundle, and runs
`scripts/doctor.py`.

Usage:
    python scripts/setup.py [--profile core|business|companion|droid|full] [--venv PATH] [--skip-ui] [--dry-run]
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import venv
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

CORE_PKGS = (
    "jaeger-contracts",
    "jaeger-events",
    "jaeger-reliability",
    "jaeger-models",
    "jaeger-authority",
    "jaeger-memory",
    "jaeger-tools",
    "jaeger-lsp",
    "jaeger-checkpoints",
    "jaeger-loop",
    "jaeger-orchestration",
    "jaeger-skills",
    "jaeger-mcp",
    "jaeger-macos",
    "jaeger-cognition",
    "jaeger-avatar",
    "jaeger-evals",
    "jaeger-protocols",
    "jaeger-gateway",
)

BUSINESS_PKGS = (
    "jaeger-business",
    "jaeger-youtube",
    "jaeger-channels",
)

COMPANION_PKGS = (
    "jaeger-kokoro-tts",
    "jaeger-whisper-stt",
    "jaeger-realtime",
    "jaeger-vision",
    "jaeger-embodiment-minecraft",
)

DROID_PKGS = (
    "jaeger-droid",
    "jaeger-hardware",
)

PROFILE_PACKAGES: dict[str, tuple[str, ...]] = {
    "core": CORE_PKGS + BUSINESS_PKGS + ("jaeger-realtime", "jaeger-vision", "jaeger-embodiment-minecraft") + DROID_PKGS,
    "business": CORE_PKGS + BUSINESS_PKGS,
    "companion": CORE_PKGS + COMPANION_PKGS,
    "droid": CORE_PKGS + COMPANION_PKGS + DROID_PKGS,
    "full": CORE_PKGS + BUSINESS_PKGS + COMPANION_PKGS + DROID_PKGS,
}


def venv_binaries(venv_dir: Path) -> tuple[Path, Path]:
    if sys.platform == "win32":
        return venv_dir / "Scripts" / "python.exe", venv_dir / "Scripts" / "pip.exe"
    return venv_dir / "bin" / "python", venv_dir / "bin" / "pip"


def select_packages(profile: str) -> list[str]:
    if profile not in PROFILE_PACKAGES:
        raise ValueError(f"Unknown profile {profile!r}; expected one of: {', '.join(PROFILE_PACKAGES)}")
    return list(PROFILE_PACKAGES[profile])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", default="full", choices=tuple(PROFILE_PACKAGES.keys()))
    parser.add_argument("--venv", type=Path, default=None)
    parser.add_argument("--skip-ui", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    if sys.version_info < (3, 11):
        parser.error(f"JaegerAI requires Python 3.11+ (detected {sys.version.split()[0]}).")

    selected = select_packages(args.profile)
    env_venv = os.environ.get("JAEGER_VENV", "").strip()
    env_state = os.environ.get("JAEGER_STATE_DIR", "").strip()

    if args.profile == "core":
        venv_dir = args.venv or (Path(env_venv) if env_venv else Path.home() / ".jaeger" / "core-venv")
        state_dir = Path(env_state) if env_state else Path.home() / ".jaeger" / "core"
        ui_output = state_dir / "ui"
    else:
        venv_dir = args.venv or (Path(env_venv) if env_venv else Path.home() / ".jaeger" / "venv")
        state_dir = Path(env_state) if env_state else Path.home() / ".jaeger"
        ui_output = Path.home() / ".cache" / "jaeger" / "ui-rebuild-mainscreen"

    venv_dir = venv_dir.expanduser().resolve()
    state_dir = state_dir.expanduser().resolve()

    print(f"[jaeger-setup] OS:      {sys.platform}")
    print(f"[jaeger-setup] Repo:    {REPO_ROOT}")
    print(f"[jaeger-setup] Profile: {args.profile} ({len(selected)} modular packages)")
    print(f"[jaeger-setup] Venv:    {venv_dir}")

    if args.dry_run:
        print(f"[jaeger-setup] Would install: {' '.join(selected)}")
        return 0

    py_bin, pip_bin = venv_binaries(venv_dir)
    if not py_bin.is_file():
        print(f"[jaeger-setup] Creating virtual environment at {venv_dir}...")
        venv.EnvBuilder(with_pip=True, symlinks=sys.platform != "win32").create(venv_dir)

    env = {
        **os.environ,
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPYCACHEPREFIX": str((Path.home() / ".cache" / "jaeger" / "pycache").resolve()),
    }

    print("[jaeger-setup] Ensuring base runtime dependencies...")
    subprocess.run(
        [str(py_bin), "-m", "pip", "install", "-q", "aiohttp", "httpx", "pydantic", "pyyaml", "mcp"],
        check=True,
        env=env,
    )
    # Optional voice/ONNX acceleration (non-fatal if platform wheel unavailable)
    subprocess.run(
        [str(py_bin), "-m", "pip", "install", "-q", "onnxruntime"],
        check=False,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    pip_cmd = [str(py_bin), "-m", "pip", "install", "--no-deps", "--no-build-isolation", "-q"]
    for pkg in selected:
        pkg_dir = REPO_ROOT / "packages" / pkg
        if pkg_dir.is_dir():
            pip_cmd.extend(["-e", str(pkg_dir)])

    print(f"[jaeger-setup] Installing {len(selected)} standalone packages...")
    subprocess.run(pip_cmd, check=True, env=env)

    state_dir.mkdir(parents=True, exist_ok=True)
    print(f"[jaeger-setup] Seeding verified Day-1 starter skills into {state_dir / 'skills'}...")
    seed_code = (
        "from pathlib import Path; from jaeger_skills import ensure_starter_skills; "
        f"r = ensure_starter_skills(Path({str(state_dir / 'skills')!r})); "
        "print(f\"[jaeger-setup] Starter skills: {len(r['installed'])} installed, {len(r['skipped'])} existing\")"
    )
    subprocess.run([str(py_bin), "-B", "-c", seed_code], check=True, env=env)

    ui_src = REPO_ROOT / "jaeger_ai" / "interfaces" / "ui"
    if not args.skip_ui and ui_src.is_dir():
        npm_bin = shutil.which("npm")
        if npm_bin:
            print("[jaeger-setup] Building Studio React 19 UI externally...")
            if not (ui_src / "node_modules").is_dir():
                subprocess.run([npm_bin, "ci"], cwd=str(ui_src), check=True, env=env)
            ui_env = {**env, "JAEGER_UI_DEPENDENCIES": str(ui_src)}
            subprocess.run(
                [str(py_bin), "-B", str(ui_src / "scripts" / "build-external.py"), "--output-root", str(ui_output)],
                check=True,
                env=ui_env,
            )
        else:
            print("[jaeger-setup] npm not found on PATH; skipping UI build (pass --skip-ui to silence).")

    print("[jaeger-setup] Running jaeger doctor...")
    doc_env = {**env, "JAEGER_UI_DIR": str(ui_output / "dist")}
    subprocess.run([str(py_bin), "-B", str(REPO_ROOT / "scripts" / "doctor.py")], check=False, env=doc_env)

    launcher = ".\\jaeger.cmd" if sys.platform == "win32" else "./jaeger"
    print(f"[jaeger-setup] Done! Run: {launcher} doctor  |  {launcher} start  |  {launcher} open")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
