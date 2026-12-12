"""Exercise the installed Gateway's owner lifecycle in a disposable profile."""

from __future__ import annotations

import argparse
import json
import secrets
import socket
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from itertools import product
from pathlib import Path
from uuid import uuid4

import check_macos_workbench as smoke
from check_installed_menu import stop
from check_workbench_chat import MODEL, TestProvider

AWAKE = "/v1/awake"
JOURNAL = AWAKE + "/journal"
SOUL = AWAKE + "/soul"


class Profile:
    def __init__(self, install, env):
        self.install = install
        self.env = env
        self.port = int(env["JAEGER_GATEWAY_PORT"])

    @contextmanager
    def running(self):
        process = subprocess.Popen(
            ["./jaeger", "start"], cwd=self.install, env=self.env
        )
        try:
            smoke.wait_for_gateway(process, self.env)
            yield
        finally:
            stop(process)

    def request(self, path=AWAKE, body=None, *, expected=200, same_origin=True):
        conn = HTTPConnection(smoke.HOST, self.port, timeout=20)
        headers = {"Content-Type": "application/json"}
        if same_origin:
            headers["Sec-Fetch-Site"] = "same-origin"
            headers["Origin"] = f"http://{smoke.HOST}:{self.port}"
        try:
            conn.request(
                "POST" if body is not None else "GET",
                path,
                json.dumps(body) if body is not None else None,
                headers=headers,
            )
            result = conn.getresponse()
            data = json.loads(result.read())
            assert result.status == expected, (path, result.status)
            if expected == 200 and path.startswith(AWAKE):
                assert result.getheader("Cache-Control") == "no-store"
            return data
        finally:
            conn.close()

    def apply(self, action, **settings):
        current = self.request()
        body = {
            "operation_id": str(uuid4()),
            "revision": current["revision"],
            "action": action,
        }
        if settings:
            body["settings"] = settings
        result = self.request(AWAKE, body)
        assert result["revision"] == current["revision"] + 1
        return result

    def chat(self, nonce):
        created = self.request(
            "/v1/sessions", {"title": "Fixture " + nonce}, expected=201
        )
        sid = created["session"]["session_id"]
        reply = self.request(
            f"/v1/sessions/{sid}/runs",
            {
                "request_id": str(uuid4()),
                "prompt": "Repeat the code " + nonce,
                "wait": True,
            },
        )
        assert reply["result"]["content"] == nonce
        return sid


def exercise(profile, model):
    get = profile.request
    with profile.running():
        initial = get()
        assert initial["first_wake"] is None and initial["state"] == "asleep"
        assert not get(JOURNAL)["entries"] and not get(SOUL)["enabled"]
        assert not initial["settings"]["journal_work"]
        for flags in product((False, True), repeat=3):
            settings = dict(zip(("menu", "desktop", "workspace"), flags, strict=True))
            state = profile.apply("configure", **settings)
            assert state["first_wake"] is None
            assert settings.items() <= get("/v1/desktop/menu")["settings"].items()
        custom = profile.apply(
            "configure",
            journal_work=True,
            soul_learning=True,
            chat_recall=False,
            turn_reflection=False,
            motion=False,
            menu_opacity=70,
            workspace_size=120,
        )
        defaults = profile.apply("defaults")
        for key in ("journal_work", "soul_learning", "chat_recall", "turn_reflection"):
            assert not defaults["settings"][key]
        assert defaults["first_wake"] is None
        assert not model.requests

    with profile.running():
        assert profile.apply("custom")["settings"] == custom["settings"]
        wake = {
            "action": "wake",
            "revision": get()["revision"],
            "operation_id": str(uuid4()),
        }
        with ThreadPoolExecutor(max_workers=2) as executor:
            first, retry = executor.map(lambda _: get(AWAKE, wake), range(2))
        assert first == retry and first["state"] == "awake"
        born = first["first_wake"]
        age = get()["lifetime_s"]
        assert born and get()["revision"] == wake["revision"] + 1
        get(AWAKE, {**wake, "action": "sleep"}, expected=409)
        assert not model.requests and not get(JOURNAL)["entries"]
        sid = profile.chat(model.nonce)
        journal = get(JOURNAL)
        (entry,) = journal["entries"]
        assert entry["session_id"] == sid and entry["outcome"] == "reported"
        assert model.nonce not in json.dumps(journal)
        assert get(SOUL)["enabled"] and not get(SOUL)["traits"]
        change = {"action": "assess", "link": entry["link"], "assessment": "incorrect"}
        get(JOURNAL, change, expected=403, same_origin=False)
        get(JOURNAL, change)
        get(JOURNAL, {"action": "remove", "link": entry["link"]}, expected=409)
        (corrected,) = get(JOURNAL + "?q=incorrect")["entries"]
        backup = corrected["link"]
        get(JOURNAL, {"action": "remove", "link": backup})
        assert not get(JOURNAL)["entries"]
        profile.apply("sleep")
        profile.chat(model.nonce)
        assert not get(JOURNAL)["entries"]

    with profile.running():
        state = get()
        assert state["state"] == "asleep" and state["first_wake"] == born
        assert state["settings"] == custom["settings"] and not get(JOURNAL)["entries"]
        assert get(AWAKE, wake) == first and get()["state"] == "asleep"
        assert profile.apply("wake")["first_wake"] == born
        get(JOURNAL, {"action": "restore", "link": backup})
        (restored,) = get(JOURNAL)["entries"]
        assert restored["link"] == backup and not get(SOUL)["traits"]
        assert model.nonce not in json.dumps(get(SOUL))
        profile.apply("defaults")
        profile.chat(model.nonce)
        assert get()["first_wake"] == born
        assert len(get(JOURNAL)["entries"]) <= 1
        profile.apply("custom")
        assert [row["link"] for row in get(JOURNAL)["entries"]] == [backup]
        assert get()["lifetime_s"] > age
        assert model.requests == [MODEL] * 3
    print(
        "Passed 3 boots, 8 display combinations, one first wake, custom restore, journal consent and correction."
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=smoke.ROOT)
    parser.add_argument("--venv", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    args = parser.parse_args()
    with (
        tempfile.TemporaryDirectory() as scratch,
        ThreadingHTTPServer((smoke.HOST, 0), TestProvider) as model,
    ):
        model.requests = []
        model.nonce = secrets.token_hex(8).upper()
        with socket.socket() as reserved:
            reserved.bind((smoke.HOST, 0))
            port = reserved.getsockname()[1]
            if port == 33418:
                raise RuntimeError("Refusing to use the default Gateway port")
            env = smoke.environment(Path(scratch).resolve(), port, model.server_port)
            env.update(
                JAEGER_VENV=str(args.venv.resolve()),
                JAEGER_UI_CACHE=str(args.cache.resolve()),
                JAEGER_GATEWAY_OLLAMA_MODEL=MODEL,
            )
        thread = threading.Thread(target=model.serve_forever, daemon=True)
        thread.start()
        try:
            exercise(Profile(args.root.resolve(), env), model)
        finally:
            model.shutdown()
            thread.join(timeout=3)


if __name__ == "__main__":
    main()
