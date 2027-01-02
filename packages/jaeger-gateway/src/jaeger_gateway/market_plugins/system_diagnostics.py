import json
import logging
import math
import shutil
import time
from datetime import UTC, datetime
from http.client import HTTPConnection, HTTPException
from pathlib import Path

_log = logging.getLogger(__name__)


def _load(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        _log.debug("Diagnostics state unavailable (%s)", type(exc).__name__)
        return None


def _gateway(root):
    lock = _load(root / "run/gateway.lock")
    port = lock.get("port") if isinstance(lock, dict) else None
    if isinstance(port, str) and port.isascii() and port.isdecimal() and len(port) <= 5:
        port = int(port)
    if type(port) is not int or not 1 <= port <= 65535:
        return "unknown"
    conn = HTTPConnection("127.0.0.1", port, timeout=1)
    try:
        conn.request("GET", "/health")
        with conn.getresponse() as response:
            if response.status != 200:
                return "unhealthy"
            data = json.loads(response.read(65537))
            if not isinstance(data, dict) or data.get("service") != "jaeger-gateway":
                return "unknown"
            if lock.get("pid") and data.get("pid") != lock["pid"]:
                return "unknown"
            if (
                data.get("status") == "degraded"
                or data.get("all_green") is False
                or data.get("ok") is False
            ):
                return "degraded"
            if data.get("sign_in_required") is True:
                return "reachable"
            if (
                data.get("ok") is True
                and data.get("status") == "ok"
                and data.get("all_green") is True
            ):
                return "healthy"
            return "unknown"
    except (OSError, HTTPException, ValueError, RecursionError):
        return "unknown"
    finally:
        conn.close()


def _signing(root):
    rows = _load(root / "ios-renewal/devices.json")
    earliest = None
    for row in rows if isinstance(rows, list) else []:
        expires = row.get("expires") if isinstance(row, dict) else None
        if not isinstance(expires, dict):
            continue
        for value in expires.values():
            if type(value) in (int, float) and 0 <= value < 253402300800:
                earliest = value if earliest is None else min(value, earliest)
    if earliest is None:
        return {"status": "unknown", "expires_at": None}
    return {
        "status": "expired" if earliest <= time.time() else "valid",
        "expires_at": earliest,
    }


def _disk(root):
    try:
        usage = shutil.disk_usage(root)
        return {"free_bytes": usage.free, "total_bytes": usage.total}
    except OSError as exc:
        _log.debug("Diagnostics disk unavailable (%s)", type(exc).__name__)
        return None


def _memory():
    try:
        import psutil

        usage = psutil.virtual_memory()
        return {"available_bytes": usage.available, "total_bytes": usage.total}
    except (ImportError, OSError, RuntimeError, NotImplementedError) as exc:
        _log.debug("Diagnostics memory unavailable (%s)", type(exc).__name__)
        return None


def _capacity(data, key):
    if not data:
        return "unknown"
    return f"{data[key] / 2**30:.1f} of {data['total_bytes'] / 2**30:.1f} GiB"


def register(ctx):
    root = Path(ctx.state_dir)

    def handler(args_dict):
        disk, memory = _disk(root), _memory()
        gateway, signing = _gateway(root), _signing(root)
        expiry = signing["expires_at"]
        label = signing["status"]
        if expiry is not None:
            stamp = datetime.fromtimestamp(math.floor(expiry), UTC)
            label += f" · {stamp:%Y-%m-%d %H:%M:%S} UTC"
        dashboard = (
            "## System Diagnostics\n\n| Check | Result |\n|---|---|\n"
            f"| Disk free | {_capacity(disk, 'free_bytes')} |\n"
            f"| Memory available | {_capacity(memory, 'available_bytes')} |\n"
            f"| Gateway | {gateway} |\n| Earliest signing expiry | {label} |"
        )
        return {
            "metrics": {
                "disk": disk,
                "memory": memory,
                "gateway": gateway,
                "signing": signing,
            },
            "markdown": dashboard,
        }

    ctx.register_tool(
        "system_diagnostics",
        handler,
        description="Show disk, memory, gateway health and earliest signing expiry.",
        read_only=True,
    )
