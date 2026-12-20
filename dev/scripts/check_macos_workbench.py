"""Install and verify the production workbench in a disposable Mac home.

--preflight builds and verifies the signed app without opening a window.
--launch additionally exercises the normal launcher on a hosted macOS runner.
Neither mode calls a model or needs access to an existing Jaeger installation.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import plistlib
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time
from http.client import HTTPConnection
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOST = "127.0.0.1"


def environment(root: Path, port: int, offline_port: int) -> dict[str, str]:
    # Do not inherit provider keys, gateway overrides, development packages or UI.
    home = root / "home"
    state = home / ".jaeger"
    workspace = root / "project"
    tmp = root / "tmp"
    for path in (home, workspace, tmp):
        path.mkdir()
    return {
        **{
            key: os.environ[key]
            for key in ("PATH", "SDKROOT", "DEVELOPER_DIR")
            if key in os.environ
        },
        "HOME": str(home),
        "TMPDIR": str(tmp),
        "LANG": "en_US.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "JAEGER_BOOTSTRAP_PYTHON": sys.executable,
        "JAEGER_VENV": str(state / "venv"),
        "JAEGER_STATE_DIR": str(state),
        "JAEGER_UI_CACHE": str(home / ".cache/jaeger/web"),
        "JAEGER_WORKSPACE": str(workspace),
        "JAEGER_GATEWAY_HOST": HOST,
        "JAEGER_GATEWAY_PORT": str(port),
        "JAEGER_DISABLE_ALL_OPTIONAL_WORKERS": "1",
        "JAEGER_DISABLE_INTEGRATIONS": "1",
        "JAEGER_DISABLE_EMBODIMENT": "1",
        "OLLAMA_HOST": f"http://{HOST}:{offline_port}",
        "OMLX_BASE_URL": f"http://{HOST}:{offline_port}",
    }


def get(port: int, path: str) -> bytes:
    # Direct loopback only. Do not follow redirects to a different service.
    conn = HTTPConnection(HOST, port, timeout=6)
    try:
        conn.request("GET", path)
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError(f"GET {path} returned {response.status}")
        return response.read()
    finally:
        conn.close()


def verify_owner(health: dict, pid: int, env: dict[str, str]) -> None:
    expected = {
        "pid": pid,
        "workspace": env["JAEGER_WORKSPACE"],
        "state_dir": env["JAEGER_STATE_DIR"],
        "profile": "full",
        "ok": True,
    }
    for key, value in expected.items():
        if health.get(key) != value:
            raise RuntimeError(
                f"Isolated Gateway {key} mismatch, expected {value!r}, got {health.get(key)!r}"
            )
    if health.get("checks", {}).get("webui", {}).get("ok") is not True:
        raise RuntimeError("The Gateway did not load the production WebUI")


def verify_assets(cache: Path, port: int) -> str:
    generation = (cache / "current").read_text().strip()
    if not re.fullmatch(r"web-[a-f0-9]{32}", generation):
        raise RuntimeError("Missing or invalid WebUI generation")
    dist = cache / generation / "dist"
    html = get(port, "/")
    if html != (dist / "index.html").read_bytes():
        raise RuntimeError("The Gateway did not serve the new production index")
    entry = re.search(rb'<script\b[^>]*\bsrc="(?:\.)?/(assets/[\w.-]+\.js)"', html)
    if not entry:
        raise RuntimeError("No bundled JavaScript entry in production index")
    asset = entry[1].decode()
    bundle = get(port, "/" + asset)
    if not bundle or bundle != (dist / asset).read_bytes():
        raise RuntimeError(f"The Gateway did not serve the new production {asset}")
    notices = get(port, "/THIRD-PARTY-NOTICES.txt")
    if notices != (dist / "THIRD-PARTY-NOTICES.txt").read_bytes() or not all(
        marker in notices
        for marker in (
            b"2025 Nous Research",
            b"2026 Nous Research",
            b"JetBrains Mono",
            b"Mona Sans",
            b"Oswald",
        )
    ):
        raise RuntimeError("Missing or stale workbench notices")
    return hashlib.sha256(bundle).hexdigest()


def startup_seen(lines: str, executable: Path, pid: int, base: str) -> bool:
    messages = set()
    for line in lines.splitlines():
        if not line.startswith("{"):
            continue
        event = json.loads(line)
        if event.get("processID") == pid and event.get("processImagePath") == str(
            executable
        ):
            messages.add(event.get("eventMessage"))
    return {
        "JaegerAI menu bar item installed",
        f"Gateway page loaded at {base}",
    } <= messages


def app_pids(executable: Path) -> list[int]:
    output = subprocess.check_output(
        ["/bin/ps", "-axww", "-o", "pid=,comm="], text=True, timeout=10
    )
    pids = []
    for line in output.splitlines():
        fields = line.split(maxsplit=1)
        if len(fields) == 2 and fields[1] == str(executable):
            pids.append(int(fields[0]))
    return pids


def wait_for_app(executable: Path, base: str) -> int:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        pids = app_pids(executable)
        if len(pids) > 1:
            raise RuntimeError(f"More than one app instance appeared: {pids}")
        if pids:
            logs = subprocess.check_output(
                [
                    "/usr/bin/log",
                    "show",
                    "--style",
                    "ndjson",
                    "--last",
                    "3m",
                    "--predicate",
                    'subsystem == "com.jenkinsrobotics.jaeger.app" AND category == "window"',
                ],
                text=True,
                timeout=15,
            )
            if startup_seen(logs, executable, pids[0], base):
                return pids[0]
        time.sleep(1)
    raise RuntimeError(
        f"No menu installation and WebKit navigation proof for {executable} at {base}, pids={pids}"
    )


def verify_native(env: dict[str, str], base: str, launch: bool) -> int | None:
    cache = Path(env["HOME"]) / ".cache/jaeger/macos"
    if launch:
        command = ["./jaeger", "app"]
    else:
        command = [
            str(Path(env["JAEGER_VENV"]) / "bin/python"),
            "-B",
            "-c",
            (
                "import sys; from pathlib import Path; from jaeger_ai.macos_app import build_app; "
                "build_app(sys.argv[1], Path(sys.argv[2]))"
            ),
            base,
            str(cache),
        ]
    try:
        subprocess.run(command, cwd=ROOT, env=env, timeout=240, check=True)
        (app,) = cache.glob("*/JaegerAI.app")
        info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
        if info.get("JaegerGatewayURL") != base or info.get("CFBundleIconFile") != "AppIcon":
            raise RuntimeError(
                "Built app has the wrong Gateway URL or app bundle icon configuration"
            )
        version = subprocess.check_output(
            [
                str(Path(env["JAEGER_VENV"]) / "bin/python"),
                "-B",
                "-c",
                "from jaeger_ai import __version__; print(__version__)",
            ],
            cwd=ROOT,
            env=env,
            text=True,
            timeout=15,
        ).strip()
        if not version or info.get("CFBundleShortVersionString") != version:
            raise RuntimeError("Built app version does not match the Jaeger package")
        subprocess.run(
            ["codesign", "--verify", "--strict", str(app)],
            env=env,
            check=True,
            timeout=15,
        )
        if not launch:
            return None
        binary = app / "Contents/MacOS/JaegerAI"
        pid = wait_for_app(binary, base)
        subprocess.run(command, cwd=ROOT, env=env, timeout=30, check=True)
        # Allow Launch Services to process the second open before checking identity.
        time.sleep(2)
        if app_pids(binary) != [pid]:
            raise RuntimeError(
                "The second launch did not preserve one running app process"
            )
        return pid
    finally:
        if launch:
            for binary in cache.glob("*/JaegerAI.app/Contents/MacOS/JaegerAI"):
                for pid in app_pids(binary):
                    os.kill(pid, signal.SIGTERM)


def wait_for_gateway(gateway: subprocess.Popen, env: dict[str, str]) -> None:
    port = int(env["JAEGER_GATEWAY_PORT"])
    deadline = time.monotonic() + 90
    while gateway.poll() is None:
        try:
            health = json.loads(get(port, "/health"))
        except (ConnectionRefusedError, ConnectionResetError, TimeoutError):
            # The port can start accepting connections before a cold Gateway can reply.
            health = None
        # A cold provider probe can briefly omit workspace and state while HTTP is live.
        # Reject any foreign listener immediately, even during this warmup.
        if health is not None and (
            health.get("pid") != gateway.pid or not health.get("degraded_probe")
        ):
            verify_owner(health, gateway.pid, env)
            return
        if time.monotonic() > deadline:
            raise RuntimeError("Gateway startup or diagnostics timed out")
        time.sleep(0.5)
    raise RuntimeError(
        f"Gateway exited with code {gateway.returncode} during verification"
    )


def smoke(env: dict[str, str], launch: bool) -> None:
    port = int(env["JAEGER_GATEWAY_PORT"])
    base = f"http://{HOST}:{port}"
    gateway = subprocess.Popen(["./jaeger", "start"], cwd=ROOT, env=env)
    try:
        wait_for_gateway(gateway, env)
        doctor = json.loads(
            subprocess.check_output(
                ["./jaeger", "doctor", "--json"], cwd=ROOT, env=env, timeout=45
            )
        )
        for key in ("ok", "core_packages_ok", "gateway_live", "webui_installed"):
            if doctor.get(key) is not True:
                raise RuntimeError(
                    f"Doctor failed {key}: {doctor.get('webui_error') or doctor.get('missing_core_packages')}"
                )
        digest = verify_assets(Path(env["JAEGER_UI_CACHE"]), port)
        pid = verify_native(env, base, launch)
        wait_for_gateway(gateway, env)
        print(
            json.dumps(
                {
                    "gateway": base,
                    "gateway_pid": gateway.pid,
                    "entry_sha256": digest,
                    "native_app_pid": pid,
                    "verified": "launch-twice" if launch else "preflight",
                }
            )
        )
    finally:
        if gateway.poll() is None:
            gateway.terminate()
            try:
                gateway.wait(timeout=12)
            except subprocess.TimeoutExpired:
                gateway.kill()
                gateway.wait(timeout=5)


def verify_browser(env: dict[str, str]) -> None:
    subprocess.run(
        [
            sys.executable,
            "-B",
            str(ROOT / "dev/scripts/check_workbench_chat.py"),
            "--switching",
            "--venv",
            env["JAEGER_VENV"],
            "--cache",
            env["JAEGER_UI_CACHE"],
        ],
        cwd=ROOT,
        check=True,
        timeout=300,
    )


def verify_controls(env: dict[str, str]) -> None:
    """Reuse the actual installation. Each exercise starts its own private Gateway."""
    workbench = ["--venv", env["JAEGER_VENV"], "--cache", env["JAEGER_UI_CACHE"]]
    scripts = ROOT / "dev/scripts"
    for argv in (
        [sys.executable, "-B", str(scripts / "check_installed_menu.py"), *workbench],
        [sys.executable, "-B", str(scripts / "check_installed_awake.py"), *workbench],
        [
            sys.executable,
            "-B",
            str(scripts / "check_workbench_chat.py"),
            "--workers",
            *workbench,
        ],
        [
            str(Path(env["JAEGER_VENV"]) / "bin/python"),
            "-I",
            "-B",
            str(scripts / "check_workbench_extensions.py"),
        ],
    ):
        subprocess.run(argv, cwd=ROOT, check=True, timeout=300)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument(
        "--preflight",
        action="store_true",
        help="Install and build without opening a window",
    )
    modes.add_argument(
        "--launch",
        action="store_true",
        help="Also open the application twice on hosted macOS",
    )
    parser.add_argument(
        "--browser",
        action="store_true",
        help="Run isolated Chromium chat and switching checks against this installation",
    )
    parser.add_argument(
        "--controls",
        action="store_true",
        help="Also exercise a private native test app, worker controls and local extensions",
    )
    args = parser.parse_args(argv)
    if args.launch and (
        os.environ.get("GITHUB_ACTIONS") != "true"
        or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"
    ):
        raise SystemExit("Opening the native app requires a clean GitHub-hosted runner")
    if sys.platform != "darwin":
        raise SystemExit("The production Swift application needs macOS")
    with (
        tempfile.TemporaryDirectory(prefix="jaeger-workbench-") as folder,
        socket.socket() as offline,
    ):
        # Keep both local model providers on a reserved port with no listener.
        offline.bind((HOST, 0))
        with socket.socket() as reservation:
            reservation.bind((HOST, 0))
            port = reservation.getsockname()[1]
            if port == 33418:
                raise RuntimeError("Refusing to use the default Gateway port")
            env = environment(Path(folder).resolve(), port, offline.getsockname()[1])
            subprocess.run(
                ["./install.sh", "--profile", "full"],
                cwd=ROOT,
                env=env,
                timeout=1200,
                check=True,
            )
        smoke(env, args.launch)
        if args.browser:
            verify_browser(env)
        if args.controls:
            verify_controls(env)


if __name__ == "__main__":
    main()
