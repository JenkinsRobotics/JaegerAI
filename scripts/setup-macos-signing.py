#!/usr/bin/env python3
"""Configure optional local macOS code-signing identity for JaegerAI."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

_FINGERPRINT_RE = re.compile(r"[0-9a-fA-F]{40}")
_IDENTITY_LINE_RE = re.compile(r'^\s*\d+\)\s+([0-9a-fA-F]{40})\s+"(.+?)"\s*$')
_SECURITY_BIN = "/usr/bin/security"
_ENV_VAR = "JAEGER_MACOS_SIGN_IDENTITY"


@dataclass(frozen=True)
class SigningIdentity:
    fingerprint: str
    name: str


def config_path() -> Path:
    return Path.home() / ".config" / "jaeger" / "macos-sign-identity"


def list_identities() -> list[SigningIdentity]:
    try:
        proc = subprocess.run(
            [_SECURITY_BIN, "find-identity", "-v", "-p", "codesigning"],
            capture_output=True,
            text=True,
            timeout=10.0,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"Could not run {_SECURITY_BIN}: {exc}") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip() or f"exit code {proc.returncode}"
        raise RuntimeError(f"{_SECURITY_BIN} find-identity failed: {detail}")

    identities: list[SigningIdentity] = []
    seen: set[str] = set()
    for line in proc.stdout.splitlines():
        match = _IDENTITY_LINE_RE.match(line)
        if not match:
            continue
        fp = match.group(1).upper()
        if fp in seen:
            continue
        seen.add(fp)
        identities.append(SigningIdentity(fingerprint=fp, name=match.group(2)))
    return identities


def _read_existing_config(path: Path) -> tuple[bool, str | None, str | None]:
    if path.is_symlink():
        return True, None, "config path is a symlink"
    if not path.exists():
        return False, None, None
    try:
        raw = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        return True, None, f"unreadable config ({exc})"
    if not _FINGERPRINT_RE.fullmatch(raw):
        return True, None, "malformed config"
    return True, raw.upper(), None


def _write_config_atomic(path: Path, fingerprint: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".macos-sign-identity-", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(f"{fingerprint.upper()}\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _print_status(path: Path, identities: list[SigningIdentity]) -> None:
    exists, configured, warn = _read_existing_config(path)
    env_override = os.environ.get(_ENV_VAR)
    if not exists:
        print(f"Current config: ad hoc (default; {path} not set)")
    elif configured is not None:
        print(f"Current config: {configured} ({path})")
    else:
        print(f"Current config: invalid ({warn}; {path})")
    if env_override is not None:
        print(f"Environment override ({_ENV_VAR}): set")

    print("Local code-signing identities:")
    if not identities:
        print("  (none found)")
        return
    for item in identities:
        marker = " *" if configured == item.fingerprint else ""
        print(f"  {item.fingerprint}  {item.name}{marker}")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Show or configure JaegerAI's optional macOS code-signing identity."
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--use",
        metavar="FULL_FINGERPRINT",
        help="Configure a 40-hex SHA-1 code-signing fingerprint present on this Mac.",
    )
    group.add_argument(
        "--ad-hoc",
        action="store_true",
        help="Remove any saved identity and use default ad hoc signing.",
    )
    parser.add_argument(
        "--replace",
        action="store_true",
        help="Overwrite an existing signing choice when using --use or --ad-hoc.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.replace and not args.use and not args.ad_hoc:
        parser.error("--replace requires --use or --ad-hoc")

    path = config_path()

    if args.ad_hoc:
        exists, _, _ = _read_existing_config(path)
        if not exists:
            print(f"Already using ad hoc signing (default; {path} not set).")
            return 0
        if not args.replace:
            print(
                f"Refusing to overwrite existing signing config at {path}; pass --replace to switch to ad hoc.",
                file=sys.stderr,
            )
            return 1
        path.unlink(missing_ok=True)
        print(f"Cleared signing config ({path}); ad hoc default will be used.")
        return 0

    try:
        identities = list_identities()
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if args.use is None:
        _print_status(path, identities)
        return 0

    candidate = args.use.strip()
    if not _FINGERPRINT_RE.fullmatch(candidate):
        print(
            "--use requires an explicit 40-hex SHA-1 certificate fingerprint.",
            file=sys.stderr,
        )
        return 2
    target = candidate.upper()
    valid = {item.fingerprint for item in identities}
    if target not in valid:
        print(
            f"Fingerprint {target} is not a valid local code-signing identity on this Mac.",
            file=sys.stderr,
        )
        return 1

    exists, configured, warn = _read_existing_config(path)
    if exists:
        if configured == target and warn is None:
            print(f"Already configured: {target} ({path})")
            return 0
        if not args.replace:
            print(
                f"Refusing to overwrite existing signing config at {path}; pass --replace to update.",
                file=sys.stderr,
            )
            return 1

    _write_config_atomic(path, target)
    print(f"Configured macOS signing identity: {target} ({path})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
