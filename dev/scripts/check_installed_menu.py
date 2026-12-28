"""Exercise the Swift menu, real WKWebView and installed Gateway in a private test app.

Uses a unique bundle ID, no stored WebKit data, a background window, and a brief
click-through floating scene. The app proves menu actions through native NSMenu
dispatch. The ordinary signed application and Launch Services are separate tests.
"""

from __future__ import annotations

import argparse
import json
import plistlib
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.request import Request, urlopen

import check_macos_workbench as smoke
from check_workbench_chat import MODEL, TestProvider


def build(root, scratch, origin):
    sys.path.insert(0, str(root))
    from jaeger_ai import macos_app

    native = scratch / "apps/macos"
    shutil.copytree(root / "apps/macos", native)
    plist = native / "Info.plist"
    config = plistlib.loads(plist.read_bytes())
    config["CFBundleIdentifier"] = "org.example.JaegerMenuProbe." + uuid.uuid4().hex
    plist.write_bytes(plistlib.dumps(config))
    probe = Path(__file__).resolve().parents[1] / "tests/macos/InstalledMenuProbe.swift"
    script = native / "main.swift"
    source = script.read_text()
    substitutions = {
        "let view = WKWebView(frame: .zero)": """let cfg = WKWebViewConfiguration()
            cfg.websiteDataStore = .nonPersistent()
            let view = WKWebView(frame: .zero, configuration: cfg)""",
        "NSApp.activate(ignoringOtherApps: true)": "",
        "window?.makeKeyAndOrderFront(nil)": "window?.orderBack(nil)",
        "app.run()": probe.read_text() + "\napp.run()",
    }
    for before, after in substitutions.items():
        if source.count(before) != 1:
            raise RuntimeError(f"Native test requires review at {before}")
        source = source.replace(before, after)
    script.write_text(source)
    macos_app.ROOT = scratch
    bundle = macos_app.build_app(origin, scratch / "build")
    subprocess.run(["codesign", "--verify", "--strict", bundle], check=True)
    return bundle / "Contents/MacOS/JaegerAI"


class HeldReply:
    def __init__(self):
        self.began = threading.Event()
        self.release = threading.Event()

    def reply(self, handler, request):
        self.began.set()
        if not self.release.wait(timeout=50):
            handler.send_error(504)
            return
        try:
            handler.send_response(200)
            handler.send_header("Content-Type", "application/json")
            handler.end_headers()
            handler.wfile.write(
                json.dumps(
                    {
                        "model": MODEL,
                        "message": {"role": "assistant", "content": "Late reply"},
                        "done": True,
                        "done_reason": "stop",
                    }
                ).encode()
                + b"\n"
            )
        except (BrokenPipeError, ConnectionResetError):
            # Cancellation can disconnect the held model response.
            return


def wait_for(app, marker, timeout):
    end = time.monotonic() + timeout
    while not marker.exists():
        if app.poll() is not None or time.monotonic() >= end:
            raise RuntimeError(f"Native probe did not reach {marker.name}")
        time.sleep(0.15)


def check(root, scratch, env, port, provider):
    origin = f"http://{smoke.HOST}:{port}"

    def post(path, data):
        request = Request(
            origin + path,
            data=json.dumps(data).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urlopen(request, timeout=10) as response:
            return json.load(response)

    executable = build(root, scratch, origin)
    with subprocess.Popen(["./jaeger", "start"], cwd=root, env=env) as gateway:
        try:
            smoke.wait_for_gateway(gateway, env)
            print(
                "Installed entry",
                smoke.verify_assets(Path(env["JAEGER_UI_CACHE"]), port),
                flush=True,
            )
            selected = post("/v1/models/select", {"model": MODEL})
            routing = selected["routing"]
            if routing["primary"] != MODEL or routing["primary_pinned"] is not True:
                raise RuntimeError("Expected an explicitly pinned fixture model")
            initial = json.loads(smoke.get(port, "/v1/awake"))
            if initial["first_wake"] is not None or initial["state"] != "asleep":
                raise RuntimeError("Model selection started the companion before setup")
            rid = uuid.uuid4().hex
            with subprocess.Popen([executable], cwd=scratch, env=env) as app:
                try:
                    wait_for(app, scratch / "setup-visible", 65)
                    if json.loads(smoke.get(port, "/v1/awake"))["first_wake"] is not None:
                        raise RuntimeError("Finish Setup started the lifetime without approval")
                    (scratch / "setup-confirmed").touch(exist_ok=False)
                    # Nexus has no web control that records first_wake. After the
                    # probe marks setup visible and the driver confirms setup,
                    # wake the isolated loopback Gateway so the menu can leave
                    # "Finish Setup…" and show "Sleep".
                    confirmed = json.loads(smoke.get(port, "/v1/awake"))
                    if confirmed["first_wake"] is not None or confirmed["state"] != "asleep":
                        raise RuntimeError("Setup confirmation found the companion already started")
                    woken = post(
                        "/v1/awake",
                        {
                            "action": "wake",
                            "operation_id": str(uuid.uuid4()),
                            "revision": confirmed["revision"],
                        },
                    )
                    if not woken.get("first_wake") or woken.get("state") != "awake":
                        raise RuntimeError("Driver wake did not record first_wake")
                    wait_for(app, scratch / "window-closed", 90)
                    first = json.loads(smoke.get(port, "/v1/awake"))
                    if (
                        not first["first_wake"]
                        or first["state"] != "awake"
                        or provider.requests
                    ):
                        raise RuntimeError("WebKit must start one lifetime without a model call")
                    created = post(
                        "/v1/sessions",
                        {"title": "Review", "workspace": env["JAEGER_WORKSPACE"]},
                    )
                    sid = created["session"]["session_id"]
                    post(
                        f"/v1/sessions/{sid}/runs",
                        {
                            "prompt": "Check the amber ledger and report its status.",
                            "request_id": rid,
                            "client_controls": {"offline_only": True},
                        },
                    )
                    wait_for(app, scratch / "stop-accepted", 40)
                    if not provider.scenario.began.is_set():
                        raise RuntimeError(
                            "The assignment did not reach the held provider"
                        )
                    provider.scenario.release.set()
                    if app.wait(timeout=30):
                        summary = json.loads(smoke.get(port, "/v1/desktop/menu"))
                        print(
                            "Assignment states",
                            [r["state"] for r in summary["assignments"]],
                        )
                        db = Path(env["JAEGER_STATE_DIR"]) / "modular_gateway.sqlite3"
                        with closing(
                            sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)
                        ) as conn:
                            print(
                                "Status and verdict",
                                conn.execute(
                                    "SELECT status, json_extract(result_json,'$.verdict') FROM requests"
                                ).fetchall(),
                            )
                        raise RuntimeError("The native probe failed")
                finally:
                    provider.scenario.release.set()
                    stop(app)
            state = json.loads(smoke.get(port, "/v1/awake"))
            if state["first_wake"] != first["first_wake"] or state["state"] != "asleep":
                raise RuntimeError("Menu Sleep and Wake did not preserve the lifetime")
            db = Path(env["JAEGER_STATE_DIR"]) / "modular_gateway.sqlite3"
            with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
                rows = conn.execute(
                    "SELECT request_id, result_json FROM requests"
                ).fetchall()
                if (
                    len(rows) != 1
                    or rows[0][0] != rid
                    or json.loads(rows[0][1]).get("verdict") != "interrupted"
                ):
                    raise RuntimeError(
                        "Missing interrupted receipt for the selected assignment"
                    )
                if conn.execute(
                    "SELECT count(*) FROM messages WHERE content='Late reply'"
                ).fetchone()[0]:
                    raise RuntimeError("A delayed reply replaced cancellation")
            print("PASS one interrupted request and no late reply in saved messages")
        finally:
            stop(gateway)


def stop(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=smoke.ROOT)
    parser.add_argument("--venv", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    args = parser.parse_args()
    with (
        tempfile.TemporaryDirectory(prefix="jaeger-menu-test-") as tmp,
        ThreadingHTTPServer((smoke.HOST, 0), TestProvider) as provider,
    ):
        scratch = Path(tmp).resolve()
        provider.nonce = "Synthetic"
        provider.requests = []
        provider.scenario = HeldReply()
        with socket.socket() as reserve:
            reserve.bind((smoke.HOST, 0))
            port = reserve.getsockname()[1]
            if port == 33418:
                raise RuntimeError("Refusing the default Gateway port")
            env = smoke.environment(scratch, port, provider.server_port)
            env.update(
                JAEGER_VENV=str(args.venv.resolve()),
                JAEGER_UI_CACHE=str(args.cache.resolve()),
                JAEGER_MODEL=MODEL,
                JAEGER_OLLAMA_TIMEOUT_S="60",
            )
        threading.Thread(target=provider.serve_forever, daemon=True).start()
        try:
            check(args.root.resolve(), scratch, env, port, provider)
        finally:
            provider.shutdown()


if __name__ == "__main__":
    main()
