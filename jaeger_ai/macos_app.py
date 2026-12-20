"""Build and open the macOS host for the Gateway's shared WebUI."""

from __future__ import annotations

import hashlib
import logging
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
MACOS_APP_VERSION = "0.0.9-dev"
_LSREGISTER = Path(
    "/System/Library/Frameworks/CoreServices.framework/Frameworks/"
    "LaunchServices.framework/Support/lsregister"
)
_LOG = logging.getLogger(__name__)


def _cached_binary_running(executable: Path) -> bool:
    if sys.platform != "darwin" or not shutil.which("pgrep"):
        return False
    try:
        proc = subprocess.run(
            ["pgrep", "-f", str(executable)],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        _LOG.debug("Could not check running cached macOS app %s: %s", executable, exc)
        return False
    return getattr(proc, "returncode", 1) == 0


def _prune_stale_cached_apps(cache: Path, keep_revision: str) -> None:
    """Unregister and remove superseded cached JaegerAI.app bundles sharing the bundle ID."""
    if not cache.is_dir():
        return
    for sibling in sorted(cache.iterdir()):
        if sibling.name == keep_revision or sibling.name.startswith(".") or not sibling.is_dir():
            continue
        stale_app = sibling / "JaegerAI.app"
        if not stale_app.is_dir():
            continue
        executable = stale_app / "Contents" / "MacOS" / "JaegerAI"
        if _cached_binary_running(executable):
            continue
        if sys.platform == "darwin" and _LSREGISTER.is_file():
            try:
                subprocess.run(
                    [str(_LSREGISTER), "-u", str(stale_app)],
                    capture_output=True,
                    text=True,
                    timeout=5.0,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                _LOG.debug("LaunchServices unregister skipped for %s: %s", stale_app, exc)
        shutil.rmtree(sibling, ignore_errors=True)


def build_app(gateway_url: str, cache: Path) -> Path:
    source = ROOT / "apps" / "macos"
    plist = plistlib.loads((source / "Info.plist").read_bytes())
    plist["JaegerGatewayURL"] = gateway_url
    # The 0.0.9-dev branch stamps the Mac app bundle as 0.0.9-dev. The product
    # version (jaeger_ai.__version__) stays 0.0.8 until 0.0.9 is cut, because
    # jaeger.toml and the gateway version must stay aligned with it.
    plist["CFBundleShortVersionString"] = MACOS_APP_VERSION
    plist["CFBundleVersion"] = MACOS_APP_VERSION
    info = plistlib.dumps(plist)
    sources = sorted(source.glob("*.swift"))
    icon = source / "AppIcon.icns"
    digest = hashlib.sha256(info)
    for file in sources:
        digest.update(file.name.encode())
        digest.update(hashlib.sha256(file.read_bytes()).digest())
    if icon.is_file():
        digest.update(b"AppIcon.icns")
        digest.update(hashlib.sha256(icon.read_bytes()).digest())
    revision = digest.hexdigest()[:16]
    destination = cache / revision
    app = destination / "JaegerAI.app"
    if (app / "Contents" / "MacOS" / "JaegerAI").is_file():
        _prune_stale_cached_apps(cache, revision)
        return app

    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".build-", dir=cache) as temp:
        staged = Path(temp) / app.name
        executable = staged / "Contents" / "MacOS" / "JaegerAI"
        executable.parent.mkdir(parents=True)
        (staged / "Contents" / "Info.plist").write_bytes(info)
        if icon.is_file():
            resources = staged / "Contents" / "Resources"
            resources.mkdir(parents=True, exist_ok=True)
            shutil.copy2(icon, resources / "AppIcon.icns")
        subprocess.run(["xcrun", "swiftc", "-O", *map(str, sources), "-o", str(executable)], check=True, timeout=180.0)
        subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(staged)], check=True, timeout=60.0)
        destination.mkdir(exist_ok=True)
        try:
            staged.rename(app)
        except OSError:
            if not (app / "Contents" / "MacOS" / "JaegerAI").is_file():
                raise
    _prune_stale_cached_apps(cache, revision)
    return app


def launch(gateway_url: str) -> int:
    if sys.platform != "darwin":
        print("The JaegerAI menu bar app requires macOS. Use ./jaeger open for the WebUI.", file=sys.stderr)
        return 2
    try:
        if installed_webui() is None:
            npm = shutil.which("npm")
            if npm is None:
                raise ValueError("Install Node.js and npm (https://nodejs.org), add them to PATH and retry ./jaeger app.")
            subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "build-webui.py")],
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
