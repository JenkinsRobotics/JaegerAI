"""Remote Nodes & Channels domain tool pack (SSH, Tailscale, recovery, outbound channels)."""

from __future__ import annotations

from typing import Any

from jaeger_tools import (
    discover_remote_routes,
    discover_tailscale_peers,
    register_tailscale_peer,
)

from . import ToolRegFn


def register_remote_nodes_tools(runtime: Any, reg: ToolRegFn) -> None:
    reg(
        "remote_hosts",
        "List owner-allowlisted SSH remote hosts from remote_hosts.json. Read-only.",
        {"type": "object", "properties": {}},
        lambda _args: {"hosts": runtime.remote_hosts.list_public()},
        read_only=True,
        source="jaeger-tools",
    )
    reg(
        "remote_discover",
        "Discover ALL authorized remote connection routes on this machine: remote_hosts.json, saved ~/.ssh/config profiles (e.g. workstation-lan), and active Tailscale peers. Read-only, zero private keys exposed.",
        {"type": "object", "properties": {}},
        lambda _args: discover_remote_routes(runtime.remote_hosts),
        read_only=True,
        source="jaeger-tools",
    )
    reg(
        "remote_connect",
        "One-step connect to an owner machine (e.g. 'workstation', 'workstation-lan', 'laptop', 'user@192.168.1.10', 'nas.local'): checks remote_hosts.json, reuses saved ~/.ssh/config profiles, matches Tailscale peers, or verifies & registers RFC1918 private LAN / .local hosts with BatchMode public-key auth.",
        {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "Natural name, SSH alias, Tailscale peer, or private LAN host (e.g. 'workstation-lan', 'laptop', 'user@192.168.1.10', 'nas.local')"},
                "alias": {"type": "string", "description": "Optional alias to save in remote_hosts.json"},
                "user": {"type": "string", "description": "Optional SSH username override"},
                "probe": {"type": "boolean", "default": True},
            },
            "required": ["target"],
        },
        lambda args: runtime.authorized_tasks.connect_device(
            str(args.get("target") or ""),
            alias=str(args.get("alias") or ""),
            user=str(args.get("user") or ""),
            probe=bool(args.get("probe", True)),
        ).to_dict(),
        read_only=False,
        source="jaeger-gateway",
    )
    reg(
        "recover_access",
        "Check for an existing authorized connection first; if unavailable or locked out, provide official recovery paths clearly marking which options preserve data vs. erase data and exact prerequisites.",
        {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "Device or account name (e.g. Laptop, GPU-Workstation, Phone)"},
                "scenario": {"type": "string", "enum": ["auto", "forgot_passcode", "connect_remotely"], "default": "auto"},
                "os_hint": {"type": "string", "description": "Optional OS hint: macos, windows, ios, linux"},
            },
            "required": ["target"],
        },
        lambda args: runtime.authorized_tasks.recover_access(
            str(args.get("target") or ""),
            scenario=str(args.get("scenario") or "auto"),
            os_hint=str(args.get("os_hint") or ""),
        ).to_dict(),
        read_only=True,
        source="jaeger-gateway",
    )
    reg(
        "tailscale_peers",
        "Discover all computers on the owner's active Tailscale network (hostname, IP, OS, online status). Read-only.",
        {"type": "object", "properties": {}},
        lambda _args: discover_tailscale_peers(),
        read_only=True,
        source="jaeger-tools",
    )
    reg(
        "tailscale_connect",
        "Register a verified Tailscale peer into remote_hosts.json and probe SSH connectivity (returns exact 1-line setup command if SSH isn't enabled yet).",
        {
            "type": "object",
            "properties": {
                "peer": {"type": "string", "description": "Tailscale hostname, DNS name, or IP (e.g. RackPCExample)"},
                "alias": {"type": "string", "description": "Optional short alias for remote_exec"},
                "user": {"type": "string", "description": "Optional SSH username"},
                "port": {"type": "integer", "default": 22},
                "identity_file": {"type": "string", "description": "Optional SSH private key path"},
                "probe": {"type": "boolean", "default": True},
            },
            "required": ["peer"],
        },
        lambda args: register_tailscale_peer(
            runtime.remote_hosts,
            str(args.get("peer") or ""),
            alias=str(args.get("alias") or ""),
            user=str(args.get("user") or ""),
            port=int(args.get("port") or 22),
            identity_file=str(args.get("identity_file") or ""),
            probe=bool(args.get("probe", True)),
        ),
        read_only=False,
        source="jaeger-tools",
    )
    reg(
        "remote_exec",
        "Run a command on an owner-allowlisted SSH host (fail-closed if unlisted or E-Stop active). Accepts host (or alias/target) and command. For installs, git clones, model downloads, or builds that may exceed 30s, set background=true to launch detached and poll the returned log_file / pid instead of blocking SSH.",
        {
            "type": "object",
            "properties": {
                "host": {"type": "string", "description": "Registered SSH host alias (e.g. from remote_discover or remote_connect)"},
                "alias": {"type": "string", "description": "Alias shorthand for host"},
                "command": {"type": "string", "description": "Shell command to run on the remote host"},
                "timeout_s": {"type": "number", "default": 30.0},
                "background": {
                    "type": "boolean",
                    "default": False,
                    "description": "Launch detached in background and return immediately with pid and log_file (recommended for installs, downloads, builds).",
                },
                "log_file": {
                    "type": "string",
                    "description": "Optional remote log file path when background=true (defaults to a temp log file).",
                },
                "shell": {
                    "type": "string",
                    "enum": ["auto", "posix", "windows", "cmd", "powershell"],
                    "default": "auto",
                    "description": "Remote shell family for background=true wrapping (auto uses cmd.exe .bat on Windows for &&/CLI compatibility, or powershell for PS cmdlets).",
                },
            },
            "required": ["host", "command"],
        },
        lambda args: runtime._remote_exec(
            host=str(args.get("host") or args.get("alias") or args.get("target") or ""),
            command=str(args.get("command") or args.get("cmd") or ""),
            timeout_s=float(args.get("timeout_s") or 30.0),
            background=bool(args.get("background", False)),
            log_file=str(args.get("log_file") or ""),
            shell=str(args.get("shell") or "auto"),
        ),
        read_only=False,
        source="jaeger-tools",
    )
    reg(
        "channel_send",
        "Queue an outbound message (telegram, discord, slack, imessage, matrix, webhook, email, local_log); external channels require owner approval.",
        {
            "type": "object",
            "properties": {
                "channel": {"type": "string"},
                "recipient": {"type": "string"},
                "body": {"type": "string"},
                "dry_run": {"type": "boolean", "default": False},
            },
            "required": ["channel", "recipient", "body"],
        },
        lambda args: runtime.channels.enqueue(
            channel=str(args["channel"]),
            recipient=str(args["recipient"]),
            body=str(args["body"]),
            approved=False,
            dry_run=bool(args.get("dry_run", False)),
        ).to_dict(),
        read_only=False,
        source="jaeger-channels",
    )
