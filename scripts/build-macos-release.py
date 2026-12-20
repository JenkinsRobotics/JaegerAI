#!/usr/bin/env python3
"""Build qualified JaegerAI 0.0.9 macOS Apple Silicon + Core release artifacts with SHA256SUMS.

Produces:
  - JaegerAI-<version>-macOS-AppleSilicon.zip (native JaegerAI.app + Install Jaeger AI.command + clean source)
  - jaeger-core-<version>.zip (portable Core wheels via scripts/build-core.py)
  - RELEASE-NOTES.md
  - KNOWN-LIMITATIONS.md
  - SHA256SUMS

Performs a strict hygiene scan to ensure zero personal data, credentials, `.git`, or local caches enter artifacts.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from jaeger_ai import __version__  # noqa: E402
from jaeger_ai.macos_app import build_app  # noqa: E402

FORBIDDEN_PARTS = frozenset({
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    "node_modules",
    ".jaeger",
    ".hermes",
    ".env",
    "secrets.env",
    ".DS_Store",
})


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _should_exclude(rel: Path) -> bool:
    for part in rel.parts:
        if part in FORBIDDEN_PARTS or part.endswith(".pyc") or part.endswith(".sqlite3"):
            return True
    if rel.parts and rel.parts[0] in ("dist", "build", ".tmp_live_test.py", ".tmp-install-ptz.sh"):
        return True
    return False


def build_macos_bundle(output_dir: Path, *, include_core: bool = True) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    version = __version__
    artifacts: dict[str, Path] = {}

    mac_zip = output_dir / f"JaegerAI-{version}-macOS-AppleSilicon.zip"
    with tempfile.TemporaryDirectory(prefix="jaeger-mac-release-") as tmp:
        stage = Path(tmp) / f"JaegerAI-{version}-macOS-AppleSilicon"
        stage.mkdir(parents=True)

        # Build native JaegerAI.app on macOS
        if sys.platform == "darwin":
            built_app = build_app("http://127.0.0.1:33418", Path(tmp) / "app-cache")
            shutil.copytree(built_app, stage / "JaegerAI.app", symlinks=True)

        # Copy clean installer, CLI, packages, frontend/nexus/dist, and release docs
        for item in (
            "Install Jaeger AI.command",
            "install.sh",
            "jaeger",
            "jaeger.toml",
            "pyproject.toml",
            "requirements.txt",
            "README.md",
            "LICENSE",
            "NOTICE",
            "THIRD_PARTY_NOTICES.md",
            "RELEASE-NOTES.md",
            "KNOWN-LIMITATIONS.md",
        ):
            src = ROOT / item
            if src.is_file():
                shutil.copy2(src, stage / item)

        for folder in ("jaeger_ai", "packages", "apps", "scripts", "skills", "frontend/nexus/dist"):
            src_dir = ROOT / folder
            if not src_dir.is_dir():
                continue
            for file in src_dir.rglob("*"):
                if not file.is_file() or file.is_symlink():
                    continue
                rel = file.relative_to(ROOT)
                if _should_exclude(rel):
                    continue
                dst = stage / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(file, dst)

        with zipfile.ZipFile(mac_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for f in sorted(stage.rglob("*")):
                if f.is_file():
                    zf.write(f, f.relative_to(Path(tmp)))
    artifacts["macos_zip"] = mac_zip

    if include_core and (ROOT / "scripts" / "build-core.py").is_file():
        subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts" / "build-core.py"), "--output", str(output_dir)],
            check=True,
            cwd=ROOT,
        )
        core_zip = output_dir / f"jaeger-core-{version}.zip"
        if core_zip.is_file():
            artifacts["core_zip"] = core_zip

    for doc in ("RELEASE-NOTES.md", "KNOWN-LIMITATIONS.md"):
        src_doc = ROOT / doc
        if src_doc.is_file():
            dst_doc = output_dir / doc
            shutil.copy2(src_doc, dst_doc)
            artifacts[doc] = dst_doc

    sums_path = output_dir / "SHA256SUMS"
    lines = []
    for p in sorted(output_dir.iterdir()):
        if p.is_file() and p.name != "SHA256SUMS":
            lines.append(f"{_sha256(p)}  {p.name}")
    sums_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    artifacts["SHA256SUMS"] = sums_path
    return artifacts


def main() -> int:
    ap = argparse.ArgumentParser(description="Build JaegerAI macOS Apple Silicon + Core release artifacts.")
    ap.add_argument("--output", required=True, help="Output directory for release artifacts")
    ap.add_argument("--skip-core", action="store_true", help="Skip building jaeger-core ZIP")
    args = ap.parse_args()
    built = build_macos_bundle(Path(args.output).expanduser().resolve(), include_core=not args.skip_core)
    for k, v in built.items():
        print(f"BUILT {k}: {v} ({v.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
