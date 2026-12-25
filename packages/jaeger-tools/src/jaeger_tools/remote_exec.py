"""Pluggable ExecutionBackend protocol, allowlisted SSHBackend, ~/.ssh/config reuse & Tailscale discovery.

Respects JaegerAI Golden Rules:
- Zero hardcoded user IPs, hostnames, or credentials (config lives in `<state_dir>/remote_hosts.json`).
- Zero private key bytes read or exposed to models: saved `~/.ssh/config` host aliases are
  discovered by public stanza metadata (`Host`, `HostName`, `User`, `Port`) and authenticated
  out-of-band by the OS `ssh` binary (`BatchMode=yes`, `ClearAllForwardings=yes`).
- Tailscale-first trust boundary for new devices: `discover_tailscale_peers` and
  `register_tailscale_peer` only admit machines verified on the owner's active Tailscale tailnet.
- Fail-closed: only explicitly enabled hosts in the owner allowlist can be targeted by `remote_exec`.
"""

from __future__ import annotations

import base64
import ipaddress
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol

try:
    from jaeger_authority import redact_text
except ImportError:  # pragma: no cover - standalone fallback
    def redact_text(text: str) -> str:
        return text

__all__ = [
    "ExecutionBackend",
    "LocalSubprocessBackend",
    "RemoteExecError",
    "RemoteHostConfig",
    "RemoteHostRegistry",
    "SSHBackend",
    "TailscalePeer",
    "connect_remote_host",
    "discover_remote_routes",
    "discover_ssh_config_hosts",
    "discover_tailscale_peers",
    "find_tailscale_bin",
    "probe_ssh_alias",
    "probe_tailscale_ssh",
    "register_tailscale_peer",
    "ssh_setup_hint",
]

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


def discover_ssh_config_hosts(ssh_config_path: Path | str | None = None) -> dict[str, Any]:
    """Read non-secret host stanza aliases from ``~/.ssh/config`` (never reads private keys).

    Only extracts concrete ``Host`` aliases (skipping wildcards like ``*``) plus public
    ``HostName``, ``User``, and ``Port`` directives so the Gateway can reuse existing
    owner-configured SSH connections without ever exposing private key material to models.
    """
    cfg_path = Path(ssh_config_path).expanduser() if ssh_config_path else (Path.home() / ".ssh" / "config")
    if not cfg_path.is_file():
        return {"ok": True, "config_path": str(cfg_path), "hosts": [], "count": 0}
    try:
        raw_lines = cfg_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        return {"ok": False, "config_path": str(cfg_path), "hosts": [], "count": 0, "error": str(exc)}

    current_aliases: list[str] = []
    entries: dict[str, dict[str, Any]] = {}
    for raw_line in raw_lines:
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        key, val = parts[0].strip().lower(), parts[1].strip()
        if key == "host":
            current_aliases = []
            for tok in val.split():
                if any(ch in tok for ch in ("*", "?", "!")):
                    continue
                if _ALIAS_RE.match(tok):
                    current_aliases.append(tok)
                    entries.setdefault(
                        tok,
                        {"alias": tok, "hostname": "", "user": "", "port": 22, "source": "ssh_config"},
                    )
        elif key == "match":
            current_aliases = []
        elif current_aliases and key == "hostname":
            for alias in current_aliases:
                if not entries[alias]["hostname"]:
                    entries[alias]["hostname"] = val
        elif current_aliases and key == "user":
            for alias in current_aliases:
                if not entries[alias]["user"]:
                    entries[alias]["user"] = val
        elif current_aliases and key == "port":
            try:
                port_num = int(val)
            except ValueError:
                continue
            if 1 <= port_num <= 65535:
                for alias in current_aliases:
                    entries[alias]["port"] = port_num

    hosts = list(entries.values())
    return {"ok": True, "config_path": str(cfg_path), "hosts": hosts, "count": len(hosts)}


def ssh_setup_hint(os_name: str, *, tailscale_ip: str = "", hostname: str = "") -> str:
    """Return a concise, single-step OS command to enable SSH/Tailscale SSH on the target machine."""
    low = (os_name or "").strip().lower()
    target = hostname or tailscale_ip or "the target computer"
    if "win" in low:
        return (
            f"On {target} (PowerShell as Administrator), enable OpenSSH Server once: "
            "Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0; "
            "Start-Service sshd; Set-Service -Name sshd -StartupType Automatic"
        )
    if "mac" in low or "darwin" in low:
        return (
            f"On {target}, enable Tailscale SSH once with `tailscale set --ssh` "
            "(or turn on System Settings -> General -> Sharing -> Remote Login)."
        )
    return f"On {target}, enable Tailscale SSH once with `sudo tailscale set --ssh`."


def probe_ssh_alias(
    alias: str,
    *,
    strict_host_key: str = "yes",
    ssh_bin: str = "ssh",
    timeout_s: float = 6.0,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> dict[str, Any]:
    """Verify an existing ``~/.ssh/config`` alias using the OS SSH binary & saved auth."""
    clean = (alias or "").strip()
    if not _ALIAS_RE.match(clean):
        raise RemoteExecError(f"Invalid SSH alias {alias!r}")
    strict = strict_host_key if strict_host_key in _VALID_STRICT_MODES else "yes"
    argv = [
        ssh_bin,
        "-n",
        "-T",
        "-a",
        "-x",
        "-o", "ClearAllForwardings=yes",
        "-o", "BatchMode=yes",
        "-o", f"StrictHostKeyChecking={strict}",
        "-o", "UpdateHostKeys=no",
        "-o", "ConnectTimeout=4",
        "-o", "ConnectionAttempts=1",
        "--",
        clean,
        "hostname",
    ]
    exec_fn = runner or subprocess.run
    extra_kw: dict[str, Any] = {"encoding": "utf-8", "errors": "replace"} if runner is None else {}
    try:
        proc = exec_fn(
            argv,
            capture_output=True,
            text=True,
            timeout=max(2.0, min(float(timeout_s), 20.0)),
            check=False,
            **extra_kw,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"reachable": False, "alias": clean, "error": redact_text(str(exc))[:400]}
    out = redact_text((proc.stdout or "").strip())
    err = redact_text((proc.stderr or "").strip())
    ok = proc.returncode == 0 and bool(out)
    return {
        "reachable": ok,
        "alias": clean,
        "remote_hostname": out.splitlines()[0].strip() if ok else "",
        "returncode": proc.returncode,
        "stderr": err[:400],
    }


def probe_tailscale_ssh(
    hostname: str,
    *,
    user: str = "",
    port: int = 22,
    identity_file: str = "",
    os_name: str = "",
    ssh_bin: str = "ssh",
    timeout_s: float = 8.0,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> dict[str, Any]:
    """Run a non-interactive SSH connectivity check (BatchMode=yes) against a Tailscale peer."""
    if not _HOST_RE.match(hostname):
        raise RemoteExecError(f"Invalid hostname {hostname!r}")
    if user and not _USER_RE.match(user):
        raise RemoteExecError(f"Invalid SSH user {user!r}")
    argv = [
        ssh_bin,
        "-n",
        "-T",
        "-a",
        "-x",
        "-o", "ClearAllForwardings=yes",
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=5",
        "-o", "StrictHostKeyChecking=accept-new",
        "-p", str(int(port)),
    ]
    if identity_file:
        argv.extend(["-i", str(Path(identity_file).expanduser())])
    target = f"{user}@{hostname}" if user else hostname
    argv.extend(["--", target, "echo JAEGER_SSH_OK"])
    exec_fn = runner or subprocess.run
    extra_kw: dict[str, Any] = {"encoding": "utf-8", "errors": "replace"} if runner is None else {}
    try:
        proc = exec_fn(
            argv,
            capture_output=True,
            text=True,
            timeout=max(2.0, min(float(timeout_s), 20.0)),
            check=False,
            **extra_kw,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {
            "reachable": False,
            "target": target,
            "error": redact_text(str(exc))[:400],
            "setup_hint": ssh_setup_hint(os_name, tailscale_ip=hostname),
        }
    out = redact_text((proc.stdout or "").strip())
    err = redact_text((proc.stderr or "").strip())
    ok = proc.returncode == 0 and "JAEGER_SSH_OK" in out
    res: dict[str, Any] = {
        "reachable": ok,
        "target": target,
        "returncode": proc.returncode,
        "stdout": out[:500],
        "stderr": err[:500],
    }
    if not ok:
        res["setup_hint"] = ssh_setup_hint(os_name, tailscale_ip=hostname)
    return res


_SHELL_CHAIN_METACHARS_RE = re.compile(r"[;|&`\r\n<>]|\$\(|<\(|>\(")


def _check_allowed_prefixes(clean_cmd: str, cfg: "RemoteHostConfig") -> None:
    if not cfg.allowed_prefixes:
        return
    if _SHELL_CHAIN_METACHARS_RE.search(clean_cmd):
        raise RemoteExecError(
            f"Command contains shell chaining or redirection disallowed with allowed_prefixes on host {cfg.alias!r}"
        )
    for prefix in cfg.allowed_prefixes:
        if not prefix or not clean_cmd.startswith(prefix):
            continue
        if prefix[-1].isspace() or len(clean_cmd) == len(prefix) or clean_cmd[len(prefix)].isspace():
            return
    raise RemoteExecError(
        f"Command is not permitted by allowed_prefixes on host {cfg.alias!r}"
    )


def _probe_registered_host(
    cfg: "RemoteHostConfig",
    *,
    ssh_bin: str = "ssh",
    timeout_s: float = 6.0,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> dict[str, Any]:
    """Probe an already-registered RemoteHostConfig preserving user, port, identity_file, and IPv6/long hostnames."""
    valid = cfg.validated()
    strict = valid.strict_host_key if valid.strict_host_key in _VALID_STRICT_MODES else "yes"
    argv = [
        ssh_bin,
        "-n",
        "-T",
        "-a",
        "-x",
        "-o", "ClearAllForwardings=yes",
        "-o", "BatchMode=yes",
        "-o", f"StrictHostKeyChecking={strict}",
        "-o", "UpdateHostKeys=no",
        "-o", "ConnectTimeout=4",
        "-o", "ConnectionAttempts=1",
        "-p", str(valid.port),
    ]
    if valid.identity_file:
        argv.extend(["-i", str(Path(valid.identity_file).expanduser())])
    target = f"{valid.user}@{valid.hostname}" if valid.user else valid.hostname
    argv.extend(["--", target, "hostname"])
    exec_fn = runner or subprocess.run
    extra_kw: dict[str, Any] = {"encoding": "utf-8", "errors": "replace"} if runner is None else {}
    try:
        proc = exec_fn(
            argv,
            capture_output=True,
            text=True,
            timeout=max(2.0, min(float(timeout_s), 20.0)),
            check=False,
            **extra_kw,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"reachable": False, "alias": valid.alias, "target": target, "error": redact_text(str(exc))[:400]}
    out = redact_text((proc.stdout or "").strip())
    err = redact_text((proc.stderr or "").strip())
    ok = proc.returncode == 0 and bool(out)
    return {
        "reachable": ok,
        "alias": valid.alias,
        "target": target,
        "remote_hostname": out.splitlines()[0].strip() if ok else "",
        "returncode": proc.returncode,
        "stderr": err[:400],
    }


def _match_score(query: str, *fields: str) -> int:
    q = (query or "").strip().lower()
    if not q:
        return 0
    q_host = q.rsplit("@", 1)[-1].strip("[]")
    try:
        ipaddress.ip_address(q_host)
        is_ip_query = True
    except ValueError:
        is_ip_query = False
    if is_ip_query:
        for f in fields:
            low = (f or "").strip().lower()
            if not low:
                continue
            if low == q or low == q_host or low.rsplit("@", 1)[-1].strip("[]") == q_host:
                return 100
        return 0
    compact_q = re.sub(r"[^a-z0-9]+", "", q)
    words = [w for w in re.findall(r"[a-z0-9]+", q) if w not in _QUERY_FILLER_WORDS]
    compact_words = "".join(words)
    best = 0
    for f in fields:
        low = (f or "").strip().lower()
        if not low:
            continue
        compact_f = re.sub(r"[^a-z0-9]+", "", low)
        if q == low or (compact_q and compact_q == compact_f):
            best = max(best, 100)
        elif compact_words and (compact_words == compact_f or compact_words in compact_f):
            best = max(best, 85)
        elif q in low:
            best = max(best, 80)
        elif words and all(w in low for w in words):
            best = max(best, 75)
        elif words and any(len(w) >= 3 and w in low for w in words):
            best = max(best, 50)
    return best


def discover_remote_routes(
    registry: "RemoteHostRegistry",
    *,
    ssh_config_path: Path | str | None = None,
    tailscale_bin: str | None = None,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> dict[str, Any]:
    """Discover all authorized remote routes: remote_hosts.json + ~/.ssh/config + Tailscale peers."""
    reg_hosts = registry.list_public()
    ssh_info = discover_ssh_config_hosts(ssh_config_path)
    ts_info = discover_tailscale_peers(tailscale_bin=tailscale_bin, runner=runner)
    return {
        "ok": True,
        "registered_hosts": reg_hosts,
        "ssh_config_hosts": ssh_info.get("hosts") or [],
        "tailscale": ts_info,
    }


def _is_private_lan_target(host: str) -> bool:
    """Return True only for RFC1918 private LAN IPv4 addresses or `.local` mDNS hostnames.

    Strictly rejects public internet IPs, loopback, and malformed addresses (fail-closed).
    """
    clean = (host or "").strip().lower()
    if not clean or not _HOST_RE.match(clean):
        return False
    if clean.endswith(".local") and len(clean) > len(".local") and ".." not in clean:
        return True
    try:
        ip = ipaddress.ip_address(clean)
    except ValueError:
        return False
    return bool(ip.version == 4 and ip.is_private and not ip.is_loopback and not ip.is_link_local and not ip.is_multicast)


def _split_user_host(query: str) -> tuple[str, str]:
    clean = (query or "").strip()
    if "@" in clean:
        u, h = clean.split("@", 1)
        if _USER_RE.match(u.strip()) and _HOST_RE.match(h.strip()):
            return u.strip(), h.strip()
    return "", clean


def connect_remote_host(
    registry: "RemoteHostRegistry",
    query: str,
    *,
    alias: str = "",
    user: str = "",
    port: int = 22,
    identity_file: str = "",
    probe: bool = True,
    ssh_config_path: Path | str | None = None,
    tailscale_bin: str | None = None,
    ssh_bin: str = "ssh",
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> dict[str, Any]:
    """Unified one-step remote connect: reuses ~/.ssh/config profiles OR Tailscale peers.

    Resolution order (fail-closed, zero password/key scraping):
      1. Already registered allowlist host in ``remote_hosts.json``
      2. Matching saved host alias in the Mac's ``~/.ssh/config`` (e.g. ``rack-pc-lan``),
         authenticated directly by OpenSSH without exposing private keys to models
      3. Matching online/known peer on the owner's Tailscale tailnet
    """
    q = (query or "").strip()
    if not q:
        raise RemoteExecError("target host name, alias, or Tailscale peer is required")

    # 1. Check already-registered hosts
    existing = registry.load()
    existing_matches = sorted(
        (
            (_match_score(q, cfg.alias, cfg.hostname, cfg.notes), cfg)
            for cfg in existing.values()
            if cfg.enabled
        ),
        key=lambda item: item[0],
        reverse=True,
    )
    if existing_matches and existing_matches[0][0] >= 75:
        cfg = existing_matches[0][1]
        if probe:
            p = _probe_registered_host(cfg, ssh_bin=ssh_bin, runner=runner)
            if p.get("reachable"):
                return {
                    "ok": True,
                    "connected": True,
                    "via": f"registered:{cfg.alias}",
                    "remote_hostname": p.get("remote_hostname") or cfg.hostname,
                    "registered": cfg.to_public_dict(),
                    "ssh_probe": p,
                    "ready_for_remote_exec": True,
                }

    # 2. Check saved ~/.ssh/config host aliases (e.g. rack-pc-lan, rack-pc-overlay)
    ssh_disc = discover_ssh_config_hosts(ssh_config_path)
    ssh_candidates = sorted(
        (
            (
                _match_score(q, str(h.get("alias") or ""), str(h.get("hostname") or "")),
                0 if "lan" in str(h.get("alias") or "").lower() else 1,
                h,
            )
            for h in (ssh_disc.get("hosts") or ())
        ),
        key=lambda item: (-item[0], item[1]),
    )
    matched_ssh = [h for score, _prio, h in ssh_candidates if score >= 50]
    ssh_attempts: list[dict[str, Any]] = []
    for cand in matched_ssh:
        cand_alias = str(cand["alias"])
        if probe:
            p = probe_ssh_alias(cand_alias, strict_host_key="yes", ssh_bin=ssh_bin, runner=runner)
            ssh_attempts.append(p)
            if not p.get("reachable"):
                continue
        else:
            p = {"reachable": True, "alias": cand_alias, "remote_hostname": str(cand.get("hostname") or cand_alias)}
        save_alias = (alias or cand_alias).strip().lower()
        notes = (
            f"Imported from ~/.ssh/config ({cand_alias} -> {cand.get('hostname') or cand_alias})"
            + (f", remote={p.get('remote_hostname')}" if p.get("remote_hostname") else "")
        )
        # Store the SSH config alias as hostname with empty user/identity_file so OpenSSH
        # continues to apply the saved ~/.ssh/config stanza out-of-band without copying keys.
        cfg = RemoteHostConfig(
            alias=save_alias,
            hostname=cand_alias,
            user=(user or "").strip(),
            port=int(cand.get("port") or 22),
            identity_file="",
            strict_host_key="yes",
            enabled=True,
            notes=notes[:240],
        )
        saved = registry.upsert(cfg)
        return {
            "ok": True,
            "connected": True,
            "via": f"ssh_config:{cand_alias}",
            "remote_hostname": p.get("remote_hostname") or cand_alias,
            "registered": saved.to_public_dict(),
            "ssh_probe": p,
            "ready_for_remote_exec": True,
            "registry_path": str(registry.path),
        }

    # 3. Fall back to active Tailscale tailnet peer discovery & registration
    ts_res = register_tailscale_peer(
        registry,
        q,
        alias=alias,
        user=user,
        port=port,
        identity_file=identity_file,
        probe=probe,
        tailscale_bin=tailscale_bin,
        ssh_bin=ssh_bin,
        runner=runner,
    )
    if ts_res.get("ok"):
        ts_probe = ts_res.get("ssh_probe") if isinstance(ts_res.get("ssh_probe"), Mapping) else {}
        ts_res["connected"] = bool(ts_probe.get("reachable"))
        ts_res["via"] = f"tailscale:{ts_res['peer'].get('hostname')}"
        ts_res["ready_for_remote_exec"] = bool(ts_probe.get("reachable"))
        if ssh_attempts:
            ts_res["ssh_config_attempts"] = ssh_attempts
        return ts_res

    # 4. Verified private LAN host fallback (RFC1918 IPv4 or `.local` mDNS host, e.g. NAS / SBC):
    #    Fail-closed: rejects public internet IPs, requires live BatchMode public-key auth before registering.
    q_user, q_host = _split_user_host(q)
    eff_user = (user or q_user).strip()
    if _is_private_lan_target(q_host):
        lan_probe = probe_tailscale_ssh(
            q_host,
            user=eff_user,
            port=int(port or 22),
            identity_file=identity_file,
            ssh_bin=ssh_bin,
            runner=runner,
        )
        if lan_probe.get("reachable"):
            raw_alias = (alias or q_host.split(".", 1)[0]).strip().lower()
            save_alias = re.sub(r"[^a-z0-9._-]+", "-", raw_alias).strip("-._") or f"lan-{q_host.replace('.', '-')}"
            notes = f"Verified private LAN SSH host ({(eff_user + '@') if eff_user else ''}{q_host})"
            cfg = RemoteHostConfig(
                alias=save_alias[:48],
                hostname=q_host,
                user=eff_user,
                port=int(port or 22),
                identity_file=(identity_file or "").strip(),
                strict_host_key="accept-new",
                enabled=True,
                notes=notes[:240],
            )
            saved = registry.upsert(cfg)
            return {
                "ok": True,
                "connected": True,
                "via": f"lan_ssh:{q_host}",
                "remote_hostname": q_host,
                "registered": saved.to_public_dict(),
                "ssh_probe": lan_probe,
                "ready_for_remote_exec": True,
                "registry_path": str(registry.path),
            }
        return {
            "ok": False,
            "connected": False,
            "error": (
                f"Private LAN host {q_host!r} rejected non-interactive SSH key auth. "
                "Authorize this Mac's public key on the device first, then retry remote_connect."
            ),
            "lan_probe": lan_probe,
            "ssh_config_attempts": ssh_attempts,
            "ssh_config_hosts": [h.get("alias") for h in (ssh_disc.get("hosts") or ())],
            "tailscale_available_peers": ts_res.get("available_peers") or [],
        }

    return {
        "ok": False,
        "connected": False,
        "error": ts_res.get("error") or f"No reachable SSH profile, Tailscale peer, or verified LAN host matched {q!r}.",
        "ssh_config_attempts": ssh_attempts,
        "ssh_config_hosts": [h.get("alias") for h in (ssh_disc.get("hosts") or ())],
        "tailscale_available_peers": ts_res.get("available_peers") or [],
    }


def register_tailscale_peer(
    registry: "RemoteHostRegistry",
    peer_query: str,
    *,
    alias: str = "",
    user: str = "",
    port: int = 22,
    identity_file: str = "",
    probe: bool = True,
    tailscale_bin: str | None = None,
    ssh_bin: str = "ssh",
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> dict[str, Any]:
    """Verify *peer_query* exists on the owner's Tailscale tailnet, register it, and probe SSH.

    Enforces Tailscale as the owner's sole remote-trust boundary for new hosts: unknown
    external IPs not present on the active tailnet are rejected.
    """
    q = (peer_query or "").strip()
    if not q:
        raise RemoteExecError("peer hostname, DNS name, or Tailscale IP is required")
    discovered = discover_tailscale_peers(tailscale_bin=tailscale_bin, runner=runner)
    if not discovered.get("ok"):
        return {
            "ok": False,
            "error": discovered.get("error") or "Unable to inspect Tailscale tailnet",
        }
    scored = sorted(
        (
            (
                _match_score(
                    q,
                    str(p.get("hostname") or ""),
                    str(p.get("dns_name") or ""),
                    str(p.get("tailscale_ip") or ""),
                    str(p.get("suggested_alias") or ""),
                ),
                p,
            )
            for p in (discovered.get("peers") or ())
        ),
        key=lambda item: item[0],
        reverse=True,
    )
    top_score = scored[0][0] if scored else 0
    top_matches = [p for sc, p in scored if sc == top_score and sc >= 50]
    matched: dict[str, Any] | None = None
    if len(top_matches) == 1:
        matched = top_matches[0]
    elif len(top_matches) > 1:
        names = [p.get("hostname") for p in top_matches]
        return {
            "ok": False,
            "error": f"Ambiguous Tailscale peer {q!r}; matches: {names}. Specify the exact hostname or IP.",
            "matches": top_matches,
        }
    if matched is None:
        return {
            "ok": False,
            "error": (
                f"No device matching {q!r} found on your Tailscale network. "
                "Add that computer to your Tailscale account first, then ask me to connect again."
            ),
            "available_peers": [
                {"hostname": p.get("hostname"), "tailscale_ip": p.get("tailscale_ip"), "online": p.get("online"), "os": p.get("os")}
                for p in (discovered.get("peers") or ())
            ],
        }

    chosen_alias = (alias or str(matched.get("suggested_alias") or "")).strip().lower()
    target_ip = str(matched["tailscale_ip"])
    os_name = str(matched.get("os") or "")
    notes = f"Tailscale peer {matched.get('hostname')} ({os_name or 'unknown OS'})"
    cfg = RemoteHostConfig(
        alias=chosen_alias,
        hostname=target_ip,
        user=(user or "").strip(),
        port=int(port or 22),
        identity_file=(identity_file or "").strip(),
        strict_host_key="accept-new",
        enabled=True,
        notes=notes[:240],
    )
    saved = registry.upsert(cfg)
    result: dict[str, Any] = {
        "ok": True,
        "registered": saved.to_public_dict(),
        "peer": matched,
        "registry_path": str(registry.path),
    }
    if probe:
        if not matched.get("online"):
            result["ssh_probe"] = {
                "reachable": False,
                "error": f"{matched.get('hostname')} is currently offline on Tailscale.",
                "setup_hint": f"Power on {matched.get('hostname')} and make sure Tailscale is connected.",
            }
        else:
            result["ssh_probe"] = probe_tailscale_ssh(
                target_ip,
                user=saved.user,
                port=saved.port,
                identity_file=saved.identity_file,
                os_name=os_name,
                ssh_bin=ssh_bin,
                runner=runner,
            )
    return result


@dataclass(frozen=True, slots=True)
class RemoteHostConfig:
    alias: str
    hostname: str
    user: str = ""
    port: int = 22
    identity_file: str = ""
    strict_host_key: str = "accept-new"
    allowed_prefixes: tuple[str, ...] = ()
    enabled: bool = True
    notes: str = ""

    def validated(self) -> RemoteHostConfig:
        if not _ALIAS_RE.match(self.alias):
            raise RemoteExecError(f"Invalid host alias {self.alias!r}")
        if not _HOST_RE.match(self.hostname):
            raise RemoteExecError(f"Invalid hostname {self.hostname!r}")
        if self.user and not _USER_RE.match(self.user):
            raise RemoteExecError(f"Invalid SSH user {self.user!r}")
        if not (1 <= int(self.port) <= 65535):
            raise RemoteExecError(f"Invalid SSH port {self.port!r}")
        if self.strict_host_key not in _VALID_STRICT_MODES:
            raise RemoteExecError(f"strict_host_key must be one of {sorted(_VALID_STRICT_MODES)}")
        if self.identity_file:
            if any(ord(c) < 0x20 or c in ("\x7f",) for c in self.identity_file):
                raise RemoteExecError("identity_file contains control characters")
        return self

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "alias": self.alias,
            "hostname": self.hostname,
            "user": self.user,
            "port": self.port,
            "identity_file": self.identity_file,
            "strict_host_key": self.strict_host_key,
            "allowed_prefixes": list(self.allowed_prefixes),
            "enabled": self.enabled,
            "notes": self.notes,
        }


class RemoteHostRegistry:
    """Owner-managed JSON allowlist of authorized remote hosts (`<state_dir>/remote_hosts.json`)."""

    def __init__(self, config_path: Path) -> None:
        self._path = Path(config_path).expanduser().resolve()

    @property
    def path(self) -> Path:
        return self._path

    def load(self) -> dict[str, RemoteHostConfig]:
        if not self._path.is_file():
            return {}
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        hosts_raw = raw.get("hosts") if isinstance(raw, Mapping) else None
        if not isinstance(hosts_raw, Mapping):
            return {}
        out: dict[str, RemoteHostConfig] = {}
        for alias, entry in hosts_raw.items():
            if not isinstance(entry, Mapping):
                continue
            try:
                cfg = RemoteHostConfig(
                    alias=str(alias),
                    hostname=str(entry.get("hostname") or "").strip(),
                    user=str(entry.get("user") or "").strip(),
                    port=int(entry.get("port") or 22),
                    identity_file=str(entry.get("identity_file") or "").strip(),
                    strict_host_key=str(entry.get("strict_host_key") or "accept-new").strip(),
                    allowed_prefixes=tuple(str(p).strip() for p in (entry.get("allowed_prefixes") or ()) if str(p).strip()),
                    enabled=bool(entry.get("enabled", True)),
                    notes=str(entry.get("notes") or "")[:240],
                ).validated()
                out[cfg.alias] = cfg
            except (RemoteExecError, ValueError, TypeError):
                continue
        return out

    def save(self, hosts: Mapping[str, RemoteHostConfig]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "hosts": {
                alias: {k: v for k, v in asdict(cfg.validated()).items() if k != "alias"}
                for alias, cfg in sorted(hosts.items())
            }
        }
        tmp = self._path.with_name(f".{self._path.name}.tmp.{os.getpid()}")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, self._path)

    def upsert(self, cfg: RemoteHostConfig) -> RemoteHostConfig:
        validated = cfg.validated()
        hosts = self.load()
        hosts[validated.alias] = validated
        self.save(hosts)
        return validated

    def remove(self, alias: str) -> bool:
        hosts = self.load()
        if alias not in hosts:
            return False
        del hosts[alias]
        self.save(hosts)
        return True

    def list_public(self) -> list[dict[str, Any]]:
        return [cfg.to_public_dict() for cfg in self.load().values()]


class LocalSubprocessBackend:
    """Default local execution backend."""

    def __init__(self, workspace: Path) -> None:
        self._workspace = Path(workspace).expanduser().resolve()

    def run(self, command: str, *, timeout_s: float = 30.0) -> dict[str, Any]:
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("PYTHONHOME", "__PYVENV_LAUNCHER__")
        }
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        if sys.platform == "win32":
            ps = shutil.which("pwsh") or shutil.which("powershell")
            local_argv = [ps, "-NoProfile", "-Command", command] if ps else ["cmd", "/c", command]
        else:
            local_argv = ["/bin/sh", "-c", command]
        proc = subprocess.run(
            local_argv,
            cwd=str(self._workspace),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(1.0, min(float(timeout_s), 120.0)),
            env=env,
        )
        return {
            "ok": proc.returncode == 0,
            "host": "local",
            "returncode": proc.returncode,
            "stdout": redact_text(proc.stdout or "")[:16_000],
            "stderr": redact_text(proc.stderr or "")[:8_000],
        }


class SSHBackend:
    """Allowlist-gated non-interactive SSH execution backend (BatchMode=yes)."""

    def __init__(
        self,
        registry: RemoteHostRegistry,
        *,
        ssh_bin: str = "ssh",
        runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    ) -> None:
        self._registry = registry
        self._ssh_bin = ssh_bin
        self._runner = runner

    @staticmethod
    def _is_windows_target(cfg: RemoteHostConfig, command: str, log_file: str = "", shell: str = "auto") -> bool:
        mode = (shell or "auto").strip().lower()
        if mode in ("windows", "powershell", "pwsh", "cmd"):
            return True
        if mode in ("posix", "sh", "bash", "zsh", "linux", "macos"):
            return False
        notes_low = (cfg.notes or "").lower()
        if any(tok in notes_low for tok in ("windows", "os=win", "win32", "win64")):
            return True
        cmd_low = (command or "").lower()
        if any(tok in cmd_low for tok in ("powershell", "pwsh", "cmd.exe", "start-process", "get-process")):
            return True
        if re.search(r"(?:^|[\s\"'])[a-zA-Z]:\\", command or ""):
            return True
        if re.search(r"^[a-zA-Z]:\\|^%TEMP%", (log_file or "").strip(), re.IGNORECASE):
            return True
        return False

    @staticmethod
    def _sanitize_log_file(log_file: str) -> str:
        clean = (log_file or "").strip()
        if not clean:
            return ""
        if len(clean) > 260 or any(ord(c) < 0x20 or c in ("\x7f", "'", '"', "`", ";", "|", "&", "$", "<", ">") for c in clean):
            raise RemoteExecError("log_file contains unsupported characters or exceeds 260 chars")
        return clean

    @staticmethod
    def _is_powershell_command(command: str, shell: str = "auto") -> bool:
        mode = (shell or "auto").strip().lower()
        if mode in ("powershell", "pwsh"):
            return True
        if mode in ("cmd", "bat", "batch"):
            return False
        # Windows PowerShell 5.1 does not support `&&` / `||`; prefer cmd.exe `.bat`
        # whenever command chaining or standard CLI tools are used unless PS syntax is explicit.
        if "&&" in (command or "") or "||" in (command or ""):
            return False
        if re.search(
            r"\b(?:Get|Set|Invoke|Start|Stop|Test|New|Remove|Select|Where|ForEach|Write|Out)-[A-Za-z]+\b|\$env:",
            command or "",
            re.IGNORECASE,
        ):
            return True
        return False

    @classmethod
    def build_background_command(
        cls,
        host: RemoteHostConfig,
        command: str,
        *,
        log_file: str = "",
        shell: str = "auto",
    ) -> tuple[str, str, str]:
        """Wrap ``command`` for detached execution on POSIX or Windows without blocking SSH.

        Prefix allowlists are validated against the *original* command before wrapping.
        On Windows, defaults to a `.bat` + `cmd.exe` launcher (so `&&`, `||`, `cd /d`,
        `pip`, `git`, and merged stdout+stderr logs work cleanly even on PowerShell 5.1),
        switching to `.ps1` when PowerShell cmdlets or ``shell='powershell'`` are used.
        Returns ``(wrapped_command, resolved_log_file, target_os)``.
        """
        cfg = host.validated()
        if not cfg.enabled:
            raise RemoteExecError(f"Remote host {cfg.alias!r} is disabled")
        clean_cmd = (command or "").strip()
        if not clean_cmd or len(clean_cmd) > 8000:
            raise RemoteExecError("command must be 1-8000 characters")
        _check_allowed_prefixes(clean_cmd, cfg)
        clean_log = cls._sanitize_log_file(log_file)
        job_id = uuid.uuid4().hex[:10]
        if cls._is_windows_target(cfg, clean_cmd, clean_log, shell=shell):
            log_expr = (
                f"'{clean_log}'"
                if clean_log
                else f"(Join-Path $env:TEMP 'jaeger_bg_{job_id}.log')"
            )
            use_ps = cls._is_powershell_command(clean_cmd, shell=shell)
            if use_ps:
                cmd_b64 = base64.b64encode(clean_cmd.encode("utf-8")).decode("ascii")
                ps_script = (
                    "$ErrorActionPreference='Stop';"
                    f"$log={log_expr};"
                    "$runner=$log+'.ps1';"
                    "$launch=$log+'.launch.bat';"
                    f"[System.IO.File]::WriteAllText($runner,[System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{cmd_b64}')),[System.Text.UTF8Encoding]::new($false));"
                    "$lbody=\"@echo off`r`npowershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File `\"$runner`\" > `\"$log`\" 2>&1`r`necho JAEGER_BG_EXIT=%ERRORLEVEL% >> `\"$log`\"`r`n\";"
                    "[System.IO.File]::WriteAllText($launch,$lbody,[System.Text.UTF8Encoding]::new($false));"
                    "$cmdLine='cmd.exe /c \"'+$launch+'\"';"
                    "$r=Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{CommandLine=$cmdLine} -ErrorAction SilentlyContinue;"
                    "if($r -and $r.ReturnValue -eq 0 -and $r.ProcessId){"
                    "Write-Output ('JAEGER_BG_PID='+$r.ProcessId);Write-Output 'JAEGER_BG_DETACH=wmi'"
                    "}else{"
                    "$p=Start-Process -FilePath 'cmd.exe' -ArgumentList ('/c \"'+$launch+'\"') -WindowStyle Hidden -PassThru;"
                    "Write-Output ('JAEGER_BG_PID='+$p.Id);Write-Output 'JAEGER_BG_DETACH=start_process'"
                    "};"
                    "Write-Output ('JAEGER_BG_LOG='+$log);"
                    "Write-Output 'JAEGER_BG_RUNNER=powershell'"
                )
            else:
                bat_body = f"@echo off\r\n{clean_cmd}\r\n"
                bat_b64 = base64.b64encode(bat_body.encode("utf-8")).decode("ascii")
                ps_script = (
                    "$ErrorActionPreference='Stop';"
                    f"$log={log_expr};"
                    "$runner=$log+'.bat';"
                    "$launch=$log+'.launch.bat';"
                    f"[System.IO.File]::WriteAllText($runner,[System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('{bat_b64}')),[System.Text.UTF8Encoding]::new($false));"
                    "$lbody=\"@echo off`r`ncall `\"$runner`\" > `\"$log`\" 2>&1`r`necho JAEGER_BG_EXIT=%ERRORLEVEL% >> `\"$log`\"`r`n\";"
                    "[System.IO.File]::WriteAllText($launch,$lbody,[System.Text.UTF8Encoding]::new($false));"
                    "$cmdLine='cmd.exe /c \"'+$launch+'\"';"
                    "$r=Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{CommandLine=$cmdLine} -ErrorAction SilentlyContinue;"
                    "if($r -and $r.ReturnValue -eq 0 -and $r.ProcessId){"
                    "Write-Output ('JAEGER_BG_PID='+$r.ProcessId);Write-Output 'JAEGER_BG_DETACH=wmi'"
                    "}else{"
                    "$p=Start-Process -FilePath 'cmd.exe' -ArgumentList ('/c \"'+$launch+'\"') -WindowStyle Hidden -PassThru;"
                    "Write-Output ('JAEGER_BG_PID='+$p.Id);Write-Output 'JAEGER_BG_DETACH=start_process'"
                    "};"
                    "Write-Output ('JAEGER_BG_LOG='+$log);"
                    "Write-Output 'JAEGER_BG_RUNNER=cmd'"
                )
            encoded = base64.b64encode(ps_script.encode("utf-16le")).decode("ascii")
            wrapped = f"powershell -NoProfile -NonInteractive -EncodedCommand {encoded}"
            return wrapped, (clean_log or f"%TEMP%\\jaeger_bg_{job_id}.log"), "windows"
        resolved_log = clean_log or f"/tmp/jaeger_bg_{job_id}.log"
        wrapped = (
            f"nohup /bin/sh -c {shlex.quote(clean_cmd + '; rc=$?; echo JAEGER_BG_EXIT=$rc')} "
            f"> {shlex.quote(resolved_log)} 2>&1 < /dev/null & "
            f"pid=$!; echo \"JAEGER_BG_PID=$pid\"; echo \"JAEGER_BG_LOG={resolved_log}\""
        )
        return wrapped, resolved_log, "posix"

    def build_argv(self, host: RemoteHostConfig, command: str, *, _skip_prefix_check: bool = False) -> list[str]:
        cfg = host.validated()
        if not cfg.enabled:
            raise RemoteExecError(f"Remote host {cfg.alias!r} is disabled")
        clean_cmd = (command or "").strip()
        max_len = 16_000 if _skip_prefix_check else 8000
        if not clean_cmd or len(clean_cmd) > max_len:
            raise RemoteExecError(f"command must be 1-{max_len} characters")
        if not _skip_prefix_check:
            _check_allowed_prefixes(clean_cmd, cfg)
        argv = [
            self._ssh_bin,
            "-n",
            "-T",
            "-a",
            "-x",
            "-o", "ClearAllForwardings=yes",
            "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=10",
            "-o", f"StrictHostKeyChecking={cfg.strict_host_key}",
            "-p", str(cfg.port),
        ]
        if cfg.identity_file:
            key_path = str(Path(cfg.identity_file).expanduser())
            argv.extend(["-i", key_path])
        target = f"{cfg.user}@{cfg.hostname}" if cfg.user else cfg.hostname
        argv.extend(["--", target, clean_cmd])
        return argv

    def _resolve_host(self, hosts: Mapping[str, RemoteHostConfig], host_alias: str) -> RemoteHostConfig | None:
        raw = (host_alias or "").strip()
        if not raw:
            return None
        if raw in hosts:
            return hosts[raw]
        low = raw.lower()
        # Fail-closed resolution strictly across owner-allowlisted hosts:
        # match case-insensitive alias, hostname, or recorded remote=<hostname> note.
        matches: list[RemoteHostConfig] = []
        for cfg in hosts.values():
            if not cfg.enabled:
                continue
            remote_tag = ""
            m = re.search(r"\bremote=([A-Za-z0-9._-]+)", cfg.notes or "", re.IGNORECASE)
            if m:
                remote_tag = m.group(1).lower()
            if low in {cfg.alias.lower(), cfg.hostname.lower(), remote_tag} - {""}:
                matches.append(cfg)
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            # Prefer explicit LAN alias when multiple entries refer to the same remote machine.
            lan = [c for c in matches if "lan" in c.alias.lower()]
            if len(lan) == 1:
                return lan[0]
        return None

    @staticmethod
    def _coerce_output(raw: str | bytes | None) -> str:
        if raw is None:
            return ""
        if isinstance(raw, bytes):
            return raw.decode("utf-8", errors="replace")
        return str(raw)

    def run(
        self,
        command: str,
        *,
        host_alias: str,
        timeout_s: float = 30.0,
        background: bool = False,
        log_file: str = "",
        shell: str = "auto",
    ) -> dict[str, Any]:
        hosts = self._registry.load()
        cfg = self._resolve_host(hosts, host_alias)
        if cfg is None:
            avail = sorted(k for k, v in hosts.items() if v.enabled)
            hint = f" Available aliases: {', '.join(avail)}." if avail else ""
            raise RemoteExecError(
                f"Remote host {host_alias!r} is not in owner allowlist ({self._registry.path}).{hint}"
            )
        target_os = ""
        resolved_log = ""
        if background:
            wrapped, resolved_log, target_os = self.build_background_command(
                cfg, command, log_file=log_file, shell=shell
            )
            argv = self.build_argv(cfg, wrapped, _skip_prefix_check=True)
            effective_timeout = max(5.0, min(float(timeout_s), 30.0))
        else:
            argv = self.build_argv(cfg, command)
            effective_timeout = max(1.0, min(float(timeout_s), 120.0))

        exec_fn = self._runner or subprocess.run
        extra_kw: dict[str, Any] = {"encoding": "utf-8", "errors": "replace"} if self._runner is None else {}
        try:
            proc = exec_fn(
                argv,
                capture_output=True,
                text=True,
                timeout=effective_timeout,
                **extra_kw,
            )
        except subprocess.TimeoutExpired as exc:
            partial_out = redact_text(self._coerce_output(exc.stdout))[:16_000]
            partial_err = redact_text(self._coerce_output(exc.stderr))[:8_000]
            return {
                "ok": False,
                "timed_out": True,
                "host": cfg.alias,
                "hostname": cfg.hostname,
                "returncode": -1,
                "timeout_s": effective_timeout,
                "stdout": partial_out,
                "stderr": partial_err,
                "error": (
                    f"Remote command on {cfg.alias!r} timed out after {effective_timeout:.1f}s. "
                    "Do NOT retry the same blocking command in a loop. For installs, git clones, "
                    "downloads, or builds, re-run with background=true and poll its log_file / pid "
                    "with short status checks."
                ),
            }

        stdout = redact_text(proc.stdout or "")[:16_000]
        stderr = redact_text(proc.stderr or "")[:8_000]
        res: dict[str, Any] = {
            "ok": proc.returncode == 0,
            "host": cfg.alias,
            "hostname": cfg.hostname,
            "returncode": proc.returncode,
            "stdout": stdout,
            "stderr": stderr,
        }
        if background:
            pid_match = re.search(r"JAEGER_BG_PID=(\d+)", stdout)
            log_match = re.search(r"JAEGER_BG_LOG=([^\r\n]+)", stdout)
            err_match = re.search(r"JAEGER_BG_ERR=([^\r\n]+)", stdout)
            final_log = log_match.group(1).strip() if log_match else resolved_log
            res["background"] = True
            res["target_os"] = target_os
            res["pid"] = int(pid_match.group(1)) if pid_match else None
            res["log_file"] = final_log
            if err_match:
                res["stderr_log_file"] = err_match.group(1).strip()
            if target_os == "windows":
                res["poll_hint"] = (
                    f"Poll progress with short remote_exec calls: "
                    f"Get-Content '{final_log}' -Tail 40 (and check Get-Process -Id {res['pid']} -ErrorAction SilentlyContinue)."
                )
            else:
                res["poll_hint"] = (
                    f"Poll progress with short remote_exec calls: "
                    f"tail -n 40 {shlex.quote(final_log)} (and check ps -p {res['pid'] or 0})."
                )
        return res
