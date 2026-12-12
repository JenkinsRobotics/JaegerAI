"""Build and open the macOS host for the Gateway's shared WebUI."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import urllib.request

from .stack import stack_up
from .webui import installed_webui

ROOT = Path(__file__).resolve().parents[1]


def build_app(gateway_url: str, cache: Path) -> Path:
    from . import __version__

    source = ROOT / "apps" / "macos"
    plist = plistlib.loads((source / "Info.plist").read_bytes())
    plist["JaegerGatewayURL"] = gateway_url
    plist["CFBundleShortVersionString"] = __version__
    info = plistlib.dumps(plist)
    sources = sorted(source.glob("*.swift"))
    digest = hashlib.sha256(info)
    for file in sources:
        digest.update(file.name.encode())
        digest.update(hashlib.sha256(file.read_bytes()).digest())
    revision = digest.hexdigest()[:16]
    destination = cache / revision
    app = destination / "JaegerAI.app"
    if (app / "Contents" / "MacOS" / "JaegerAI").is_file():
        return app

    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".build-", dir=cache) as temp:
        staged = Path(temp) / app.name
        executable = staged / "Contents" / "MacOS" / "JaegerAI"
        executable.parent.mkdir(parents=True)
        (staged / "Contents" / "Info.plist").write_bytes(info)
        subprocess.run(["xcrun", "swiftc", "-O", *map(str, sources), "-o", str(executable)], check=True)
        subprocess.run(["codesign", "--sign", "-", str(staged)], check=True)
        destination.mkdir(exist_ok=True)
        try:
            staged.rename(app)
        except OSError:
            if not (app / "Contents" / "MacOS" / "JaegerAI").is_file():
                raise
    return app


def launch(gateway_url: str) -> int:
    if sys.platform != "darwin":
        print("The JaegerAI menu bar app requires macOS. Use ./jaeger open for the WebUI.", file=sys.stderr)
        return 2
    try:
        if installed_webui() is None:
            bun_dir = Path.home() / ".bun" / "bin"
            bun = shutil.which("bun") or bun_dir / "bun"
            if not Path(bun).is_file():
                raise ValueError("Install Bun from https://bun.sh, add it to PATH and retry ./jaeger app.")
            subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "build-webui.py")],
                env={**os.environ, "PATH": f"{Path(bun).parent}:{os.environ.get('PATH', '')}"},
                check=True,
            )
        status = stack_up(["gateway"])
        if not status["ok"]:
            raise ValueError(status["error"])
        with urllib.request.urlopen(gateway_url, timeout=5) as response:  # noqa: S310
            if response.headers.get_content_type() != "text/html":
                raise ValueError("The Gateway is running without the WebUI. Start the full install with ./jaeger start.")
        app = build_app(gateway_url, Path.home() / ".cache" / "jaeger" / "macos")
        subprocess.run(["open", str(app)], check=True)
        print(f"JaegerAI menu bar app opened. Browser: {gateway_url}")
        return 0
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"Could not open JaegerAI: {exc}", file=sys.stderr)
        return 1
