"""Install the packaged Gateway and verify its real UI before changing a Mac profile."""
from __future__ import annotations

import argparse
import json
import os
import plistlib
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

PAYLOAD = Path(__file__).resolve().parent
LABEL = "com.jenkinsrobotics.jaeger.installed-gateway"
AGENT = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
DOMAIN = f"gui/{os.getuid()}"


def check_http(port: int, pid: int, state: Path) -> None:
    """Confirm that the Gateway we launched served the bundled index."""
    base = f"http://127.0.0.1:{port}"
    start = time.monotonic()
    last = ""
    while time.monotonic() - start < 60:
        try:
            os.kill(pid, 0)
            with urllib.request.urlopen(base + "/health", timeout=4) as response:
                health = json.load(response)
            if (health.get("pid"), health.get("service"), health.get("ok")) != (pid, "jaeger-gateway", True):
                raise RuntimeError("Another Gateway is serving this port. Quit it before continuing.")
            token = (state / "run/gateway-client.key").read_text().strip()

            def authorized(path: str, _token: str = token):
                req = urllib.request.Request(base + path)
                req.add_unredirected_header("Authorization", f"Bearer {_token}")
                return urllib.request.urlopen(req, timeout=4)

            with authorized("/") as response:
                if response.read() != (PAYLOAD / "web/index.html").read_bytes():
                    raise RuntimeError("The Gateway served a different WebUI build.")
            with authorized("/v1/onboarding/readiness") as response:
                if not isinstance(json.load(response).get("ready"), bool):
                    raise RuntimeError("Onboarding did not report its state.")
            return
        except ProcessLookupError as exc:
            raise RuntimeError("Gateway exited. Check gateway.log.") from exc
        except OSError as exc:
            last = str(exc)
            time.sleep(0.5)
    raise RuntimeError(f"Gateway startup timed out. {last}")


def verify(stage: Path, command: list[str], settings: dict[str, str]) -> None:
    with tempfile.TemporaryDirectory(dir=stage) as tmp, socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        listener.close()
        env = {**settings, "HOME": tmp, "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
               "JAEGER_GATEWAY_PORT": str(port), "JAEGER_STATE_DIR": tmp + "/.jaeger",
               "JAEGER_WORKSPACE": tmp, "JAEGER_DISABLE_ALL_OPTIONAL_WORKERS": "1"}
        with (stage / "smoke.log").open("w") as log:
            proc = subprocess.Popen(command, cwd=tmp, env=env, stdout=log, stderr=log)
            try:
                check_http(port, proc.pid, Path(env["JAEGER_STATE_DIR"]))
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
        print("Installed wheel, Gateway process, WebUI and onboarding checks passed.")


def install(stage: Path, command: list[str], settings: dict[str, str]) -> None:
    app = Path.home() / "Applications/JaegerAI.app"
    profile = Path.home() / ".jaeger"
    workspace = Path.home() / "Jaeger Workspace"
    for path in (app.parent, AGENT.parent, workspace):
        path.mkdir(parents=True, exist_ok=True)
    previous = AGENT.read_bytes() if AGENT.is_file() else None
    active = subprocess.run(["launchctl", "print", f"{DOMAIN}/{LABEL}"], capture_output=True).returncode == 0
    if active:
        subprocess.run(["launchctl", "bootout", f"{DOMAIN}/{LABEL}"], check=True)
    old_app = stage / "previous.app"
    started = False
    try:
        with socket.socket() as guard:
            guard.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            guard.bind(("127.0.0.1", 33418))
        if profile.is_dir():
            print("Saving an upgrade backup before starting this version…")
            shutil.copytree(profile, stage / "previous-profile", symlinks=True,
                            ignore=shutil.ignore_patterns("venv", "core-venv", "*.sock", "*.lock"))
        if previous:
            (stage / "previous.plist").write_bytes(previous)
        service = dict(Label=LABEL, ProgramArguments=command, WorkingDirectory=str(workspace),
                       EnvironmentVariables={**settings, "JAEGER_WORKSPACE": str(workspace)},
                       StandardErrorPath=str(stage / "gateway.log"), StandardOutPath=str(stage / "gateway.log"),
                       RunAtLoad=False, KeepAlive={"SuccessfulExit": False})
        AGENT.write_bytes(plistlib.dumps(service))
        subprocess.run(["launchctl", "bootstrap", DOMAIN, str(AGENT)], check=True)
        subprocess.run(["launchctl", "kickstart", f"{DOMAIN}/{LABEL}"], check=True)
        started = True
        pid = None
        for _ in range(25):
            info = subprocess.check_output(["launchctl", "print", f"{DOMAIN}/{LABEL}"], text=True)
            pid = next((int(s.split("=")[1]) for s in info.splitlines() if s.strip().startswith("pid = ")), None)
            if pid:
                break
            time.sleep(.2)
        if not pid:
            raise RuntimeError("The installed Gateway did not start.")
        check_http(33418, pid, profile)
        if not (profile / "web-login.key").is_file():
            subprocess.run([*command[:-1], "web-password"], check=True,
                           env={**os.environ, "JAEGER_STATE_DIR": str(profile)})
        dest = stage / "JaegerAI.app"
        shutil.copytree(PAYLOAD.parent / "JaegerAI.app", dest, symlinks=True)
        if app.exists():
            app.rename(old_app)
        dest.rename(app)
        subprocess.run(["open", str(app)], check=True)
    except BaseException:
        if started:
            subprocess.run(["launchctl", "bootout", f"{DOMAIN}/{LABEL}"], check=False)
        if old_app.exists():
            if app.exists():
                app.rename(stage / "incomplete.app")
            old_app.rename(app)
        if previous:
            AGENT.write_bytes(previous)
        else:
            AGENT.unlink(missing_ok=True)
        if active:
            subprocess.run(["launchctl", "bootstrap", DOMAIN, str(AGENT)], check=True)
        raise
    print("JaegerAI is ready. Open Settings to choose a connection.")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", type=Path)
    parser.add_argument("--check-install", action="store_true")
    args = parser.parse_args()
    stage = args.stage.resolve()
    shutil.copytree(PAYLOAD / "web", stage / "web")
    command = [str(stage / "venv/bin/python"), "-I", "-B", "-m", "jaeger_ai", "start"]
    settings = {"JAEGER_UI_DIST": str(stage / "web"), "JAEGER_WEBUI_DIR": str(stage / "web"),
                "JAEGER_GATEWAY_HOST": "127.0.0.1", "JAEGER_HERMES_BRIDGE_UPSTREAM": ""}
    verify(stage, command, settings)
    if args.check_install:
        print("[5/5] Test complete. No login item, app or live profile was changed.")
        return
    print("[5/5] Installing the app and its background Gateway. macOS may ask to allow this login item.")
    install(stage, command, settings)


if __name__ == "__main__":
    main()
