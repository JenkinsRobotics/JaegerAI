"""Bounded Mac-side operations on one enrolled Jaeger iOS development app."""

from __future__ import annotations

import argparse
import json
import os
import plistlib
import shutil
import sys
import tempfile
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from scripts import ios_renewal as renewal
from scripts import ios_signing as ios

RUNNER = "com.jenkinsrobotics.jaeger.DuoAudit.xctrunner"
SUITES = ("screen", "navigation", "keyboard", "models", "cover")
FLAGS = (
    "authenticated",
    "bundledGateway",
    "https",
    "rendered",
    "persistent",
    "keychain",
    "loginForm",
)
ACTIONS = ("list", "status", "open", "check", "install", *SUITES)


def resolve(rows, name):
    selected = [
        row for row in rows if row["name"].casefold() == (name or "").casefold()
    ]
    if len(selected) != 1:
        raise ios.SigningError("Use one exact, unique enrolled device name from list")
    return selected[0]


def summary(row):
    expiry = min(row["expires"].values())
    return {
        "name": row["name"],
        "expires_utc": datetime.fromtimestamp(expiry, UTC).isoformat(),
        "due": renewal.due(row, time.time()),
        "expired": expiry <= time.time(),
    }


def check_target(row):
    device = row["device"]
    renewal.confirm(row, ios.installed(device))
    return (
        ios.device_command(device, "info", "lockState").get("passcodeRequired") is False
    )


def launch(device, probe=False):
    args = [ios.APP]
    if probe:
        nonce = str(uuid.uuid4()).upper()
        args = ["--terminate-existing", ios.APP, "--", "--jaeger-device-check", nonce]
    data = json.loads(
        ios.run(
            "xcrun",
            "devicectl",
            "device",
            "process",
            "launch",
            "--device",
            device,
            "--timeout",
            "30",
            "--json-output",
            "-",
            *args,
        )
    )
    if not data["result"]["process"].get("processIdentifier"):
        raise ios.SigningError("No Jaeger process confirmed")
    if not probe:
        return {"launched": True}
    with tempfile.TemporaryDirectory() as tmp:
        dst = Path(tmp) / "report.json"
        for _ in range(6):
            time.sleep(2)
            try:
                ios.run(
                    "xcrun",
                    "devicectl",
                    "device",
                    "copy",
                    "from",
                    "--device",
                    device,
                    "--domain-type",
                    "appDataContainer",
                    "--domain-identifier",
                    ios.APP,
                    "--source",
                    f"Library/Caches/mobile-{nonce}.json",
                    "--destination",
                    str(dst),
                    "--timeout",
                    "8",
                    timeout=12,
                )
            except ios.SigningError:
                continue
            values = json.loads(dst.read_text())
            if all(type(values.get(k)) is bool for k in FLAGS):
                flags = {k: values[k] for k in FLAGS}
                return dict(
                    flags,
                    ok=all(flags[k] for k in FLAGS[:-1]) and not flags["loginForm"],
                )
    raise ios.SigningError(
        "No complete launch receipt. Verify the debug build and Gateway"
    )


def checked_install(row, path):
    """Only replace an idle Jaeger app, without reducing any signing deadline."""
    bundle = Path(path).expanduser().resolve(strict=True)
    device = row["device"]
    dates = ios.inspect_bundle(bundle, device, row["team"])
    info = plistlib.loads((bundle / "Info.plist").read_bytes())
    if ios.device_gateway(info.get("JaegerGatewayURL")) != row["gateway"]:
        raise ios.SigningError("Gateway differs from enrollment")
    if dates.keys() != row["expires"].keys() or any(
        dates[k] < v for k, v in row["expires"].items()
    ):
        raise ios.SigningError("Signing coverage would regress")
    renewal.idle(row)
    updated = ios.install(bundle, device)
    stamp = renewal.identity(updated)
    if stamp == row["installation"]:
        raise ios.SigningError(
            "Could not verify a changed installation. Recheck enrollment"
        )
    row.update(
        installation=stamp,
        expires=dates,
        status="Updated in place",
        retry_after=0,
        notify_after=0,
    )
    row.pop("build", None)


def run_audit(row, suite, output):
    device = row["device"]
    if ios.installed(device, RUNNER):
        raise ios.SigningError(
            "Test runner already installed. Resolve its ownership first"
        )
    result = output / "Audit.xcresult"
    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp) / "project"
        shutil.copytree(ROOT / "apps/ios/DeviceAudit", project)
        ios.run("xcodegen", "generate", cwd=project)
        try:
            log = ios.run(
                "xcodebuild",
                "-project",
                "JaegerDuoAudit.xcodeproj",
                "-scheme",
                "Duo",
                "-configuration",
                "Debug",
                "-destination",
                f"platform=iOS,id={device}",
                "-derivedDataPath",
                str(Path(tmp) / "Derived"),
                "-resultBundlePath",
                str(result),
                "-parallel-testing-enabled",
                "NO",
                "-jobs",
                "2",
                f"DEVELOPMENT_TEAM={row['team']}",
                "-only-testing:JaegerDuoTests/Duo/test" + suite.capitalize(),
                "test",
                cwd=project,
                timeout=240,
            )
        finally:
            if ios.installed(device, RUNNER):
                ios.device_command(device, "uninstall", "app", RUNNER)
                if ios.installed(device, RUNNER):
                    raise ios.SigningError("Test runner removal unconfirmed")
    checks = [
        line.split(" ", 1)[1]
        for line in log.decode(errors="replace").splitlines()
        if line.startswith("JAEGER_CHECK ")
    ]
    if not checks or "** TEST SUCCEEDED **" not in log.decode(errors="replace"):
        raise ios.SigningError("No complete UI test evidence")
    return {"checks": checks, "runner_removed": True}


def execute(args, state, receipt):
    config = state / "devices.json"
    rows = json.loads(config.read_text())
    if args.action == "list":
        return {"enrolled": [summary(row) for row in rows]}
    row = resolve(rows, args.device)
    receipt.update(summary(row))
    unlocked = check_target(row)
    if args.action == "status":
        return {"installation_matches": True, "unlocked": unlocked}
    if not unlocked:
        raise ios.SigningError("Unlock the selected device")
    if not args.confirm:
        raise ios.SigningError("Confirm this action and target with the owner first")
    if args.action == "install":
        if not args.bundle:
            raise ios.SigningError("Provide the approved signed app")
        checked_install(row, args.bundle)
        renewal.save(config, rows)
        return dict(summary(row), installed=True, launch_verified=False)
    if receipt["expired"]:
        raise ios.SigningError("Signing expired. Renew Jaeger before launching")
    if args.action in SUITES:
        return run_audit(row, args.action, Path(receipt["evidence"]))
    return launch(row["device"], args.action == "check")


def self_test():
    rows = [{"name": "Tablet"}, {"name": "Phone"}]
    assert resolve(rows, "phone") == rows[1]
    for data, key in [(rows, "phon"), (rows * 2, "Phone"), (rows, None)]:
        try:
            resolve(data, key)
        except ios.SigningError:
            continue
        raise AssertionError("Uncertain selection accepted")
    assert RUNNER != ios.APP and RUNNER.endswith(".xctrunner")
    print("Device selection and runner separation passed")


def main():
    # Only the device CLI needs POSIX locking; helpers are portable.
    import fcntl

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=ACTIONS, nargs="?")
    parser.add_argument("device", nargs="?")
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="Owner authorized this operation and device",
    )
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return 0
    if not args.action or bool(args.bundle) != (args.action == "install"):
        parser.error("Choose an operation. Only install requires --bundle")
    os.umask(0o077)
    state = renewal.STATE
    if not (state / "devices.json").is_file():
        print(json.dumps({"ok": False, "error": "No enrolled devices"}))
        return 1
    output = Path(tempfile.mkdtemp(prefix="audit-", dir=state))
    receipt = {"action": args.action, "evidence": str(output), "ok": False}
    try:
        with (state / "lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fields = execute(args, state, receipt)
            receipt.update({"ok": True, **fields})
    except BlockingIOError:
        receipt["error"] = "Device operations busy. Wait for the current job"
    except ios.SigningError as exc:
        receipt["error"] = str(exc)
    except (KeyError, ValueError, TypeError, OSError, plistlib.InvalidFileException):
        receipt["error"] = (
            "Invalid enrollment, bundle or device response. Inspect locally"
        )
    (output / "receipt.json").write_text(json.dumps(receipt, indent=2))
    print(json.dumps(receipt))
    return 0 if receipt["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
