"""Stage Jaeger's iOS project privately and verify the app and both extensions."""
from __future__ import annotations

import ipaddress
import json
import plistlib
import re
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

APP = "com.jenkinsrobotics.jaeger.ios"
THEME = Path("packages/jaeger-design-tokens/dist/JaegerTheme.swift")


class SigningError(RuntimeError):
    """A bounded diagnostic suitable for the private renewal log."""


def run(*args: str, cwd: Path | None = None, timeout: int = 60) -> bytes:
    try:
        proc = subprocess.run(args, cwd=cwd, capture_output=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SigningError(f"{args[0]} unavailable or timed out") from exc
    if proc.returncode:
        text = proc.stdout + proc.stderr
        if b"No Accounts" in text or b"authentication" in text.lower():
            raise SigningError("Check Xcode Apple Accounts and build for this device in Xcode")
        if b"Locked" in text:
            raise SigningError("Unlock the device")
        raise SigningError(f"{args[0]} failed (exit {proc.returncode})")
    return proc.stdout


def device_gateway(raw: str | None) -> str:
    """Physical devices cannot reach the Mac through the simulator fallback."""
    try:
        parsed = urlsplit((raw or "").strip())
        host = (parsed.hostname or "").lower().rstrip(".")
        port = parsed.port
    except ValueError as exc:
        raise SigningError("Malformed physical device Gateway") from exc
    if (parsed.scheme != "https" or not host or parsed.username is not None or parsed.password is not None
            or host == "localhost" or host.endswith(".localhost") or port == 0):
        raise SigningError("Choose a remote HTTPS Gateway for the physical device")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if re.fullmatch(r"[0-9.]+", host):
            raise SigningError("Invalid physical device Gateway") from None
    else:
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            address = address.ipv4_mapped
        if address.is_loopback or address.is_unspecified:
            raise SigningError("The physical device Gateway cannot be loopback")
    return (raw or "").strip()


def stage(source: Path, work: Path, gateway: str | None, app: str = APP) -> Path:
    if not re.fullmatch(r"[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+", app):
        raise ValueError("Invalid bundle identifier")
    project = work / "apps/ios"
    original = source / "apps/ios"
    # SwiftPM resolves every declared target even for a device-only build.
    for folder in ("Sources", "Tests"):
        shutil.copytree(original / folder, project / folder)
    for name in ("Package.swift", "project.yml"):
        shutil.copy2(original / name, project / name)
    (work / THEME).parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source / THEME, work / THEME)
    spec = project / "project.yml"
    spec.write_text(spec.read_text().replace("PRODUCT_BUNDLE_IDENTIFIER: " + APP,
                                            "PRODUCT_BUNDLE_IDENTIFIER: " + app))
    for ent in (project / "Sources").glob("Bridge*.entitlements"):
        ent.write_text(ent.read_text().replace(APP + ".bridge.", app + ".bridge."))
    if gateway is not None:
        info = project / "Sources/JaegerIOSApp/Info.plist"
        data = plistlib.loads(info.read_bytes())
        data["JaegerGatewayURL"] = gateway
        info.write_bytes(plistlib.dumps(data))
    return project


def validate(profiles: dict, app: str, team: str, device: str, now: datetime) -> dict[str, float]:
    if set(profiles) != {app, app + ".share", app + ".widgets"}:
        raise SigningError("Missing or unexpected app or extension")
    result = {}
    for name, profile in profiles.items():
        expiry = profile.get("ExpirationDate")
        if not isinstance(expiry, datetime):
            raise SigningError("Missing profile expiration")
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=UTC)
        if (expiry <= now or profile.get("TeamIdentifier") != [team]
                or device not in profile.get("ProvisionedDevices", [])
                or profile.get("Entitlements", {}).get("application-identifier") != f"{team}.{name}"):
            raise SigningError("Profile expired or does not match team, app or device")
        result[name] = expiry.timestamp()
    return result


def check_groups(groups: list, name: str, team: str, app: str) -> None:
    # First group is the default private keychain. Extensions never get the login group.
    scopes = ["share", "widgets"] if name == app else [name.rsplit(".", 1)[-1]]
    expected = [f"{team}.{name}", *[f"{team}.{app}.bridge.{scope}" for scope in scopes]]
    if groups != expected:
        raise SigningError("Incorrect private or extension keychain groups")


def inspect_bundle(bundle: Path, device: str, team: str, app: str = APP) -> dict[str, float]:
    run("codesign", "--verify", "--deep", "--strict", str(bundle))
    profiles = {}
    for part in [bundle, *bundle.glob("PlugIns/*.appex")]:
        info = plistlib.loads((part / "Info.plist").read_bytes())
        name = info["CFBundleIdentifier"]
        if name in profiles or (part == bundle and name != app):
            raise SigningError("Unexpected bundle identifier")
        signed = plistlib.loads(run("codesign", "-d", "--entitlements", ":-", str(part)))
        check_groups(signed.get("keychain-access-groups", []), name, team, app)
        if info.get("JaegerTeamPrefix") != team + ".":
            raise SigningError("Incorrect keychain team prefix")
        profiles[name] = plistlib.loads(run("security", "cms", "-D", "-i", str(part / "embedded.mobileprovision")))
    return validate(profiles, app, team, device, datetime.now(UTC))


def build(source: Path, work: Path, device: str, team: str, gateway: str | None = None,
          app: str = APP) -> tuple[Path, dict[str, float]]:
    gateway = device_gateway(gateway)
    project = stage(source, work, gateway, app)
    run("xcodegen", "generate", cwd=project)
    derived = work / "DerivedData"
    # Bundle IDs are target-specific. A global override breaks both extensions.
    run("xcodebuild", "-project", "JaegerIOS.xcodeproj", "-scheme", "JaegerIOS",
        "-configuration", "Debug", "-destination", f"platform=iOS,id={device}",
        "-derivedDataPath", str(derived), f"DEVELOPMENT_TEAM={team}", "CODE_SIGN_STYLE=Automatic",
        "-allowProvisioningUpdates", "-jobs", "2", "build", cwd=project, timeout=480)
    bundle = derived / "Build/Products/Debug-iphoneos/JaegerIOS.app"
    if plistlib.loads((bundle / "Info.plist").read_bytes()).get("JaegerGatewayURL") != gateway:
        raise SigningError("Built Gateway does not match the requested server")
    return bundle, inspect_bundle(bundle, device, team, app)


def device_command(device: str, command: str, action: str, *args: str) -> dict:
    data = run("xcrun", "devicectl", "device", command, action, "--device", device, *args,
               "--timeout", "45", "--json-output", "-")
    return json.loads(data)["result"]


def installed(device: str, app: str = APP) -> dict | None:
    rows = device_command(device, "info", "apps", "--bundle-id", app)["apps"]
    return next((row for row in rows if row["bundleIdentifier"] == app), None)


def install(bundle: Path, device: str, app: str = APP) -> dict:
    info = plistlib.loads((bundle / "Info.plist").read_bytes())
    device_gateway(info.get("JaegerGatewayURL"))
    device_command(device, "install", "app", str(bundle))
    row = installed(device, app)
    if not row or (row["version"], str(row["bundleVersion"])) != (
        info["CFBundleShortVersionString"], str(info["CFBundleVersion"])
    ):
        raise SigningError("Could not confirm installed version")
    return row
