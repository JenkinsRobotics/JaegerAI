"""Build the portable JaegerAI backend without modifying a checkout."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

REPO = Path(__file__).resolve().parents[1]
# Core contains Hermes-derived backend modules. Ship the notices alongside
# the wheels without collecting any browser code, installed assets or caches.
# The Hermes MIT text moved to licenses/ when the Hermes-derived workbench
# (frontend/web) left the release; its Bots plugin notice left with it.
CORE_NOTICES = {
    "LICENSE": "LICENSE",
    "THIRD_PARTY_NOTICES.md": "THIRD_PARTY_NOTICES.md",
    "licenses/Hermes-Agent-MIT.txt": "licenses/Hermes-Agent-MIT.txt",
}
SOURCE_PATHS = ("pyproject.toml", "README.md", "MANIFEST.in", "jaeger_ai", "packages", *CORE_NOTICES)
PRIVATE_NAMES = {
    "credentials.json", "identity.json", "entity_identity.json", "owner_profile.json",
    "remote_hosts.json", "memory.md", "user.md", "secrets.env", "id_ed25519", "id_rsa",
}


def stage_tracked_sources(repo: Path, stage: Path) -> None:
    """Do not read untracked files, app state, or a developer's cached WebUI."""
    repo = repo.resolve()
    tracked = subprocess.check_output(["git", "ls-files", "-z", "--", *SOURCE_PATHS], cwd=repo)
    for name in tracked.split(b"\0"):
        if not name:
            continue
        rel = Path(os.fsdecode(name))
        src = repo / rel
        private = (
            rel.name.lower() in PRIVATE_NAMES
            or rel.name.lower() == ".env" or rel.name.lower().startswith(".env.")
            or any(part.startswith(".jaeger") for part in rel.parts)
            or rel.suffix.lower() in {".sqlite", ".sqlite3", ".db", ".pem", ".p12", ".pfx", ".key"}
        )
        if private:
            raise ValueError(f"Personal state or credentials must not be packaged: {rel}")
        if src.is_symlink() or not src.resolve().is_relative_to(repo) or not src.is_file():
            raise ValueError(f"Expected an ordinary tracked source file: {rel}")
        dest = stage / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)


def _stamp_staged_build_commit(repo: Path, stage: Path) -> None:
    info_path = stage / "jaeger_ai" / "_build_info.py"
    if not info_path.is_file() or not (repo / ".git").exists():
        return
    text = info_path.read_text(encoding="utf-8")
    if "$Format:%H$" not in text:
        return
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=3.0,
            check=False,
        )
    except OSError:
        return
    sha = proc.stdout.strip() if proc.returncode == 0 else ""
    if len(sha) >= 7:
        info_path.write_text(text.replace("$Format:%H$", sha, 1), encoding="utf-8")


def build(output: Path) -> Path:
    with tempfile.TemporaryDirectory(prefix="jaeger-core-build-") as temp:
        scratch = Path(temp)
        stage = scratch / "source"
        stage_tracked_sources(REPO, stage)
        _stamp_staged_build_commit(REPO, stage)
        for path in CORE_NOTICES:
            if not (stage / path).is_file() or not (stage / path).read_bytes().strip():
                raise ValueError(f"Missing or empty tracked release notice: {path}")
        # The portable distribution includes the pure-Python Gateway modules,
        # not the native Kokoro/Whisper engines or the macOS application.
        projects = [stage]
        optional_projects = {"jaeger-business", "jaeger-embodiment-minecraft"}
        for src in sorted((stage / "packages").glob("*/src")):
            if src.parent.name not in optional_projects and (src.parent / "pyproject.toml").is_file():
                projects.append(src.parent)
        wheels = scratch / "wheelhouse"
        subprocess.run([
            sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation",
            "--wheel-dir", str(wheels), *(str(p) for p in projects),
        ], check=True)

        artifacts = sorted(wheels.glob("*.whl"))
        root_wheel, = wheels.glob("jaeger_ai-*.whl")
        if len(artifacts) != len(projects) or any(not p.name.endswith("-none-any.whl") for p in artifacts):
            raise RuntimeError("Expected one platform-independent wheel per Core project.")
        with ZipFile(root_wheel) as wheel:
            if any(path.startswith(("jaeger_ai/interfaces/", "jaeger_ai/assets/shared-ui/",
                                    "jaeger_ai/assets/jaeger-ui/")) for path in wheel.namelist()):
                raise RuntimeError("The backend wheel must not include a frontend.")

        version = re.fullmatch(r"jaeger_ai-(.+)-py3-none-any\.whl", root_wheel.name)
        if version is None:
            raise RuntimeError(f"Unexpected root wheel: {root_wheel.name}")
        output.mkdir(parents=True, exist_ok=True)
        bundle = output / f"jaeger-core-{version[1]}.zip"
        with ZipFile(bundle, "w", compression=ZIP_DEFLATED, compresslevel=6) as archive:
            archive.write(REPO / "scripts/install-core.py", "install-core.py")
            for path, name in CORE_NOTICES.items():
                archive.write(stage / path, name)
            for wheel in artifacts:
                archive.write(wheel, f"wheelhouse/{wheel.name}")
        return bundle


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", required=True, type=Path)
    args = ap.parse_args()
    print(build(args.output.resolve()))


if __name__ == "__main__":
    main()
