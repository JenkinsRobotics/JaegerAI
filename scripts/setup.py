#!/usr/bin/env python3
"""JaegerAI Cross-Platform Reproducible Installer (Windows, macOS, Linux).

Creates the external virtual environment outside the repo (~/.jaeger/venv or
~/.jaeger/core-venv), installs selected standalone packages from locally built wheels,
seeds starter skills and runs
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
import tempfile
import venv
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

CORE_PKGS = (
    "jaeger-contracts",
    "jaeger-status",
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
    "jaeger-acp",
    "jaeger-skills",
    "jaeger-mcp",
    "jaeger-macos",
    "jaeger-cognition",
    "jaeger-avatar",
    "jaeger-evals",
    "jaeger-protocols",
    "jaeger-gateway",
)

# The Gateway imports these adapters even when their features are disabled.
PORTABLE_PACKAGES = CORE_PKGS + (
    "jaeger-youtube",
    "jaeger-channels",
    "jaeger-realtime",
    "jaeger-vision",
    "jaeger-droid",
    "jaeger-hardware",
    "jaeger-wake",
    "jaeger-choreography",
    "jaeger-satellite",
    "jaeger-worldview",
)

COMPANION_PKGS = PORTABLE_PACKAGES + (
    "jaeger-kokoro-tts",
    "jaeger-whisper-stt",
    "jaeger-embodiment-minecraft",
)

PROFILE_PACKAGES: dict[str, tuple[str, ...]] = {
    "core": PORTABLE_PACKAGES,
    "business": PORTABLE_PACKAGES + ("jaeger-business",),
    "companion": COMPANION_PKGS,
    "droid": COMPANION_PKGS,
    "full": PORTABLE_PACKAGES + (
        "jaeger-business",
        "jaeger-embodiment-minecraft",
        "jaeger-finance",
        "jaeger-shopping",
        "jaeger-travel",
    ),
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
    parser.add_argument("--list-packages", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.list_packages:
        print(*select_packages(args.profile))
        return 0

    if not (3, 11) <= sys.version_info[:2] < (3, 13):
        parser.error(f"JaegerAI requires Python 3.11 or 3.12 (detected {sys.version.split()[0]}).")

    selected = select_packages(args.profile)
    env_venv = os.environ.get("JAEGER_VENV", "").strip()
    env_state = os.environ.get("JAEGER_STATE_DIR", "").strip()

    if args.profile == "core":
        venv_dir = args.venv or (Path(env_venv) if env_venv else Path.home() / ".jaeger" / "core-venv")
        state_dir = Path(env_state) if env_state else Path.home() / ".jaeger" / "core"
    else:
        venv_dir = args.venv or (Path(env_venv) if env_venv else Path.home() / ".jaeger" / "venv")
        state_dir = Path(env_state) if env_state else Path.home() / ".jaeger"

    venv_dir = venv_dir.expanduser().resolve()
    state_dir = state_dir.expanduser().resolve()

    print(f"[jaeger-setup] OS:      {sys.platform}")
    print(f"[jaeger-setup] Repo:    {REPO_ROOT}")
    print(f"[jaeger-setup] Profile: {args.profile} ({len(selected)} modular packages)")
    print(f"[jaeger-setup] Venv:    {venv_dir}")

    if args.dry_run:
        print(f"[jaeger-setup] Would install: {' '.join(selected)}")
        return 0

    if args.profile == "full" and not args.skip_ui and not shutil.which("npm"):
        parser.error("Install Node.js and npm (https://nodejs.org), put npm on PATH and retry, or pass --skip-ui for the backend only.")

    py_bin, _ = venv_binaries(venv_dir)
    if not py_bin.is_file():
        print(f"[jaeger-setup] Creating virtual environment at {venv_dir}...")
        venv.EnvBuilder(with_pip=True, symlinks=sys.platform != "win32").create(venv_dir)

    env = {
        **os.environ,
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPYCACHEPREFIX": str((Path.home() / ".cache" / "jaeger" / "pycache").resolve()),
    }

    # An interrupted venv creation can leave a valid interpreter without pip.
    if subprocess.run([str(py_bin), "-m", "pip", "--version"], check=False, capture_output=True, env=env).returncode:
        print(f"[jaeger-setup] Restoring pip in {venv_dir}...")
        subprocess.run([str(py_bin), "-m", "ensurepip", "--upgrade"], check=True, env=env)

    print("[jaeger-setup] Ensuring base runtime dependencies...")
    setuptools = "setuptools>=83" if args.profile in ("companion", "droid") else "setuptools>=68"
    subprocess.run(
        [str(py_bin), "-m", "pip", "install", "-q", setuptools, "wheel", "aiohttp", "httpx", "pydantic", "pyyaml", "mcp"],
        check=True,
        env=env,
    )
    print(f"[jaeger-setup] Installing {len(selected)} standalone packages + jaeger-ai...")
    package_dirs = [str(REPO_ROOT / "packages" / pkg) for pkg in selected] + [str(REPO_ROOT)]
    with tempfile.TemporaryDirectory(prefix="jaeger-setup-wheels-") as temp:
        subprocess.run(
            [str(py_bin), "-B", str(REPO_ROOT / "scripts" / "install-packages.py"), "--no-install",
             "--no-build-isolation", "--wheel-dir", temp, *package_dirs],
            check=True, env=env,
        )
        wheels = [str(wheel) for wheel in sorted(Path(temp).glob("*.whl"))]
        install = [str(py_bin), "-m", "pip", "install", "-q"]
        subprocess.run([*install, *wheels], check=True, env=env)
        # Source updates can keep the same version. Refresh only our wheels.
        subprocess.run([*install, "--force-reinstall", "--no-deps", *wheels], check=True, env=env)

    state_dir.mkdir(parents=True, exist_ok=True)
    print(f"[jaeger-setup] Seeding verified Day-1 starter skills into {state_dir / 'skills'}...")
    seed_code = (
        "from pathlib import Path; from jaeger_skills import ensure_starter_skills; "
        f"r = ensure_starter_skills(Path({str(state_dir / 'skills')!r})); "
        "print(f\"[jaeger-setup] Starter skills: {len(r['installed'])} installed, {len(r['skipped'])} existing\")"
    )
    subprocess.run([str(py_bin), "-B", "-c", seed_code], check=True, env=env)

    if args.profile == "full" and not args.skip_ui:
        subprocess.run([str(py_bin), "-B", str(REPO_ROOT / "scripts" / "build-webui.py")], check=True, env=env)

    print("[jaeger-setup] Running jaeger doctor...")
    subprocess.run([str(py_bin), "-B", str(REPO_ROOT / "scripts" / "doctor.py")], check=True, env=env)

    launcher = ".\\jaeger.cmd" if sys.platform == "win32" else "./jaeger"
    print(f"[jaeger-setup] Done! Run: {launcher} doctor  |  {launcher} start")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("[jaeger-setup] Setup interrupted. Please retry the same install command.", file=sys.stderr)
        raise SystemExit(130) from None
    except subprocess.CalledProcessError as exc:
        print("[jaeger-setup] Setup incomplete. Fix the error above and retry the same install command.", file=sys.stderr)
        raise SystemExit(exc.returncode) from None
