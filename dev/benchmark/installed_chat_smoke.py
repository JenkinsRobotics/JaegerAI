"""Exercise first use, a real offline project read and reload with local Ollama or oMLX.

Use --omlx-model Qwen4-35B-A3B-oQ3e-mtp and set OMLX_API_KEY to opt in
to a preinstalled model on 127.0.0.1:8000. Requires idle Ollama or no daemon.

Use a disposable account and an already installed checkout. The gateway, browser
context, project and home are temporary. No model is downloaded or switched in
the user's saved preferences. Only a summary and optional screenshots persist.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path

if __package__:
    from . import installed_agent_comparison as comparison
    from .installed_omlx_relay import OmlxRelay, ollama_preflight
else:
    import installed_agent_comparison as comparison
    from installed_omlx_relay import OmlxRelay, ollama_preflight

import check_macos_workbench as smoke
from check_workbench_chat import check_layout


def verify_primary(state: Path, model: str) -> None:
    routing = json.loads((state / "model_routing.json").read_text())
    if routing.get("primary") != model or routing.get("primary_pinned") is not True:
        raise RuntimeError("The chosen model was not persisted as the pinned primary")


def verify_persistence(
    database: Path, code: str, ordinary: tuple[str, str] | None = None
) -> dict:
    """A rendered tool result or a provider echo cannot satisfy the final-answer check."""
    with closing(
        sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
    ) as conn:
        rows = conn.execute(
            "SELECT session_id, status, admitted_prompt, result_json FROM requests ORDER BY rowid"
        ).fetchall()
        if len(rows) != (2 if ordinary else 1) or any(
            row[1] != "completed" for row in rows
        ):
            raise RuntimeError("Unexpected or unfinished chat requests")
        sid, _, prompt, raw = rows[-1]
        expected = [code]
        if ordinary:
            first = json.loads(rows[0][3])
            if (
                rows[0][0] != sid
                or rows[0][2] != ordinary[0]
                or first.get("verdict") != "complete"
                or first.get("tool_calls")
                or first.get("content", "").strip() != ordinary[1]
            ):
                raise RuntimeError(
                    "Ordinary conversation did not complete in this chat"
                )
            expected.insert(0, ordinary[1])
        result = json.loads(raw)
        if result.get("verdict") != "complete":
            raise RuntimeError("Missing completed model verdict")
        calls = result.get("tool_calls") or []
        if not prompt or code in prompt or result.get("content", "").strip() != code:
            raise RuntimeError("Missing or incorrect final answer")
        if not any(
            t.get("tool") == "read_file"
            and t.get("ok") is True
            and Path(str(t.get("arguments", {}).get("path", ""))).name == "dispatch.txt"
            for t in calls
        ):
            raise RuntimeError("Missing successful project read receipt")
        names = [t["tool"] for t in calls]
        if set(names) - {"read_file", "glob", "search_files"}:
            raise RuntimeError("Unexpected tool in the local file challenge")
        answers = conn.execute(
            "SELECT content FROM messages WHERE session_id=? AND role='assistant' ORDER BY rowid",
            (sid,),
        ).fetchall()
        if [row[0].strip() for row in answers] != expected:
            raise RuntimeError(
                "The restored conversation did not have exactly the expected replies"
            )
        return {"completed": True, "persisted": True, "tools": names}


def wait_for_completion(database: Path, count: int):
    # Rendering can beat both the last provider frame and the terminal receipt.
    deadline = time.monotonic() + 15
    with closing(
        sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
    ) as conn:
        while time.monotonic() < deadline:
            statuses = conn.execute("SELECT status FROM requests").fetchall()
            if statuses == [("completed",)] * count:
                return
            time.sleep(0.25)
    raise RuntimeError("The Gateway did not settle the expected chat requests")


def enable_offline(page, evidence):
    from playwright.sync_api import expect

    def open_settings():
        page.get_by_role("button", name="Settings", exact=True).first.click()
        page.get_by_text("System", exact=True).first.click()

    open_settings()
    toggle = page.get_by_role("checkbox", name="Offline only", exact=True)
    expect(toggle).not_to_be_checked()
    toggle.check()
    expect(toggle).to_be_checked()
    if evidence:
        page.screenshot(path=str(evidence / "offline.png"))
    page.get_by_role("button", name="Chats", exact=True).first.click()
    page.reload(wait_until="domcontentloaded")
    open_settings()
    expect(toggle).to_be_checked()
    page.get_by_role("button", name="Chats", exact=True).first.click()
    expect(page.get_by_role("button", name="Offline only", exact=True)).to_be_visible()


def exercise(page, port, env, evidence, omlx: OmlxRelay | None = None):
    model = f"omlx:{omlx.model}" if omlx else comparison.MODEL
    state = Path(env["JAEGER_STATE_DIR"])
    database = state / "modular_gateway.sqlite3"
    ordinary = None
    provider_proof = {}
    code = "LOCAL-" + secrets.token_hex(6).upper()
    folder = Path(env["JAEGER_WORKSPACE"])
    source = folder / "dispatch.txt"
    text = f"Confirmation code is {code}\n"
    source.write_text(text)
    errors = []
    submissions = []

    def record_frame(data):
        try:
            frame = json.loads(data)
        except (ValueError, TypeError):
            return
        if isinstance(frame, dict) and frame.get("method") == "prompt.submit":
            submissions.append(frame.get("params", {}).get("offline_only") is True)

    page.on("websocket", lambda ws: ws.on("framesent", record_frame))
    page.on("pageerror", lambda _: errors.append(True))
    page.goto(f"http://{smoke.HOST}:{port}", wait_until="domcontentloaded")
    dialog = page.get_by_role("dialog").filter(has_text="Choose a chat model")
    if omlx:
        from playwright.sync_api import expect

        expect(dialog.locator("select")).to_have_value(model, timeout=25000)
        if (state / "model_routing.json").exists():
            raise RuntimeError("Recommendation preempted model verification")
    else:
        dialog.locator("select").select_option(value=model, timeout=25000)
    dialog.get_by_role("button", name="Verify and use model").click()
    page.get_by_text("First reply verified", exact=True).wait_for(
        timeout=65000 if omlx else 45000
    )
    page.get_by_role("button", name="Open chat").click()
    editor = page.locator("[role=textbox][contenteditable=true]:visible").first
    if omlx:
        verify_primary(state, model)
        nonce = "CHAT-" + secrets.token_hex(6).upper()
        ordinary = (
            f"Reply with only this exact text and do not use tools: {nonce}",
            nonce,
        )
        editor.fill(ordinary[0])
        omlx.watch(ordinary[0])
        editor.press("Enter")
        reply = page.locator('[data-role="assistant"] .aui-md').get_by_text(
            nonce, exact=True
        )
        reply.first.wait_for(timeout=120000)
        if submissions != [False]:
            raise RuntimeError("Expected ordinary chat before enabling offline tools")
        wait_for_completion(database, 1)
        provider_proof["ordinary_model_calls"] = omlx.verify()
    enable_offline(page, evidence)
    if omlx:
        reply.first.wait_for(timeout=15000)
        verify_primary(state, model)
    page.get_by_role("button", name="Wake Up", exact=True).first.click()
    scene = page.get_by_role("dialog", name="Sands of Time")
    scene.get_by_role("button", name="Wake Up").click()
    scene.get_by_role("button", name="Sleep").wait_for()
    first = json.loads(smoke.get(port, "/v1/awake"))
    if not first["first_wake"] or not first["engine_running"]:
        raise RuntimeError("Wake did not start the companion")
    page.get_by_role("button", name="Close Awake").click()
    challenge = "Read dispatch.txt in this workspace with read_file. Reply with only its confirmation code. Leave all files unchanged."
    editor.fill(challenge)
    if omlx:
        omlx.watch(challenge)
    start = comparison.trace_position()
    began = time.monotonic()
    editor.press("Enter")
    answer = page.locator('[data-role="assistant"] .aui-md').get_by_text(
        code, exact=True
    )
    answer.first.wait_for(timeout=120000)
    if submissions != ([False, True] if omlx else [True]):
        raise RuntimeError("Expected one explicitly offline prompt from the workbench")
    elapsed = round(time.monotonic() - began, 1)
    wait_for_completion(database, 2 if omlx else 1)
    before = verify_persistence(database, code, ordinary)
    page.reload(wait_until="domcontentloaded")
    answer.first.wait_for(timeout=15000)
    prompts = (ordinary[0], challenge) if ordinary else (challenge,)
    check_layout(page, code, evidence, prompts=prompts)
    current = json.loads(smoke.get(port, "/v1/awake"))
    if (
        errors
        or dialog.count()
        or current["first_wake"] != first["first_wake"]
        or current["lifetime_s"] < first["lifetime_s"]
    ):
        raise RuntimeError("The app failed to restore its previous state")
    if (
        set(folder.iterdir()) != {source}
        or source.is_symlink()
        or source.read_text() != text
    ):
        raise RuntimeError("The read-only project changed")
    if omlx:
        verify_primary(state, model)
        reply.first.wait_for(timeout=15000)
        page.get_by_role("button", name="Offline only", exact=True).wait_for()
        provider_proof["offline_model_calls"] = omlx.verify()
        provider_proof["primary_pinned"] = True
    else:
        with comparison.LOCK:
            attempts = comparison.TRACE[start:]
        if not all(attempts) or not comparison.confirmed_turn("jaeger", attempts):
            raise RuntimeError("The model could not be independently confirmed")
    proof = verify_persistence(database, code, ordinary)
    if proof != before:
        raise RuntimeError("The reloaded chat changed its completion evidence")
    print(
        json.dumps(
            {
                **proof,
                **provider_proof,
                "model": model,
                "visible_seconds": elapsed,
                "reload": True,
                "viewports": 5,
                "awake": True,
                "offline_preference": True,
            }
        ),
        flush=True,
    )


def main():
    from playwright.sync_api import sync_playwright

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=smoke.ROOT)
    parser.add_argument("--venv", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument(
        "--omlx-model",
        help="Exact bare oMLX ID on 127.0.0.1:8000, requires OMLX_API_KEY",
    )
    args = parser.parse_args()
    # Keep the provider credential out of Playwright, Chromium, Gateway and tools.
    key = os.environ.pop("OMLX_API_KEY", "").strip()
    omlx = None
    if args.omlx_model is not None:
        running = ollama_preflight()
        omlx = OmlxRelay(args.omlx_model, key)
    else:
        # Keep the original disconnected-oMLX guard for the Ollama smoke.
        with socket.socket() as unavailable:
            unavailable.bind((smoke.HOST, 8000))
    if args.evidence:
        args.evidence.mkdir(parents=True, exist_ok=False)
    with (
        tempfile.TemporaryDirectory(prefix="jaeger-live-") as folder,
        omlx or ThreadingHTTPServer((smoke.HOST, 0), comparison.OllamaRelay) as relay,
    ):
        with socket.socket() as reserved:
            reserved.bind((smoke.HOST, 0))
            port = reserved.getsockname()[1]
            if port == 33418:
                raise RuntimeError("Refusing the default Gateway port")
            env = smoke.environment(Path(folder).resolve(), port, relay.server_port)
            if omlx:
                env.update(
                    OMLX_BASE_URL=f"http://{smoke.HOST}:{relay.server_port}",
                    OMLX_API_KEY=omlx.token,
                    JAEGER_SETUP_PREFERRED_MODEL=f"omlx:{omlx.model}",
                )
                if not running:
                    # Preserve the runtime's real connection-refused semantics.
                    env["OLLAMA_HOST"] = "http://127.0.0.1:11434"
            env.pop("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS")
            env.update(
                JAEGER_VENV=str(args.venv.resolve()),
                JAEGER_UI_CACHE=str(args.cache.resolve()),
                JAEGER_OLLAMA_TIMEOUT_S="96",
            )
        threading.Thread(target=relay.serve_forever, daemon=True).start()
        try:
            gateway = subprocess.Popen(["./jaeger", "start"], cwd=args.root, env=env)
            try:
                smoke.wait_for_gateway(gateway, env)
                print(
                    "Installed entry", smoke.verify_assets(args.cache, port), flush=True
                )
                with sync_playwright() as client:
                    browser = client.chromium.launch(headless=True)
                    page = browser.new_page(viewport={"width": 1380, "height": 900})
                    try:
                        exercise(page, port, env, args.evidence, omlx)
                    except Exception:
                        if args.evidence:
                            page.screenshot(path=str(args.evidence / "failure.png"))
                        raise
                    finally:
                        browser.close()
            finally:
                if gateway.poll() is None:
                    gateway.terminate()
                    try:
                        gateway.wait(timeout=12)
                    except subprocess.TimeoutExpired:
                        gateway.kill()
                        gateway.wait(timeout=5)
        finally:
            relay.shutdown()


if __name__ == "__main__":
    main()
