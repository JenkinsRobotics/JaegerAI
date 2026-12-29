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

import logging
logger = logging.getLogger(__name__)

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

from .remote_exec_backends import (
    _SHELL_CHAIN_METACHARS_RE,
    _check_allowed_prefixes,
    LocalSubprocessBackend,
    RemoteHostConfig,
    RemoteHostRegistry,
    SSHBackend,
)
from .remote_exec_tailscale import (
    ExecutionBackend,
    RemoteExecError,
    TailscalePeer,
    _ALIAS_RE,
    _HOST_RE,
    _QUERY_FILLER_WORDS,
    _TAILSCALE_CANDIDATES,
    _USER_RE,
    _VALID_STRICT_MODES,
    _parse_tailscale_peer,
    discover_tailscale_peers,
    find_tailscale_bin,
)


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
            except ValueError as exc:
                logger.debug("discover_ssh_config_hosts: suppressed %s: %s", type(exc).__name__, exc)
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
    except ValueError as exc:
        logger.debug("_is_private_lan_target: suppressed %s: %s", type(exc).__name__, exc)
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


