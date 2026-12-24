#!/usr/bin/env python3
"""JaegerAI Doctor: verifies modular packages, 32 GB RAM budget, local tools, and live Gateway."""

from __future__ import annotations

import importlib
import json
import os
import platform
import shutil
import subprocess
import sys
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from typing import Any

REQUIRED_MODULES = (
    "jaeger_contracts",
    "jaeger_events",
    "jaeger_reliability",
    "jaeger_models",
    "jaeger_authority",
    "jaeger_memory",
    "jaeger_tools",
    "jaeger_loop",
    "jaeger_orchestration",
    "jaeger_skills",
    "jaeger_mcp",
    "jaeger_cognition",
    "jaeger_avatar",
    "jaeger_gateway",
)

OPTIONAL_MODULES = (
    "jaeger_business",
    "jaeger_youtube",
    "jaeger_channels",
    "jaeger_embodiment_minecraft",
    "jaeger_droid",
    "jaeger_wake",
    "jaeger_choreography",
    "jaeger_satellite",
    "jaeger_hardware",
    "jaeger_realtime",
    "jaeger_vision",
    "jaeger_evals",
    "jaeger_protocols",
    "jaeger_kokoro_tts",
    "jaeger_whisper_stt",
)


def _probe_http(port: int, path: str, timeout: float = 4.0) -> dict[str, Any]:
    # An occupied port may be an unrelated server. Do not follow redirects or proxies.
    conn = HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        headers = {}
        if path != "/health":
            from jaeger_gateway.runtime_modules.instance_lock import resolve_effective_state_dir
            from jaeger_gateway.web_login import local_client_headers
            headers = local_client_headers(resolve_effective_state_dir(None), port)
        conn.request("GET", path, headers=headers)
        resp = conn.getresponse()
        if resp.status != 200:
            return {"ok": False, "status": resp.status}
        data = json.loads(resp.read(4 * 1024 * 1024))
        if not isinstance(data, dict):
            return {"ok": False, "status": resp.status}
        return {"ok": True, "status": resp.status, "data": data}
    except ConnectionRefusedError as exc:
        return {"ok": False, "offline": True, "error": str(exc)}
    except (OSError, HTTPException, ValueError) as exc:
        return {"ok": False, "error": str(exc)}
    finally:
        conn.close()


def mac_toolchain_recovery() -> str:
    if sys.platform != "darwin":
        return ""
    hint = "Run xcode-select --install and retry ./jaeger app. The WebUI can run without the Mac build tools."
    if not all(shutil.which(tool) for tool in ("xcode-select", "xcrun", "codesign")):
        return hint
    try:
        for command in (["xcode-select", "-p"], ["xcrun", "--find", "swiftc"]):
            if subprocess.run(command, check=False, capture_output=True, timeout=5).returncode:
                return hint
    except (OSError, subprocess.TimeoutExpired):
        return hint
    return ""


def run_doctor(*, json_output: bool = False) -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from jaeger_ai.webui import installed_webui

    try:
        webui = installed_webui()
        webui_error = ""
    except (OSError, ValueError) as exc:
        webui = None
        webui_error = str(exc)
    missing_core = []
    for mod in REQUIRED_MODULES:
        try:
            importlib.import_module(mod)
        except Exception:  # noqa: BLE001
            missing_core.append(mod)

    installed_optional = []
    missing_optional = []
    for mod in OPTIONAL_MODULES:
        try:
            importlib.import_module(mod)
            installed_optional.append(mod)
        except Exception:  # noqa: BLE001
            missing_optional.append(mod)

    droid_ptz_bin = ""
    try:
        from jaeger_droid.host_droid import _resolve_droid_ptz

        droid_ptz_bin = _resolve_droid_ptz() or ""
    except Exception:  # noqa: BLE001
        droid_ptz_bin = shutil.which("droid-ptz") or ""

    tools = {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "node": bool(shutil.which("node")),
        "ffmpeg": bool(shutil.which("ffmpeg")),
        "droid_ptz": bool(droid_ptz_bin),
        "droid_ptz_path": droid_ptz_bin,
        "yt_dlp": bool(shutil.which("yt-dlp")),
        "whisper_cli": bool(shutil.which("whisper-cli")),
        "ollama_cli": bool(shutil.which("ollama")),
    }

    gw_port = int(os.environ.get("JAEGER_GATEWAY_PORT") or "33418")
    gw = _probe_http(gw_port, "/health")
    health = gw["data"] if gw["ok"] else {}
    gateway_live = health.get("service") == "jaeger-gateway" and health.get("ok") is True
    diag = _probe_http(gw_port, "/v1/diagnostics") if gateway_live else {"ok": False}
    res = _probe_http(gw_port, "/v1/system/resources") if gateway_live else {"ok": False}
    recovery: dict[str, str] = {}
    if hint := mac_toolchain_recovery():
        recovery["mac_app"] = hint
    if not gateway_live and not gw.get("offline"):
        recovery["gateway"] = (
            f"Could not verify a Jaeger Gateway on port {gw_port}. Check which service owns it "
            "or set JAEGER_GATEWAY_PORT to a free port, then retry ./jaeger start and ./jaeger doctor."
        )
    checks = (diag.get("data") or {}).get("checks") or health.get("checks") or {}
    ollama = checks.get("ollama") if isinstance(checks, dict) else None
    if gateway_live and isinstance(ollama, dict) and ollama.get("ok") is False:
        recovery["model"] = (
            "Ollama is unreachable. Start Ollama with ollama serve or check OLLAMA_HOST, "
            "then retry ./jaeger doctor. You can also select a different provider in Settings."
        )
    live_state_dir = str((diag.get("data") or {}).get("state_dir") or "") if diag["ok"] else ""
    temp_state_warning = bool(live_state_dir and ("/var/folders/" in live_state_dir or live_state_dir.startswith(("/tmp", "/private/tmp"))))

    report = {
        "ok": len(missing_core) == 0,
        "core_packages_ok": len(missing_core) == 0,
        "missing_core_packages": missing_core,
        "optional_packages_installed": installed_optional,
        "optional_packages_missing": missing_optional,
        "tools": tools,
        "gateway_live": gateway_live,
        "recovery": recovery,
        "gateway_state_dir": live_state_dir,
        "gateway_temp_state_warning": temp_state_warning,
        "webui_installed": webui is not None,
        "webui_error": webui_error,
        "resources": res.get("data", {}).get("resources", {}) if res["ok"] else {},
    }

    if json_output:
        print(json.dumps(report, indent=2))
    else:
        print("=== JaegerAI Doctor ===")
        print(f"Python:   {tools['python']} ({tools['platform']})")
        print(f"Core:     {'OK' if report['core_packages_ok'] else 'MISSING: ' + ', '.join(missing_core)}")
        print(f"Optional: {len(installed_optional)}/{len(OPTIONAL_MODULES)} installed ({', '.join(installed_optional)})")
        print(f"WebUI:    {webui if webui else webui_error or 'Backend-only profile'}")
        print(
            f"Binaries: node={tools['node']} ffmpeg={tools['ffmpeg']} yt-dlp={tools['yt_dlp']} "
            f"whisper={tools['whisper_cli']} ollama={tools['ollama_cli']}"
        )
        if gateway_live:
            r = report["resources"]
            ram_str = (
                f" | RAM {r.get('host_available_gb', '?')}/{r.get('host_total_gb', '?')} GB free"
                if r
                else ""
            )
            pid = gw.get("data", {}).get("pid", "?") if gw["ok"] else "?"
            print(f"Gateway:  LIVE on :{gw_port} (pid={pid}){ram_str}")
        elif gw.get("offline"):
            print(f"Gateway:  Not running on :{gw_port}")
        for action in recovery.values():
            print(f"Recovery: {action}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(run_doctor(json_output="--json" in sys.argv))
