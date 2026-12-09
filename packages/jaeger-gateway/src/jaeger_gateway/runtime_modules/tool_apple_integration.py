"""Apple PIM native bridge, HomeClaw/Shortcuts home control, CoreAudio output, and owner timeline."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Mapping
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .mcp_registry_service import delete_mcp_server, upsert_mcp_server


def native_macos_tool(rt: Any, family: str, args: Mapping[str, Any]) -> dict[str, Any]:
    """Deliver an approved Apple-app call through the signed Jaeger Mac app."""
    try:
        token = (rt.state_dir / "run/nexus-native.token").read_text(encoding="ascii").strip()
    except OSError:
        token = ""
    if not token:
        return {"ok": False, "error": "Jaeger Mac app native bridge is unavailable. Open Jaeger AI.app and try again."}
    base = (os.environ.get("JAEGER_NEXUS_URL") or "http://127.0.0.1:8798").rstrip("/")
    request = Request(
        base + "/native/macos-tool",
        data=json.dumps({"family": family, "args": dict(args)}).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "X-Jaeger-Request": "1",
            "X-Jaeger-Native": token,
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=45) as response:  # noqa: S310
            result = json.loads(response.read())
    except HTTPError as exc:
        try:
            detail = json.loads(exc.read() or b"{}").get("error")
        except Exception:  # noqa: BLE001
            detail = None
        return {"ok": False, "error": detail or f"Jaeger Mac app bridge returned HTTP {exc.code}"}
    except (OSError, URLError, ValueError) as exc:
        return {"ok": False, "error": f"Jaeger Mac app native bridge failed: {exc}"}
    return result if isinstance(result, dict) else {"ok": False, "error": "Invalid Jaeger Mac app response"}


def apple_calendar_tool(rt: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    return native_macos_tool(rt, "calendar", args)


def apple_reminders_tool(rt: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    return native_macos_tool(rt, "reminders", args)


def apple_notes_tool(rt: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    return native_macos_tool(rt, "notes", args)


def sample_passive_presence(rt: Any, *, min_interval_s: float = 120.0) -> bool:
    """Throttled ActivityWatch-style macOS HIDIdleTime + frontmost app heartbeat."""
    if sys.platform != "darwin" or rt.portable_core:
        return False
    now_mono = time.monotonic()
    last = float(getattr(rt, "_last_presence_sample_mono", 0.0) or 0.0)
    if min_interval_s > 0.0 and last > 0.0 and (now_mono - last) < min_interval_s:
        return False
    try:
        if not rt.identity.owner_model.snapshot().get("learning"):
            return False
        rt._last_presence_sample_mono = now_mono
        res = rt.identity.routine_learning.sample_macos_presence()
        return bool(res.get("ok"))
    except Exception:  # noqa: BLE001
        return False


def owner_timeline_tool(rt: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    action = str(args.get("action") or "timeline").strip().lower()
    rl = rt.identity.routine_learning
    if action == "timeline":
        return rl.query_timeline(
            hours=float(args.get("hours") or 24.0),
            date_str=str(args["date"]).strip() if args.get("date") else None,
        )
    if action == "sample_presence":
        return rl.sample_macos_presence()
    if action == "import_screentime":
        return rl.import_screentime_knowledgec(days=int(args.get("days") or 7))
    if action == "synthesize_routines":
        return rl.synthesize_routines(days=int(args.get("days") or 14), sync_owner_model=True)
    if action == "routines":
        return {
            "ok": True,
            "routines": rl.list_routines(include_superseded=bool(args.get("include_superseded"))),
        }
    return {"ok": False, "error": f"Unknown owner_timeline action: {action}"}


def audio_output_tool(args: Mapping[str, Any]) -> dict[str, Any]:
    from jaeger_droid import list_coreaudio_devices, set_default_coreaudio_output

    action = str(args.get("action") or "list").strip().lower()
    info = list_coreaudio_devices()
    outputs = [d for d in (info.get("devices") or []) if isinstance(d, dict) and d.get("has_output")]
    if action == "list":
        return {
            "ok": bool(info.get("ok")),
            "default_output": info.get("default_output"),
            "outputs": outputs,
            "note": "Jaeger's own voice automatically stays on Mac internal speakers while Safari/media follow default_output.",
        }
    if action == "set_output":
        query = str(args.get("device") or "").strip()
        if not query:
            return {"ok": False, "error": "device name or id is required", "outputs": outputs}
        target = None
        if query.isdigit():
            qid = int(query)
            target = next((d for d in outputs if int(d.get("id") or 0) == qid), None)
        if target is None:
            low = query.lower()
            physical = [d for d in outputs if not d.get("is_virtual")] or outputs
            target = next((d for d in physical if low in str(d.get("name") or "").lower()), None)
            if target is None:
                target = next((d for d in outputs if low in str(d.get("name") or "").lower()), None)
            if target is None and any(k in low for k in ("monitor", "display", "screen", "external")):
                target = next(
                    (
                        d
                        for d in physical
                        if str(d.get("transport") or "").lower() != "bltn"
                        and any(t in str(d.get("name") or "").lower() for t in ("display", "monitor", "hdmi", "lg", "dell", "studio display"))
                    ),
                    None,
                ) or next((d for d in physical if str(d.get("transport") or "").lower() != "bltn"), None)
            if target is None and any(k in low for k in ("internal", "built-in", "builtin", "mac")):
                target = next((d for d in physical if str(d.get("transport") or "").lower() == "bltn"), None)
        if target is None:
            return {"ok": False, "error": f"No matching output device for {query!r}", "outputs": outputs}
        return set_default_coreaudio_output(int(target["id"]))
    return {"ok": False, "error": f"Unknown audio_output action: {action!r}"}


def apple_home_status(rt: Any) -> dict[str, Any]:
    from jaeger_macos import home_bridge_status

    st = home_bridge_status()
    servers = rt.mcp.list_servers_health()
    hc = next((s for s in servers if str(s.get("name") or "").lower() == "homeclaw"), None)
    homekit_tools = [
        str(t.get("name") or "")
        for t in rt.tools.list_tools(limit=sys.maxsize)
        if "homekit_" in str(t.get("name") or "").lower()
        or str(t.get("name") or "").lower().startswith("mcp:homeclaw:")
    ]
    st["mcp_configured"] = hc is not None
    st["mcp_connected"] = bool(hc and hc.get("connected"))
    st["mcp_transport"] = str((hc or {}).get("transport") or "")
    st["mcp_error"] = str((hc or {}).get("error") or "")
    st["homekit_tools_count"] = len(homekit_tools)
    st["homekit_tools"] = homekit_tools
    return st


def apple_home_setup(rt: Any, payload: Mapping[str, Any]) -> dict[str, Any]:
    from jaeger_macos import HOMECLAW_HTTP_MCP_URL, install_or_open_homeclaw, launch_homeclaw

    action = str(payload.get("action") or "connect").strip().lower()
    if action == "install":
        res = install_or_open_homeclaw(try_mas=bool(payload.get("try_mas", True)))
        res["status"] = apple_home_status(rt)
        return res
    if action == "launch":
        res = launch_homeclaw()
        time.sleep(1.0)
        res["status"] = apple_home_status(rt)
        return res
    if action == "disable":
        servers = delete_mcp_server(rt, "homeclaw")
        return {
            "ok": True,
            "action": "disable",
            "message": "Disconnected and removed the HomeClaw Apple Home extension.",
            "servers": servers,
            "status": apple_home_status(rt),
        }
    if action == "connect":
        st = apple_home_status(rt)
        if not st.get("homeclaw_installed") and not st.get("homeclaw_http_mcp_ready"):
            return {
                "ok": False,
                "needs_install": True,
                "error": "HomeClaw.app is not installed yet. Click Install HomeClaw (Mac App Store) first.",
                "app_store_url": st.get("homeclaw_app_store_url"),
                "status": st,
            }
        if st.get("homeclaw_installed") and not st.get("homeclaw_running"):
            launch_homeclaw()
            time.sleep(1.5)
            st = apple_home_status(rt)
        requested_transport = str(payload.get("transport") or "").strip().lower()
        if requested_transport == "streamable_http" or (not requested_transport and st.get("homeclaw_http_mcp_ready")):
            spec: dict[str, Any] = {
                "preset": "homeclaw",
                "transport": "streamable_http",
                "url": str(payload.get("url") or HOMECLAW_HTTP_MCP_URL).strip(),
            }
        elif st.get("homeclaw_mcp_script"):
            spec = {
                "preset": "homeclaw",
                "transport": "stdio",
                "command": "node",
                "args": [str(st["homeclaw_mcp_script"])],
            }
        else:
            spec = {
                "preset": "homeclaw",
                "transport": "streamable_http",
                "url": str(payload.get("url") or HOMECLAW_HTTP_MCP_URL).strip(),
            }
        servers = upsert_mcp_server(rt, spec, connect=True)
        after = apple_home_status(rt)
        return {
            "ok": bool(after.get("mcp_connected")),
            "action": "connect",
            "message": (
                f"Connected Apple Home via HomeClaw ({after.get('homekit_tools_count', 0)} HomeKit tools live)."
                if after.get("mcp_connected")
                else (after.get("mcp_error") or "Saved HomeClaw preset, but HomeClaw did not respond yet — ensure HomeClaw is open and HomeKit access is granted.")
            ),
            "servers": servers,
            "status": after,
        }
    raise ValueError(f"Unsupported apple_home setup action: {action!r}")


def desk_light_tool(rt: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    action = str(args.get("action") or "status").strip().lower()
    if action not in ("on", "off", "status"):
        return {"ok": False, "error": f"action must be 'on', 'off', or 'status' (got {action!r})"}
    if action == "on" and bool(rt.governor.snapshot().get("estop_active")):
        return {"ok": False, "error": "estop_active"}

    on_sc = (os.environ.get("JAEGER_HEADLIGHTS_ON_SHORTCUT") or "Desk Light On").strip()
    off_sc = (os.environ.get("JAEGER_HEADLIGHTS_OFF_SHORTCUT") or "Desk Light Off").strip()
    accessory = (os.environ.get("JAEGER_HEADLIGHTS_ACCESSORY") or "Computer").strip()

    from jaeger_macos import list_shortcuts, run_shortcut

    sc_info = list_shortcuts()
    sc_names = set(sc_info.get("shortcuts") or []) if sc_info.get("ok") else set()
    shortcuts_ready = (on_sc in sc_names) and (off_sc in sc_names)

    hc_cli = next(
        (c for c in (shutil.which("homeclaw-cli"), "/usr/local/bin/homeclaw-cli", "/opt/homebrew/bin/homeclaw-cli") if c and Path(c).is_file()),
        "",
    )

    if action == "status":
        hc_reach = False
        hc_power: bool | None = None
        if hc_cli:
            try:
                p = subprocess.run([hc_cli, "get", accessory, "--no-refresh", "--json"], capture_output=True, text=True, timeout=5.0, check=False)
                if p.returncode == 0 and p.stdout.strip().startswith("{"):
                    info = json.loads(p.stdout)
                    hc_reach = bool(info.get("reachable"))
                    for svc in info.get("services") or []:
                        for ch in svc.get("characteristics") or []:
                            if ch.get("name") == "power":
                                hc_power = str(ch.get("value")).lower() in ("true", "1", "on")
            except (OSError, subprocess.SubprocessError, ValueError):
                pass
        return {
            "ok": True,
            "accessory": accessory,
            "shortcuts_ready": shortcuts_ready,
            "shortcuts_needed": [on_sc, off_sc],
            "homeclaw_available": bool(hc_cli),
            "homeclaw_reachable": hc_reach,
            "power": hc_power,
            "headlights_module_enabled": rt.modules.is_enabled("headlights"),
        }

    if shortcuts_ready:
        target = on_sc if action == "on" else off_sc
        res = run_shortcut(target, approved=True)
        return {**res, "backend": "shortcuts", "shortcut": target, "state": action}

    if hc_cli:
        val = "true" if action == "on" else "false"
        try:
            p = subprocess.run([hc_cli, "set", accessory, "power", val, "--json"], capture_output=True, text=True, timeout=10.0, check=False)
        except (OSError, subprocess.SubprocessError) as exc:
            return {"ok": False, "backend": "homeclaw", "accessory": accessory, "error": str(exc)}
        if p.returncode != 0:
            err = (p.stderr or p.stdout or f"homeclaw-cli exited {p.returncode}").strip()
            return {"ok": False, "backend": "homeclaw", "accessory": accessory, "error": err}
        return {"ok": True, "backend": "homeclaw", "accessory": accessory, "state": action, "verified": True}

    return {
        "ok": False,
        "error": "Neither Desk Light Shortcuts nor HomeClaw CLI are ready.",
        "shortcuts_needed": [on_sc, off_sc],
    }


def apple_home_tool(rt: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    from jaeger_macos import list_shortcuts, run_homeclaw_cli, run_shortcut

    action = str(args.get("action") or "status").strip().lower()
    if action == "status":
        return apple_home_status(rt)
    if action == "list_shortcuts":
        return list_shortcuts()
    if action == "run_shortcut":
        return run_shortcut(
            str(args.get("name") or ""),
            input_text=str(args["input_text"]) if args.get("input_text") is not None else None,
            approved=bool(args.get("approved", False)),
        )
    if action == "setup":
        return apple_home_setup(rt, {"action": str(args.get("setup_action") or "connect")})
    if action == "cli":
        raw_args = args.get("cli_args")
        if not isinstance(raw_args, list) or not raw_args:
            raise ValueError("cli_args list is required for action='cli'")
        return run_homeclaw_cli(raw_args, approved=bool(args.get("approved", False)))
    raise ValueError(f"Unsupported apple_home action: {action!r}")
