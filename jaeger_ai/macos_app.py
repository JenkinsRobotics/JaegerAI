"""Build and open the macOS host for the Gateway's shared WebUI."""

from __future__ import annotations

import hashlib
import logging
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

from .stack import stack_up
from .webui import installed_webui

ROOT = Path(__file__).resolve().parents[1]
MACOS_APP_VERSION = "0.1.0"
_BUNDLE_ID = "com.jenkinsrobotics.jaeger.app"
_SIGN_IDENTITY_ENV = "JAEGER_MACOS_SIGN_IDENTITY"
_SIGN_IDENTITY_RE = re.compile(r"[0-9a-fA-F]{40}")
_SIGN_TIMESTAMP_ENV = "JAEGER_MACOS_SIGN_TIMESTAMP"
_FEED_URL_ENV = "JAEGER_MACOS_FEED_URL"
_PUBLIC_ED_KEY_ENV = "JAEGER_MACOS_PUBLIC_ED_KEY"
_DEV_ID_LINE_RE = re.compile(
    r'^\s*\d+\)\s+([0-9A-Fa-f]{40})\s+"(Developer ID Application:[^"]+)"\s*$'
)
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


def _resolve_sign_identity() -> str | None:
    raw = os.environ.get(_SIGN_IDENTITY_ENV)
    source = _SIGN_IDENTITY_ENV
    if raw is None:
        config_path = Path.home() / ".config" / "jaeger" / "macos-sign-identity"
        if not config_path.exists() and not config_path.is_symlink():
            return None
        raw = config_path.read_text(encoding="utf-8")
        source = str(config_path)
    identity = raw.strip()
    if not _SIGN_IDENTITY_RE.fullmatch(identity):
        raise ValueError(
            f"Malformed macOS signing identity in {source}: expected 40-hex certificate fingerprint"
        )
    return identity


def _verify_signed_app(app: Path, identity: str) -> None:
    requirement = f'=identifier "{_BUNDLE_ID}" and certificate leaf = H"{identity}"'
    subprocess.run(
        ["/usr/bin/codesign", "--verify", "--strict", "-R", requirement, str(app)],
        check=True,
        timeout=60.0,
    )


def detect_developer_id_identity() -> tuple[str, str] | None:
    """Return (fingerprint, name) for the first Developer ID Application identity, or None."""
    if sys.platform != "darwin":
        return None
    proc = subprocess.run(
        ["/usr/bin/security", "find-identity", "-v", "-p", "codesigning"],
        capture_output=True,
        text=True,
        timeout=15.0,
        check=False,
    )
    if proc.returncode != 0:
        _LOG.warning("security find-identity failed (rc=%s): %s", proc.returncode, proc.stderr.strip())
        return None
    for line in proc.stdout.splitlines():
        match = _DEV_ID_LINE_RE.match(line)
        if match:
            return (match.group(1).upper(), match.group(2))
    return None


def build_app(
    gateway_url: str,
    cache: Path,
    *,
    feed_url: str | None = None,
    public_ed_key: str | None = None,
    timestamp: bool | None = None,
) -> Path:
    source = ROOT / "apps" / "macos"
    plist = plistlib.loads((source / "Info.plist").read_bytes())
    if plist.get("CFBundleIdentifier") != _BUNDLE_ID:
        raise ValueError(
            f"Expected macOS bundle identifier {_BUNDLE_ID!r}, got {plist.get('CFBundleIdentifier')!r}"
        )
    identity = _resolve_sign_identity()
    plist["JaegerGatewayURL"] = gateway_url
    # The 0.0.9-dev branch stamps the Mac app bundle as 0.0.9-dev. The product
    # version (jaeger_ai.__version__) stays 0.0.8 until 0.0.9 is cut, because
    # jaeger.toml and the gateway version must stay aligned with it.
    plist["CFBundleShortVersionString"] = MACOS_APP_VERSION
    plist["CFBundleVersion"] = MACOS_APP_VERSION
    resolved_feed = (feed_url if feed_url is not None else os.environ.get(_FEED_URL_ENV, "")).strip()
    resolved_ed_key = (
        public_ed_key if public_ed_key is not None else os.environ.get(_PUBLIC_ED_KEY_ENV, "")
    ).strip()
    plist["SUFeedURL"] = resolved_feed
    plist["SUPublicEDKey"] = resolved_ed_key
    use_timestamp = (
        timestamp
        if timestamp is not None
        else os.environ.get(_SIGN_TIMESTAMP_ENV, "").strip().lower() in ("1", "true", "yes")
    )
    info = plistlib.dumps(plist)
    sources = sorted(source.glob("*.swift"))
    icon = source / "AppIcon.icns"
    alt_icons_dir = source / "Icons"
    alt_icons = sorted(alt_icons_dir.glob("*.png")) if alt_icons_dir.is_dir() else []
    digest = hashlib.sha256(info)
    for file in sources:
        digest.update(file.name.encode())
        digest.update(hashlib.sha256(file.read_bytes()).digest())
    if icon.is_file():
        digest.update(b"AppIcon.icns")
        digest.update(hashlib.sha256(icon.read_bytes()).digest())
    for alt in alt_icons:
        digest.update(alt.name.encode())
        digest.update(hashlib.sha256(alt.read_bytes()).digest())
    entitlements = (
        plistlib.dumps(
            {
                "com.apple.security.automation.apple-events": True,
                "com.apple.security.device.audio-input": True,
            },
            sort_keys=True,
        )
        if identity is not None
        else None
    )
    digest.update(b"sign-identity:")
    digest.update((identity.lower() if identity is not None else "-").encode())
    if entitlements is not None:
        digest.update(f"sign-options:runtime:ts={int(use_timestamp)}:v1:".encode())
        digest.update(hashlib.sha256(entitlements).digest())
    revision = digest.hexdigest()[:16]
    destination = cache / revision
    app = destination / "JaegerAI.app"
    if (app / "Contents" / "MacOS" / "JaegerAI").is_file():
        if identity is not None:
            _verify_signed_app(app, identity)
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
        if alt_icons:
            icons_dest = staged / "Contents" / "Resources" / "Icons"
            icons_dest.mkdir(parents=True, exist_ok=True)
            for alt in alt_icons:
                shutil.copy2(alt, icons_dest / alt.name)
        subprocess.run(["xcrun", "swiftc", "-O", *map(str, sources), "-o", str(executable)], check=True, timeout=180.0)
        dsym_path = Path(temp) / "JaegerAI.app.dSYM"
        dsymutil_bin = shutil.which("dsymutil")
        if dsymutil_bin:
            dsym_proc = subprocess.run(
                [dsymutil_bin, str(executable), "-o", str(dsym_path)],
                capture_output=True,
                text=True,
                timeout=60.0,
                check=False,
            )
            rc = getattr(dsym_proc, "returncode", 0)
            if rc != 0:
                stderr = getattr(dsym_proc, "stderr", "") or ""
                _LOG.debug("dsymutil skipped (rc=%s): %s", rc, stderr.strip())
        if identity is not None and entitlements is not None:
            entitlements_path = Path(temp) / "entitlements.plist"
            entitlements_path.write_bytes(entitlements)
            codesign_cmd = [
                "/usr/bin/codesign",
                "--force",
                "--deep",
                "--options",
                "runtime",
                *(["--timestamp"] if use_timestamp else []),
                "--entitlements",
                str(entitlements_path),
                "--sign",
                identity,
                str(staged),
            ]
        else:
            codesign_cmd = [
                "codesign",
                "--force",
                "--deep",
                "--sign",
                "-",
                str(staged),
            ]
        subprocess.run(codesign_cmd, check=True, timeout=60.0)
        if identity is not None:
            _verify_signed_app(staged, identity)
        destination.mkdir(exist_ok=True)
        if dsym_path.is_dir():
            dest_dsym = destination / "JaegerAI.app.dSYM"
            if dest_dsym.exists():
                shutil.rmtree(dest_dsym)
            shutil.move(str(dsym_path), str(dest_dsym))
        try:
            staged.rename(app)
        except OSError:
            if not (app / "Contents" / "MacOS" / "JaegerAI").is_file():
                raise
            if identity is not None:
                _verify_signed_app(app, identity)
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
        with urllib.request.urlopen(gateway_url, timeout=5) as response:
            if response.headers.get_content_type() != "text/html":
                raise ValueError("The Gateway is running without the WebUI. Start the full install with ./jaeger start.")
        app = build_app(gateway_url, Path.home() / ".cache" / "jaeger" / "macos")
        subprocess.run(["open", str(app)], check=True)
        print(f"JaegerAI menu bar app opened. Browser: {gateway_url}")
        return 0
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"Could not open JaegerAI: {exc}", file=sys.stderr)
        return 1