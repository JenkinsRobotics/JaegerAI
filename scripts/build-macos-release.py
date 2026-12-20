#!/usr/bin/env python3
"""Build qualified JaegerAI 0.0.9 macOS Apple Silicon + Core release artifacts with SHA256SUMS.

Produces:
  - JaegerAI-<version>-macOS-AppleSilicon.zip (native JaegerAI.app + Install Jaeger AI.command + prebuilt UI + wheels)
  - jaeger-core-<version>.zip (portable Core wheels via scripts/build-core.py)
  - RELEASE-NOTES.md
  - KNOWN-LIMITATIONS.md
  - SHA256SUMS

Packages an explicit set of built artifacts. Run the independent release checks before distribution.
"""

from __future__ import annotations

import argparse
import hashlib
import os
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

def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def build_macos_bundle(output_dir: Path, *, include_core: bool = True) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    version = __version__
    artifacts: dict[str, Path] = {}

    mac_zip = output_dir / f"JaegerAI-{version}-macOS-AppleSilicon.zip"
    with tempfile.TemporaryDirectory(prefix="jaeger-mac-release-") as tmp:
        stage = Path(tmp) / f"JaegerAI-{version}-macOS-AppleSilicon"
        stage.mkdir(parents=True)

        if sys.platform != "darwin" or os.uname().machine != "arm64":
            raise RuntimeError("Build the Mac release on an Apple Silicon Mac")
        dist = ROOT / "frontend/nexus/dist"
        if not (dist / "index.html").is_file() or any(p.is_symlink() for p in dist.rglob("*")):
            raise RuntimeError("Build the production Nexus UI before packaging")
        app = build_app("http://127.0.0.1:33418", Path(tmp) / "app-cache")
        shutil.copytree(app, stage / "JaegerAI.app", symlinks=True)
        for item in ("Install Jaeger AI.command", "LICENSE", "NOTICE",
                     "THIRD_PARTY_NOTICES.md", "RELEASE-NOTES.md", "KNOWN-LIMITATIONS.md",
                     "docs/release-0.0.9/INSTALL_AND_ROLLBACK.md"):
            shutil.copy2(ROOT / item, stage / Path(item).name)
        payload = stage / "payload"
        shutil.copytree(dist, payload / "web")
        shutil.copy2(ROOT / "scripts/install_mac.py", payload / "install_mac.py")
        names = subprocess.check_output([
            sys.executable, "-B", "scripts/setup.py", "--profile", "full", "--list-packages",
        ], cwd=ROOT, text=True).split()
        subprocess.run([
            sys.executable, "-B", "scripts/install-packages.py", "--no-install",
            "--no-build-isolation", "--wheel-dir", str(payload / "wheels"),
            *(str(ROOT / "packages" / name) for name in names), str(ROOT),
        ], cwd=ROOT, check=True)
        if len(list((payload / "wheels").glob("*.whl"))) != len(names) + 1:
            raise RuntimeError("Incomplete Mac wheel set")
        checks = [f"{_sha256(p)}  {p.relative_to(payload)}" for p in sorted(payload.rglob("*")) if p.is_file()]
        (payload / "SHA256SUMS").write_text("\n".join(checks) + "\n", encoding="utf-8")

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
    for p in sorted(artifacts.values()):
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
