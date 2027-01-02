"""Local Jaeger development-signing maintenance. No inference or account registration."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import plistlib
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import ios_signing as ios

SOURCE = Path(__file__).resolve().parents[1]
STATE = Path.home() / ".jaeger/ios-renewal"
LABEL = "com.jenkinsrobotics.jaeger-ios-renewal"
INTERVAL = 6 * 3600
WINDOW = 24 * 3600


def save(path: Path, data: list[dict]) -> None:
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as tmp:
        json.dump(data, tmp, indent=2)
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, path)


def job(source: Path) -> bytes:
    return plistlib.dumps(
        {
            "Label": LABEL,
            "RunAtLoad": True,
            "StartInterval": INTERVAL,
            "ProcessType": "Background",
            "LimitLoadToSessionType": "Aqua",
            "ProgramArguments": [
                sys.executable,
                "-I",
                "-B",
                str(source / "scripts/ios_renewal.py"),
                "check",
            ],
            "EnvironmentVariables": {
                "PATH": "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin"
            },
        }
    )


def identity(row: dict | None) -> str:
    if (
        not row
        or row.get("bundleIdentifier") != ios.APP
        or not row.get("builtByDeveloper")
        or not row.get("url")
    ):
        raise ios.SigningError("Existing Jaeger development app not found")
    values = [row["version"], row["bundleVersion"], row["url"]]
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()


def confirm(row: dict, current: dict | None) -> None:
    if identity(current) != row["installation"]:
        raise ios.SigningError(
            "Installation changed outside Jaeger. Re-enroll this device"
        )


def due(row: dict, now: float) -> bool:
    return min(row["expires"].values()) <= now + WINDOW


def improved(old: dict, new: dict) -> bool:
    return (
        old.keys() == new.keys()
        and min(new.values()) > min(old.values())
        and all(new[k] >= v for k, v in old.items())
    )


def enroll(name: str, device: str, bundle: Path) -> dict:
    if not re.fullmatch(r"[a-zA-Z0-9 _-]{1,40}", name):
        raise ValueError("Use a short device label")
    p = plistlib.loads(
        ios.run("security", "cms", "-D", "-i", str(bundle / "embedded.mobileprovision"))
    )
    team = p["TeamIdentifier"][0]
    dates = ios.inspect_bundle(bundle, device, team)
    current = ios.installed(device)
    stamp = identity(current)
    info = plistlib.loads((bundle / "Info.plist").read_bytes())
    if not current or (current["version"], str(current["bundleVersion"])) != (
        info["CFBundleShortVersionString"],
        str(info["CFBundleVersion"]),
    ):
        raise ios.SigningError("Version mismatch. Enroll with the installed build")
    return {
        "name": name,
        "device": device,
        "team": team,
        "installation": stamp,
        "expires": dates,
        "status": "Enrolled",
        "gateway": ios.device_gateway(info.get("JaegerGatewayURL")),
    }


def idle(row: dict) -> None:
    device = row["device"]
    confirm(row, ios.installed(device))
    processes = ios.device_command(
        device, "info", "processes", "--search", "JaegerIOS"
    )["runningProcesses"]
    if any(Path(p["executable"]).name == "JaegerIOS" for p in processes):
        raise ios.SigningError("Jaeger is running. Close the app to allow renewal")


def renew(row: dict) -> dict:
    idle(row)
    device = row["device"]
    with tempfile.TemporaryDirectory(dir=STATE) as tmp:
        bundle, dates = ios.build(
            SOURCE, Path(tmp), device, row["team"], row.get("gateway")
        )
        if not improved(row["expires"], dates):
            raise ios.SigningError("Xcode has not extended the earliest expiry yet")
        idle(row)
        result = ios.install(bundle, device)
        return dict(row, expires=dates, installation=identity(result))


def check(rows: list[dict], now: float, attempt, persist) -> None:
    for row in rows:
        if not due(row, now) or now < row.get("retry_after", 0):
            continue
        try:
            updated = attempt(row)
        except ios.SigningError as exc:
            row["status"] = str(exc)
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            plistlib.InvalidFileException,
        ):
            row["status"] = "Cannot verify signing or device. Check Xcode"
        else:
            row.update(updated, status="Renewed")
        row.update(checked=now, retry_after=now + INTERVAL - 300)
        persist()


def report(rows: list[dict], now: float) -> str:
    lines = []
    for row in rows:
        lines.append(f"{row['name']} — {row['status']}")
        for key, stamp in sorted(row["expires"].items(), key=lambda item: item[1]):
            name = key.removeprefix(ios.APP).lstrip(".") or "app"
            when = (
                datetime.fromtimestamp(stamp).astimezone().strftime("%Y-%m-%d %H:%M %Z")
            )
            left = (stamp - now) / 3600
            label = f"{left:.1f} hours left" if left > 0 else "expired"
            lines.append(f"  {name} · {when} · {label}")
    return "\n".join(lines)


def notify(rows: list[dict], now: float) -> None:
    pending = [
        row for row in rows if due(row, now) and now >= row.get("notify_after", 0)
    ]
    if not pending:
        return
    labels = ", ".join(row["name"] for row in pending)
    first = min(min(row["expires"].values()) for row in pending)
    when = datetime.fromtimestamp(first).astimezone().strftime("%b %d %H:%M %Z")
    message = f"{labels} · earliest expiry {when}. {pending[0]['status']}"
    script = (
        "on run argv\n display notification (item 1 of argv) "
        'with title "Jaeger signing needs attention"\nend run'
    )
    try:
        ios.run("/usr/bin/osascript", "-e", script, message, timeout=10)
    except ios.SigningError:
        return
    for row in pending:
        row["notify_after"] = now + 12 * 3600 - 300


def main() -> None:
    # Only the device CLI needs POSIX locking; helpers are portable.
    import fcntl

    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    add = sub.add_parser("enroll")
    add.add_argument("label")
    add.add_argument("device_file", type=Path)
    add.add_argument("bundle", type=Path)
    sub.add_parser("status")
    sub.add_parser("check")
    sub.add_parser("schedule")
    args = parser.parse_args()
    os.umask(0o077)
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    receipt = STATE / "devices.json"
    if args.action == "status":
        print(
            report(
                json.loads(receipt.read_text()) if receipt.exists() else [], time.time()
            )
        )
        return
    with (STATE / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        rows = json.loads(receipt.read_text()) if receipt.exists() else []
        if args.action == "enroll":
            row = enroll(args.label, args.device_file.read_text().strip(), args.bundle)
            rows = [old for old in rows if old["device"] != row["device"]]
            rows.append(row)
            save(receipt, rows)
        if args.action == "schedule":
            if not rows or SOURCE.parent != STATE:
                parser.error(
                    "Enroll a device and schedule from the private source snapshot"
                )
            path = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as stream:
                stream.write(job(SOURCE))
            subprocess.run(
                ["launchctl", "bootstrap", f"gui/{os.getuid()}", str(path)], check=True
            )
        if args.action == "check":
            check(rows, time.time(), renew, lambda: save(receipt, rows))
            notify(rows, time.time())
            save(receipt, rows)
        print(report(rows, time.time()))


if __name__ == "__main__":
    main()
