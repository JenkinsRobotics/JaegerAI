"""Apple Home & Apple Shortcuts adapter for macOS (HomeClaw Mac Catalyst bridge + native Shortcuts).

Apple's Home.app has no AppleScript dictionary and HomeKit.framework (HMHomeManager) requires
a signed Mac Catalyst app with the ``com.apple.developer.homekit`` entitlement.

This standalone module provides two complementary layers:
1. Native Apple Shortcuts CLI (``shortcuts list`` / ``shortcuts run``) — works out of the box
   on macOS for existing Home scenes and shortcuts with zero extra apps.
2. HomeClaw Mac Catalyst bridge (MIT, Mac App Store id6759682551) — detects installation,
   offers one-click install/launch, connects via bundled stdio MCP or loopback HTTP MCP
   (``http://127.0.0.1:9090/mcp``), and exposes full deep HomeKit management (control,
   rooms, zones, groups, renaming accessories/services/rooms, scenes, and automations).
"""

from __future__ import annotations

import json
import platform
import shutil
import subprocess
import urllib.request
from pathlib import Path
from typing import Any, Sequence

import logging
logger = logging.getLogger(__name__)

HOMECLAW_MAS_ID = "6759682551"
HOMECLAW_APP_STORE_URL = f"https://apps.apple.com/us/app/homeclaw/id{HOMECLAW_MAS_ID}?mt=12"
HOMECLAW_MAS_URL = f"macappstore://apps.apple.com/us/app/homeclaw/id{HOMECLAW_MAS_ID}?mt=12"
HOMECLAW_HTTP_MCP_URL = "http://127.0.0.1:9090/mcp"
HOMECLAW_HTTP_HEALTH_URL = "http://127.0.0.1:9090/healthz"

SECURITY_SENSITIVE_KEYWORDS: frozenset[str] = frozenset({
    "lock",
    "unlock",
    "garage",
    "security",
    "alarm",
    "disarm",
    "door",
    "gate",
})

DESTRUCTIVE_HOME_ACTIONS: frozenset[str] = frozenset({
    "remove_accessory",
    "remove_room",
    "delete_scene",
    "delete_group",
    "delete_zone",
    "remove",
    "delete",
})


def _is_macos() -> bool:
    return platform.system() == "Darwin"


def find_homeclaw_app() -> Path | None:
    """Locate installed HomeClaw.app bundle in standard macOS Applications folders."""
    candidates = (
        Path("/Applications/HomeClaw.app"),
        Path.home() / "Applications/HomeClaw.app",
    )
    for app in candidates:
        if app.is_dir():
            return app
    return None


def find_homeclaw_mcp_script(app_path: Path | None = None) -> Path | None:
    """Locate HomeClaw's bundled stdio MCP server script inside HomeClaw.app."""
    app = app_path or find_homeclaw_app()
    if app is None:
        return None
    for rel in (
        "Contents/Resources/mcp-server.js",
        "Contents/Resources/mcp/mcp-server.js",
    ):
        cand = app / rel
        if cand.is_file():
            return cand
    return None


def find_homeclaw_cli(app_path: Path | None = None) -> str | None:
    """Locate ``homeclaw-cli`` on PATH or inside HomeClaw.app."""
    found = shutil.which("homeclaw-cli")
    if found:
        return found
    app = app_path or find_homeclaw_app()
    candidates = [
        Path("/usr/local/bin/homeclaw-cli"),
        Path("/opt/homebrew/bin/homeclaw-cli"),
        Path.home() / ".local/bin/homeclaw-cli",
    ]
    if app is not None:
        candidates.insert(0, app / "Contents/MacOS/homeclaw-cli")
        candidates.insert(1, app / "Contents/Resources/homeclaw-cli")
    for cand in candidates:
        if cand.is_file():
            return str(cand)
    return None


def is_homeclaw_running() -> bool:
    """True when the HomeClaw Mac Catalyst menu-bar process is currently running."""
    if not _is_macos():
        return False
    try:
        proc = subprocess.run(
            ["pgrep", "-x", "HomeClaw"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        return proc.returncode == 0
    except OSError as exc:
        logger.debug("is_homeclaw_running: suppressed %s: %s", type(exc).__name__, exc)
        return False


def probe_homeclaw_http_mcp(timeout_s: float = 1.0) -> bool:
    """True when HomeClaw's optional Streamable HTTP MCP listener (:9090) is healthy."""
    try:
        with urllib.request.urlopen(HOMECLAW_HTTP_HEALTH_URL, timeout=timeout_s) as resp:  # noqa: S310 (loopback)
            return resp.status == 200
    except OSError as exc:
        logger.debug("probe_homeclaw_http_mcp: suppressed %s: %s", type(exc).__name__, exc)
        return False


def list_shortcuts(*, timeout_s: float = 8.0) -> dict[str, Any]:
    """List installed macOS Shortcuts (including Apple Home scenes/shortcuts)."""
    if not _is_macos():
        return {"ok": False, "error": "Apple Shortcuts is only available on macOS.", "shortcuts": []}
    cli = shutil.which("shortcuts")
    if not cli:
        return {"ok": False, "error": "macOS `shortcuts` CLI not found.", "shortcuts": []}
    try:
        proc = subprocess.run(
            [cli, "list"],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        if proc.returncode != 0:
            return {
                "ok": False,
                "error": (proc.stderr or proc.stdout or f"shortcuts exited {proc.returncode}").strip(),
                "shortcuts": [],
            }
        items = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
        return {"ok": True, "count": len(items), "shortcuts": items}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "error": str(exc), "shortcuts": []}


def run_shortcut(
    name: str,
    *,
    input_text: str | None = None,
    approved: bool = False,
    timeout_s: float = 30.0,
) -> dict[str, Any]:
    """Run a named macOS Shortcut via ``shortcuts run`` with fail-closed safety on lock/alarm names."""
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("shortcut name is required")
    if not _is_macos():
        return {"ok": False, "error": "Apple Shortcuts is only available on macOS."}
    lower = clean_name.lower()
    if not approved and any(tok in lower for tok in SECURITY_SENSITIVE_KEYWORDS):
        return {
            "ok": False,
            "approval_required": True,
            "shortcut": clean_name,
            "error": (
                f"Shortcut {clean_name!r} appears security-sensitive (lock/garage/alarm). "
                "Re-run with explicit owner confirmation (approved=True)."
            ),
        }
    cli = shutil.which("shortcuts")
    if not cli:
        return {"ok": False, "error": "macOS `shortcuts` CLI not found."}
    cmd = [cli, "run", clean_name]
    try:
        proc = subprocess.run(
            cmd,
            input=input_text if input_text is not None else None,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        return {
            "ok": proc.returncode == 0,
            "shortcut": clean_name,
            "returncode": proc.returncode,
            "output": (proc.stdout or "").strip(),
            "error": (proc.stderr or "").strip() if proc.returncode != 0 else "",
        }
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "shortcut": clean_name, "error": str(exc)}


def home_bridge_status() -> dict[str, Any]:
    """Inspect live readiness of Apple Home (HomeClaw Mac Catalyst bridge + native Apple Shortcuts)."""
    app_path = find_homeclaw_app()
    mcp_script = find_homeclaw_mcp_script(app_path)
    cli_path = find_homeclaw_cli(app_path)
    running = is_homeclaw_running() if app_path is not None else False
    http_mcp_ready = probe_homeclaw_http_mcp()
    shortcuts_res = list_shortcuts(timeout_s=4.0) if _is_macos() else {"ok": False, "shortcuts": []}
    node_path = shutil.which("node")

    if http_mcp_ready:
        recommended_transport = "streamable_http"
    elif mcp_script is not None and node_path:
        recommended_transport = "stdio"
    else:
        recommended_transport = "install_required"

    return {
        "ok": True,
        "platform": platform.system(),
        "macos": _is_macos(),
        "homeclaw_installed": app_path is not None,
        "homeclaw_app_path": str(app_path) if app_path else "",
        "homeclaw_running": running,
        "homeclaw_cli_path": cli_path or "",
        "homeclaw_mcp_script": str(mcp_script) if mcp_script else "",
        "homeclaw_http_mcp_ready": http_mcp_ready,
        "homeclaw_http_mcp_url": HOMECLAW_HTTP_MCP_URL,
        "homeclaw_app_store_url": HOMECLAW_APP_STORE_URL,
        "node_available": bool(node_path),
        "mas_available": bool(shutil.which("mas")),
        "recommended_transport": recommended_transport,
        "shortcuts_available": bool(shortcuts_res.get("ok")),
        "shortcuts_count": len(shortcuts_res.get("shortcuts") or []),
        "shortcuts_sample": (shortcuts_res.get("shortcuts") or [])[:12],
    }


def install_or_open_homeclaw(*, try_mas: bool = True) -> dict[str, Any]:
    """Install HomeClaw via `mas` if available, else open its Mac App Store page directly."""
    if not _is_macos():
        return {"ok": False, "error": "HomeClaw is only available on macOS."}
    existing = find_homeclaw_app()
    if existing is not None:
        return launch_homeclaw(existing)
    mas_bin = shutil.which("mas")
    if try_mas and mas_bin:
        try:
            proc = subprocess.run(
                [mas_bin, "install", HOMECLAW_MAS_ID],
                capture_output=True,
                text=True,
                timeout=120.0,
                check=False,
            )
            if proc.returncode == 0 and find_homeclaw_app() is not None:
                launched = launch_homeclaw()
                return {
                    "ok": True,
                    "method": "mas",
                    "installed": True,
                    "launched": bool(launched.get("ok")),
                    "message": "Installed HomeClaw from the Mac App Store and launched it. Grant HomeKit permission when prompted.",
                    "status": home_bridge_status(),
                }
        except (OSError, subprocess.SubprocessError) as exc:
            logger.debug("install_or_open_homeclaw: suppressed %s: %s", type(exc).__name__, exc)
    # Open Mac App Store directly on the HomeClaw listing
    try:
        subprocess.run(["/usr/bin/open", HOMECLAW_MAS_URL], check=False, timeout=5.0)
        return {
            "ok": True,
            "method": "mac_app_store",
            "installed": False,
            "url": HOMECLAW_APP_STORE_URL,
            "message": (
                "Opened HomeClaw in the Mac App Store. Click Get/Install, launch HomeClaw once to grant "
                "HomeKit permission, then click Enable Apple Home here."
            ),
            "status": home_bridge_status(),
        }
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "error": str(exc), "url": HOMECLAW_APP_STORE_URL}


def launch_homeclaw(app_path: Path | None = None) -> dict[str, Any]:
    """Launch HomeClaw.app so its local HomeKit socket & MCP bridge are online."""
    if not _is_macos():
        return {"ok": False, "error": "HomeClaw is only available on macOS."}
    app = app_path or find_homeclaw_app()
    if app is None:
        return {
            "ok": False,
            "installed": False,
            "error": "HomeClaw.app is not installed yet.",
            "app_store_url": HOMECLAW_APP_STORE_URL,
        }
    try:
        proc = subprocess.run(
            ["/usr/bin/open", "-a", str(app)],
            capture_output=True,
            text=True,
            timeout=8.0,
            check=False,
        )
        return {
            "ok": proc.returncode == 0,
            "installed": True,
            "app_path": str(app),
            "message": "Launched HomeClaw.app. Grant HomeKit permission if prompted.",
            "error": (proc.stderr or "").strip() if proc.returncode != 0 else "",
        }
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "error": str(exc)}


def run_homeclaw_cli(
    args: Sequence[str],
    *,
    approved: bool = False,
    timeout_s: float = 20.0,
) -> dict[str, Any]:
    """Invoke ``homeclaw-cli`` with JSON output and fail-closed checks on locks/destructive removals."""
    if not _is_macos():
        return {"ok": False, "error": "Apple HomeKit bridge is only available on macOS."}
    cli = find_homeclaw_cli()
    if not cli:
        return {
            "ok": False,
            "installed": False,
            "error": "HomeClaw CLI not found. Install and enable the Apple Home (HomeClaw) extension in Settings → Integrations.",
            "app_store_url": HOMECLAW_APP_STORE_URL,
        }
    cmd_args = [str(a) for a in args if str(a).strip()]
    joined_lower = " ".join(cmd_args).lower()
    if not approved:
        if any(act in cmd_args for act in DESTRUCTIVE_HOME_ACTIONS):
            return {
                "ok": False,
                "approval_required": True,
                "error": "Destructive HomeKit management action requires explicit owner confirmation (approved=True).",
            }
        if ("set" in cmd_args or "control" in cmd_args) and any(tok in joined_lower for tok in SECURITY_SENSITIVE_KEYWORDS):
            return {
                "ok": False,
                "approval_required": True,
                "error": "Security-sensitive HomeKit control (lock/garage/alarm) requires explicit owner confirmation (approved=True).",
            }
    full_cmd = [cli, *cmd_args]
    if "--json" not in full_cmd:
        full_cmd.append("--json")
    try:
        proc = subprocess.run(
            full_cmd,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        stdout = (proc.stdout or "").strip()
        stderr = (proc.stderr or "").strip()
        parsed: Any = None
        if stdout:
            try:
                parsed = json.loads(stdout)
            except ValueError:
                parsed = None
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "data": parsed,
            "output": stdout if parsed is None else "",
            "error": stderr if proc.returncode != 0 else "",
        }
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "error": str(exc)}


__all__ = [
    "DESTRUCTIVE_HOME_ACTIONS",
    "HOMECLAW_APP_STORE_URL",
    "HOMECLAW_HTTP_HEALTH_URL",
    "HOMECLAW_HTTP_MCP_URL",
    "HOMECLAW_MAS_ID",
    "HOMECLAW_MAS_URL",
    "SECURITY_SENSITIVE_KEYWORDS",
    "find_homeclaw_app",
    "find_homeclaw_cli",
    "find_homeclaw_mcp_script",
    "home_bridge_status",
    "install_or_open_homeclaw",
    "is_homeclaw_running",
    "launch_homeclaw",
    "list_shortcuts",
    "probe_homeclaw_http_mcp",
    "run_homeclaw_cli",
    "run_shortcut",
]
