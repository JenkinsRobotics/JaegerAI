#!/usr/bin/env python3
"""Build and push JaegerAI thin-client apps to MacBook (Tailscale SSH) and iPad/iPhone (devicectl).

Usage examples:
  # Update Primary Hub (Gateway + WebUI) and push macOS thin client to a remote Mac:
  python3 scripts/push-clients.py --hub --macbook 100.64.0.10 --gateway https://your-mac.tailnet.ts.net:8445 --launch

  # Build and install iOS/iPadOS thin client onto a connected iPad or iPhone:
  python3 scripts/push-clients.py --ipad <DEVICE_UDID> --team-id <TEAM_ID> --gateway https://your-mac.tailnet.ts.net:8445
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]"})


def validate_gateway_url(raw: str) -> str:
    """Validate a Gateway URL using the same fail-closed rules as macOS/iOS shells."""
    cleaned = (raw or "").strip()
    if not cleaned:
        raise ValueError("Gateway URL is required.")
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"Unsupported scheme {parsed.scheme!r}: expected http or https.")
    if not parsed.hostname:
        raise ValueError("Gateway URL must include a hostname.")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Gateway URL must not embed credentials.")
    if parsed.scheme == "http" and parsed.hostname.lower() not in LOOPBACK_HOSTS:
        raise ValueError("Remote Gateway URLs must use https:// (e.g., Tailscale Serve).")
    return cleaned


def detect_tailscale_gateway_url(port: int = 8445) -> str | None:
    """Inspect `tailscale serve status` for an active HTTPS proxy pointing at Jaeger Gateway."""
    ts = shutil.which("tailscale")
    if not ts:
        return None
    proc = subprocess.run([ts, "serve", "status"], capture_output=True, text=True, timeout=10, check=False)
    if proc.returncode != 0:
        return None
    for line in proc.stdout.splitlines():
        stripped = line.strip()
        if stripped.startswith("https://") and f":{port}" in stripped:
            return stripped.split()[0]
    return None


def push_hub(*, backend_only: bool = False, skip_live_gate: bool = False) -> None:
    cmd = [sys.executable, "-B", str(REPO_ROOT / "scripts" / "push-update.py")]
    if backend_only:
        cmd.append("--backend-only")
    if skip_live_gate:
        cmd.append("--skip-live-gate")
    subprocess.run(cmd, cwd=str(REPO_ROOT), check=True)


def push_macbook(
    *,
    ssh_target: str,
    gateway_url: str,
    remote_app_dir: str = "~/Applications/JaegerAI.app",
    launch: bool = False,
    dry_run: bool = False,
) -> Path:
    """Build signed macOS thin-client app for `gateway_url` and rsync it to `ssh_target`."""
    validated = validate_gateway_url(gateway_url)
    from jaeger_ai.macos_app import build_app

    cache = Path.home() / ".cache" / "jaeger" / "macos-remote"
    app_path = build_app(validated, cache)
    print(f"[macbook] Built JaegerAI.app -> {app_path} (gateway={validated})")

    if dry_run:
        print(f"[macbook] DRY RUN: would rsync to {ssh_target}:{remote_app_dir}")
        return app_path

    # Ensure ~/Applications exists on the remote MacBook.
    parent_dir = str(Path(remote_app_dir).parent)
    subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", ssh_target, f"mkdir -p {parent_dir}"],
        check=True,
    )
    # Quit running JaegerAI cleanly before replacing the bundle if it is open.
    subprocess.run(
        [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=10",
            ssh_target,
            "osascript -e 'tell application \"Jaeger AI\" to quit' 2>/dev/null || true; sleep 0.5",
        ],
        check=False,
    )
    # Sync bundle over Tailscale SSH.
    subprocess.run(
        [
            "rsync",
            "-az",
            "--delete",
            "-e",
            "ssh -o BatchMode=yes -o ConnectTimeout=10",
            f"{app_path}/",
            f"{ssh_target}:{remote_app_dir}/",
        ],
        check=True,
    )
    # Clear quarantine bit (if any) and verify code signature on the MacBook.
    verify_cmd = (
        f"xattr -dr com.apple.quarantine {remote_app_dir} 2>/dev/null || true; "
        f"codesign --verify --deep {remote_app_dir} 2>&1 || true"
    )
    subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", ssh_target, verify_cmd],
        check=True,
    )
    print(f"[macbook] Installed -> {ssh_target}:{remote_app_dir}")

    if launch:
        subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", ssh_target, f"open -a {remote_app_dir}"],
            check=True,
        )
        print(f"[macbook] Launched JaegerAI.app on {ssh_target}")
    return app_path


def push_ipad(
    *,
    udid: str,
    gateway_url: str,
    team_id: str,
    bundle_id: str = "com.jenkinsrobotics.jaeger.ios",
    launch: bool = False,
    dry_run: bool = False,
) -> None:
    """Build JaegerIOS.app with `gateway_url` and install to a paired iPad/iPhone via devicectl."""
    validated = validate_gateway_url(gateway_url)
    from scripts import ios_signing

    ios_signing.device_gateway(validated)
    if not team_id.strip() or not udid.strip():
        raise RuntimeError("A device and Apple Developer Team ID are required.")
    if dry_run:
        print("[ipad] DRY RUN: would build and install Jaeger for the selected device")
        return
    with tempfile.TemporaryDirectory(prefix="jaeger-ios-build-") as tmp:
        bundle, expiry = ios_signing.build(REPO_ROOT, Path(tmp), udid, team_id.strip(), validated, bundle_id)
        ios_signing.install(bundle, udid, bundle_id)

        print("[ipad] Installed Jaeger. Earliest profile expiry", datetime.fromtimestamp(min(expiry.values()), UTC))
        if launch:
            ios_signing.device_command(udid, "process", "launch", bundle_id)
    return


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gateway", default="", help="Self-hosted Gateway HTTPS URL (auto-detected from Tailscale Serve if omitted).")
    parser.add_argument("--hub", action="store_true", help="Also run scripts/push-update.py on this Primary Hub first.")
    parser.add_argument("--backend-only", action="store_true", help="Pass --backend-only to scripts/push-update.py.")
    parser.add_argument("--macbook", default="", help="SSH target for remote Mac (e.g. 100.64.0.10).")
    parser.add_argument("--remote-app-dir", default="~/Applications/JaegerAI.app", help="Install path on the remote Mac.")
    parser.add_argument("--ipad", default="", help="UDID of connected iPad/iPhone for devicectl install.")
    parser.add_argument("--team-id", default=os.environ.get("JAEGER_IOS_TEAM_ID", ""), help="Apple Developer Team ID for iOS signing.")
    parser.add_argument("--bundle-id", default="com.jenkinsrobotics.jaeger.ios", help="Bundle ID for iOS/iPadOS build.")
    parser.add_argument("--launch", action="store_true", help="Launch app on target devices after install.")
    parser.add_argument("--dry-run", action="store_true", help="Validate & build without pushing to remote devices.")
    args = parser.parse_args(argv)

    if not any([args.hub, args.macbook, args.ipad]):
        parser.error("Specify at least one target: --hub, --macbook <ssh_target>, or --ipad <udid>.")

    gateway_url = args.gateway.strip()
    if (args.macbook or args.ipad) and not gateway_url:
        detected = detect_tailscale_gateway_url()
        if not detected:
            parser.error("Could not auto-detect Tailscale Serve HTTPS URL; pass --gateway https://...")
        gateway_url = detected
        print("[auto] Detected private Tailscale Gateway URL")

    if args.hub:
        push_hub(backend_only=args.backend_only)
    if args.macbook:
        push_macbook(
            ssh_target=args.macbook,
            gateway_url=gateway_url,
            remote_app_dir=args.remote_app_dir,
            launch=args.launch,
            dry_run=args.dry_run,
        )
    if args.ipad:
        push_ipad(
            udid=args.ipad,
            gateway_url=gateway_url,
            team_id=args.team_id,
            bundle_id=args.bundle_id,
            launch=args.launch,
            dry_run=args.dry_run,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
