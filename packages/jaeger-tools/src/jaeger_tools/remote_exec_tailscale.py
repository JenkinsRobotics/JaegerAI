"""Remote execution core types, validation regexes, and Tailscale peer discovery."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol

try:
    from jaeger_authority import redact_text
except ImportError:  # pragma: no cover
    def redact_text(text: str) -> str:
        return text

logger = logging.getLogger(__name__)

_ALIAS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,252}$")
_USER_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,63}$")
_VALID_STRICT_MODES = frozenset({"yes", "accept-new"})
_TAILSCALE_CANDIDATES = (
    "/opt/homebrew/bin/tailscale",
    "/usr/local/bin/tailscale",
    "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
    "/usr/bin/tailscale",
)
_QUERY_FILLER_WORDS = frozenset({"my", "the", "our", "computer", "machine", "box", "server", "device", "host"})


class RemoteExecError(RuntimeError):
    """Raised when a remote host configuration or execution violates fail-closed policy."""


class ExecutionBackend(Protocol):
    """Minimal pluggable execution backend interface (local, SSH, container, etc.)."""

    def run(self, command: str, *, timeout_s: float = 30.0) -> dict[str, Any]: ...


@dataclass(frozen=True, slots=True)
class TailscalePeer:
    """One device discovered on the owner's active Tailscale tailnet."""

    hostname: str
    dns_name: str
    tailscale_ip: str
    os_name: str
    online: bool
    has_ssh_host_keys: bool = False
    is_self: bool = False

    def suggested_alias(self) -> str:
        raw = re.sub(r"[^A-Za-z0-9._-]+", "-", (self.hostname or self.tailscale_ip).strip()).strip("-._")
        if not raw or not _ALIAS_RE.match(raw):
            raw = f"ts-{self.tailscale_ip.replace('.', '-')}"
        return raw[:48].lower()

    def to_dict(self) -> dict[str, Any]:
        return {
            "hostname": self.hostname,
            "dns_name": self.dns_name,
            "tailscale_ip": self.tailscale_ip,
            "os": self.os_name,
            "online": self.online,
            "has_ssh_host_keys": self.has_ssh_host_keys,
            "is_self": self.is_self,
            "suggested_alias": self.suggested_alias(),
        }


def find_tailscale_bin() -> str | None:
    """Locate the local ``tailscale`` CLI binary on PATH or standard macOS/Linux paths."""
    found = shutil.which("tailscale")
    if found:
        return found
    for cand in _TAILSCALE_CANDIDATES:
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def _parse_tailscale_peer(raw: Mapping[str, Any], *, is_self: bool = False) -> TailscalePeer | None:
    ips = [str(ip).strip() for ip in (raw.get("TailscaleIPs") or ()) if str(ip).strip()]
    ipv4 = next((ip for ip in ips if "." in ip), ips[0] if ips else "")
    if not ipv4:
        return None
    hostname = str(raw.get("HostName") or "").strip() or ipv4
    dns_name = str(raw.get("DNSName") or "").strip().rstrip(".")
    os_name = str(raw.get("OS") or "").strip()
    online = bool(raw.get("Online", is_self))
    ssh_keys = raw.get("sshHostKeys") or raw.get("SSHHostKeys") or []
    return TailscalePeer(
        hostname=hostname,
        dns_name=dns_name,
        tailscale_ip=ipv4,
        os_name=os_name,
        online=online,
        has_ssh_host_keys=bool(ssh_keys),
        is_self=is_self,
    )


def discover_tailscale_peers(
    *,
    tailscale_bin: str | None = None,
    timeout_s: float = 8.0,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> dict[str, Any]:
    """Discover machines on the owner's active Tailscale tailnet via ``tailscale status --json``."""
    binary = tailscale_bin or find_tailscale_bin()
    if not binary:
        return {
            "ok": False,
            "error": "Tailscale CLI not found on this machine. Install/sign into Tailscale first.",
            "self": None,
            "peers": [],
        }
    exec_fn = runner or subprocess.run
    extra_kw: dict[str, Any] = {"encoding": "utf-8", "errors": "replace"} if runner is None else {}
    try:
        proc = exec_fn(
            [binary, "status", "--json"],
            capture_output=True,
            text=True,
            timeout=max(2.0, min(float(timeout_s), 20.0)),
            check=False,
            **extra_kw,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "error": f"tailscale status failed: {exc}", "self": None, "peers": []}
    if proc.returncode != 0:
        err = redact_text((proc.stderr or proc.stdout or "").strip())[:400]
        return {
            "ok": False,
            "error": err or f"tailscale status exited {proc.returncode}",
            "self": None,
            "peers": [],
        }
    try:
        payload = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"invalid tailscale status JSON: {exc}", "self": None, "peers": []}

    self_peer = _parse_tailscale_peer(payload.get("Self") or {}, is_self=True) if isinstance(payload.get("Self"), Mapping) else None
    peers: list[TailscalePeer] = []
    raw_peers = payload.get("Peer")
    if isinstance(raw_peers, Mapping):
        for entry in raw_peers.values():
            if not isinstance(entry, Mapping):
                continue
            parsed = _parse_tailscale_peer(entry, is_self=False)
            if parsed is not None:
                peers.append(parsed)
    peers.sort(key=lambda p: (not p.online, p.hostname.lower()))
    return {
        "ok": True,
        "backend_state": str(payload.get("BackendState") or ""),
        "self": self_peer.to_dict() if self_peer else None,
        "peers": [p.to_dict() for p in peers],
        "online_count": sum(1 for p in peers if p.online),
        "total_count": len(peers),
    }


