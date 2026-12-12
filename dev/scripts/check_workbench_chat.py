"""Check the installed browser UI and Gateway with an isolated loopback model.

Requires Playwright with Chromium, an installed Jaeger venv and a built web cache.
Does not use the current account's Gateway, models, project files or browser state.
"""

from __future__ import annotations

import argparse
import json
import secrets
import socket
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import check_macos_workbench as smoke

MODEL = "qwen3.5:9b"
ALT_MODEL = "qwen3.5:4b"
CLOUD_FIXTURE = "review-fixture:cloud"


class TestProvider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        return

    def respond(self):
        request = json.loads(
            self.rfile.read(int(self.headers.get("Content-Length") or 0)) or "{}"
        )
        data = {"models": []}
        models = getattr(self.server, "fixture_models", (MODEL,))
        if self.path == "/api/tags":
            data = {
                "models": [
                    {
                        "name": model_id,
                        "model": model_id,
                        "size": 6300000000 if model_id == MODEL else 3000000000,
                        "details": {"family": "qwen"},
                    }
                    for model_id in models
                ]
            }
        elif self.path == "/api/version":
            data = {"version": "0.20.1"}
        elif self.path == "/api/show":
            data = {
                "capabilities": ["completion", "tools"],
                "model_info": {"qwen.context_length": 32000},
            }
        elif self.path == "/api/chat":
            model = request.get("model")
            self.server.requests.append(model)
            if model not in models:
                self.send_error(422)
                return
            scenario = getattr(self.server, "scenario", None)
            if scenario is not None and request.get("tools"):
                scenario.reply(self, request)
                return
            reply = self.server.nonce if request.get("tools") else "OK"
            data = {
                "model": model,
                "message": {"role": "assistant", "content": reply},
                "done": True,
                "done_reason": "stop",
                "eval_count": 5,
                "prompt_eval_count": 23,
            }
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write((json.dumps(data) + "\n").encode())

    do_GET = do_POST = respond


def check_compact_prompts(page, prompts, evidence):
    """Pinned prompts intentionally preview one line. Verify the complete text opens."""
    from playwright.sync_api import expect

    rows = page.locator('[data-slot="aui_user-message-root"]')
    text = '[data-slot="aui_user-message-text"]'
    expect(rows.locator(text)).to_have_text(list(prompts))
    toggles = []
    for index in range(len(prompts)):
        row = rows.nth(index)
        # Mouse clicks the local read-only bubble. Touch uses the adjacent chevron.
        toggle = row.locator('button.composer-human-message, [data-slot="aui_user-touch-expand"]')
        expect(toggle).to_have_attribute("aria-expanded", "false")
        toggle.click(timeout=5000)
        expect(toggle).to_have_attribute("aria-expanded", "true")
        # Text assertions alone pass even if CSS still clips the entire second line.
        if not row.locator(text).evaluate("""text => {
            for (let box = text; box; box = box.parentElement) {
                if (!box.clientHeight || box.scrollHeight > box.clientHeight + 1 ||
                    box.scrollWidth > box.clientWidth + 1) return false
                if (box.matches('.composer-human-message')) return true
            }
            return false
        }"""):
            raise RuntimeError(f"Expanded prompt {index + 1} is clipped at 390px")
        toggles.append(toggle)
    if evidence:
        page.mouse.move(0, 0)
        page.screenshot(path=str(evidence / "chat-390-expanded.png"))
    for toggle in reversed(toggles):
        toggle.click(timeout=5000)
        expect(toggle).to_have_attribute("aria-expanded", "false")


def check_prompt_time(page, width):
    """A prompt's hover timestamp must fit inside the transcript, clear of its controls."""
    from playwright.sync_api import expect

    row = page.locator('[data-slot="aui_user-message-root"]').first
    bubble = row.locator(".composer-human-message")
    if bubble.evaluate("el => el.matches('[data-selectable-text=true]')"):
        # Touch uses a dedicated row of controls without hover metadata.
        expect(row.locator('[data-slot="aui_user-bubble-tail"] time')).to_have_count(0)
        return
    bubble.hover(timeout=5000)
    tail = row.locator('[data-slot="aui_user-bubble-tail"]')
    expect(tail).to_have_css("opacity", "1")
    stamp = tail.locator("time[datetime]")
    expect(stamp).to_be_visible()
    if not stamp.evaluate("""time => {
        const bounds = time.closest('[data-slot="aui_thread-viewport"]').getBoundingClientRect()
        const rect = time.getBoundingClientRect()
        const row = time.closest('[data-slot="aui_user-message-root"]')
        if (rect.left < bounds.left || rect.right > bounds.right) return false
        return [...row.querySelectorAll('button')].every(button => {
            const other = button.getBoundingClientRect()
            return rect.bottom <= other.top || rect.top >= other.bottom ||
                rect.right <= other.left || rect.left >= other.right
        })
    }"""):
        raise RuntimeError(f"Prompt timestamp is clipped or covers a control at {width}px")
    page.mouse.move(0, 0)


def check_layout(page, nonce, evidence, *, with_team=False, prompts=()):
    # Wait for the actual hit target. Text is already in the DOM during the connection overlay.
    chip = page.get_by_test_id("chat-agent-chip")
    # The Hermes renderer only shows a switcher when a choice exists.
    target = chip if with_team else page.get_by_role("textbox", name="Message Jaeger")
    bubble = page.locator(".composer-human-message").first
    target.click(trial=True, timeout=8000)
    failures = []
    for width in (390, 768, 900, 1024, 1440):
        page.set_viewport_size({"width": width, "height": 880})
        page.evaluate("() => document.fonts.ready")
        target.click(trial=True, timeout=5000)
        page.get_by_text(nonce, exact=True).first.wait_for(timeout=5000)
        if evidence:
            page.screenshot(path=str(evidence / f"chat-{width}.png"))
        if width == 390 and prompts:
            check_compact_prompts(page, prompts, evidence)
        if prompts:
            check_prompt_time(page, width)
        if not with_team and chip.count():
            raise RuntimeError("Unexpected agent switcher in a one-agent chat")
        a, b = target.bounding_box(), bubble.bounding_box()
        overlap = all(
            min(a[k] + a[s], b[k] + b[s]) > max(a[k], b[k])
            for k, s in (("x", "width"), ("y", "height"))
        )
        if overlap or page.evaluate("document.body.scrollWidth > window.innerWidth"):
            failures.append(width)
    if failures:
        raise RuntimeError(
            f"Chat controls overlap the prompt or page overflows at {failures}"
        )


def verify_solo(page, port):
    roster = json.loads(smoke.get(port, "/v1/bots?include_disabled=true"))
    if roster.get("bots") != []:
        raise RuntimeError(
            "Fresh desktop created specialists before the owner opted in"
        )
    profiles = page.evaluate(
        """async () => {
            const {profiles} = await (await fetch('/api/profiles')).json()
            return profiles.map(p => [p.display_name, p.is_default])
        }"""
    )
    if profiles != [["Jaeger", True]]:
        raise RuntimeError("Expected only the Jaeger profile during setup")


def add_test_team(page, port):
    # Only the multi-agent scenarios opt in to specialists, after solo setup.
    origin = f"http://{smoke.HOST}:{port}"
    for name in ("Coder", "Ops", "Researcher", "Creator"):
        reply = page.request.post(
            origin + "/v1/bots",
            headers={"Origin": origin, "Sec-Fetch-Site": "same-origin"},
            data={
                "bot_id": name.lower(),
                "name": name,
                "specialty": name,
                "instructions": f"Use the {name} test team's review checklist.",
            },
        )
        if not reply.ok or not reply.json().get("ok"):
            raise RuntimeError(f"Could not add the {name} test specialist")
    page.reload(wait_until="domcontentloaded")


def capture_setup(page, button, path):
    # The CONNECTING overlay ignores pointer hits during its exit animation.
    page.locator('[data-glass-opaque][class*="--z-connecting"]').wait_for(
        state="detached", timeout=15000
    )
    button.click(trial=True, timeout=15000)
    page.screenshot(path=str(path))


def finish_first_setup(page, port, calls, evidence, *, keyboard=False, timeout=15000):
    """Resume after model verification. First chat must wait for a durable Wake."""
    from playwright.sync_api import expect
    from workbench_recovery import activate

    choose = page.get_by_role("dialog", name="Choose a chat model")
    ready = page.get_by_role("dialog", name="Ready to wake Jaeger", exact=True)
    editor = page.get_by_role("textbox", name="Message Jaeger")
    start = calls()
    if keyboard:
        activate(page, choose, "Verify and use model")
    else:
        choose.get_by_role("button", name="Verify and use model").click()
    expect(ready).to_be_visible(timeout=timeout)
    for action in ("jaeger:awake", "jaeger:activity"):
        page.evaluate("name => window.dispatchEvent(new CustomEvent(name, {cancelable: true}))", action)
        expect(page.locator("dialog.ja-awake[open]")).to_have_count(0)
        expect(ready).to_be_visible()
    permissions = ready.get_by_role("combobox", name="Permissions", exact=True)
    expect(permissions).to_be_enabled(timeout=15000)
    if keyboard:
        # The test Gateway has its own disposable state. Exercise both the
        # permission confirmation and the persisted value before first Wake.
        initial = permissions.input_value()
        choice, expected = ("manual", "ask_on_write") if initial != "manual" else ("edits", "auto_accept_edits")
        permissions.select_option(choice)
        page.get_by_role("button", name="Apply permissions", exact=True).click(timeout=10000)
        expect(permissions).to_have_value(choice)
        if json.loads(smoke.get(port, "/v1/execution-mode"))["autonomy_mode"] != expected:
            raise RuntimeError("Setup permission change did not reach the Gateway")
    before = json.loads(smoke.get(port, "/v1/awake"))
    if before["first_wake"] is not None or before["state"] != "asleep" or calls() != start + 1:
        raise RuntimeError("Model setup must verify once without starting the lifetime")
    page.reload(wait_until="domcontentloaded")
    expect(ready).to_be_visible(timeout=25000)
    expect(choose).to_have_count(0)
    if keyboard:
        expect(permissions).to_have_value(choice)
        permissions.select_option(initial)
        confirm = "Enable full access" if initial == "off" else "Apply permissions"
        page.get_by_role("button", name=confirm, exact=True).click(timeout=10000)
        expect(permissions).to_have_value(initial)
    if evidence:
        capture_setup(
            page, ready.get_by_role("button", name="Wake Up Jaeger", exact=True),
            evidence / "ready-to-wake.png",
        )
    resumed = json.loads(smoke.get(port, "/v1/awake"))
    if resumed["first_wake"] is not None or calls() != start + 1:
        raise RuntimeError("Resuming setup woke Jaeger or repeated model verification")

    receipts = []

    def observe_wake(route):
        request = route.request
        if request.method != "POST" or request.post_data_json.get("action") != "wake":
            route.continue_()
            return
        response = route.fetch(max_redirects=0)
        # Withhold the real response until we know the dialog still blocks chat.
        saved = json.loads(smoke.get(port, "/v1/awake"))
        receipts.append((response.status, response.json(), saved, ready.is_visible()))
        route.fulfill(response=response)

    endpoint = f"http://{smoke.HOST}:{port}/v1/awake"
    page.route(endpoint, observe_wake)
    try:
        if keyboard:
            activate(page, ready, "Wake Up Jaeger", key="Space")
        else:
            ready.get_by_role("button", name="Wake Up Jaeger", exact=True).click()
        expect(ready).to_have_count(0, timeout=15000)
        editor.click(trial=True, timeout=15000)
    finally:
        page.unroute(endpoint, observe_wake)
    if len(receipts) != 1 or calls() != start + 1:
        raise RuntimeError("Expected one Wake and no second model call")
    status, receipt, saved, blocked = receipts[0]
    if (
        not blocked or status != 200 or not saved["first_wake"]
        or receipt.get("first_wake") != saved["first_wake"]
        or saved["state"] != "awake" or not saved["engine_running"]
        or saved["revision"] != resumed["revision"] + 1
    ):
        raise RuntimeError("First chat did not wait for one persisted Wake")
    expect(editor).to_have_text("")
    expect(page.locator('[data-slot="aui_user-message-root"], [data-role="assistant"]')).to_have_count(0)
    expect(page.get_by_role("dialog", name="Sands of Time")).to_have_count(0)
    expect(page.get_by_role("button", name="Awake", exact=True).first).to_be_visible()
    return saved


def verify_lifetime(port, previous):
    current = json.loads(smoke.get(port, "/v1/awake"))
    if (
        current["first_wake"] != previous["first_wake"]
        or current["lifetime_s"] < previous["lifetime_s"]
        or current["revision"] != previous["revision"]
        or current["state"] != previous["state"]
    ):
        raise RuntimeError("Reload or restart changed the lifetime or replayed Wake")


def exercise(page, port, provider, evidence, *, usage_home: Path | None = None):
    from playwright.sync_api import expect
    from workbench_recovery import activate

    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)[:180]))
    page.goto(f"http://{smoke.HOST}:{port}", wait_until="domcontentloaded")
    dialog = page.get_by_role("dialog", name="Choose a chat model")
    dialog.get_by_role("combobox", name="Model", exact=True).select_option(
        value=MODEL, timeout=25000
    )
    verify_solo(page, port)
    if evidence:
        capture_setup(
            page, dialog.get_by_role("button", name="Verify and use model", exact=True),
            evidence / "first-setup.png",
        )
    awake = finish_first_setup(
        page, port, lambda: len(provider.requests), evidence, keyboard=True
    )
    expect(dialog).to_have_count(0)
    expect(page.locator("body")).to_contain_text("Qwen3.5:9B")
    if usage_home is not None:
        from workbench_usage import verify_usage

        verify_usage(page, usage_home, evidence)
    page.get_by_role("button", name="Awake", exact=True).first.click()
    scene = page.get_by_role("dialog", name="Sands of Time")
    expect(scene.get_by_role("button", name="Close Awake")).to_be_focused()
    scene.get_by_role("button", name="Sleep").wait_for()
    activate(page, scene, "Activity")
    expect(scene.get_by_role("button", name="Activity", exact=True)).to_have_attribute(
        "aria-pressed", "true"
    )
    expect(scene.get_by_text("No eligible goal to review.")).to_be_visible(
        timeout=12000
    )
    activate(page, scene, "Settings", backwards=True)
    expect(scene.get_by_role("button", name="Settings", exact=True)).to_have_attribute(
        "aria-pressed", "true"
    )
    scene.get_by_role("button", name="Custom", exact=True).click()
    profile = scene.get_by_role("combobox", name="Intelligence profile", exact=True)
    expect(profile).to_have_value("power_saving")
    pause = scene.get_by_label("Pause personal activity", exact=True)
    pause.click()
    expect(pause).to_be_checked()
    expect(scene.get_by_text("Personal activity paused", exact=True)).to_be_visible()
    scene.get_by_role("button", name="Sleep", exact=True).click()
    activate(page, scene, "Wake Up", key="Space")
    expect(scene.get_by_text("Personal activity paused", exact=True)).to_be_visible()
    pause.click()
    expect(pause).not_to_be_checked()
    expect(scene.get_by_text("Personal activity paused", exact=True)).to_have_count(0)
    scene.get_by_role("button", name="Default · Recommended").click()
    expect(profile).to_have_count(0)
    updated = json.loads(smoke.get(port, "/v1/awake"))
    if len(updated["recent_checks"]) != 1 or updated["custom"]:
        raise RuntimeError("A paused wake admitted work or failed to restore defaults")
    if json.loads(smoke.get(port, "/v1/awake/journal"))["entries"]:
        raise RuntimeError("A personal check invented a journal entry")
    page.get_by_role("button", name="Close Awake").click()
    editor = page.locator("[role=textbox][contenteditable=true]:visible").first
    prompt = "Confirm this project is ready for the review meeting. Reply with the confirmation code only."
    editor.fill(prompt)
    editor.press("Enter")
    page.get_by_text(provider.nonce, exact=True).first.wait_for(timeout=15000)
    page.reload(wait_until="domcontentloaded")
    page.get_by_text(provider.nonce, exact=True).first.wait_for(timeout=15000)
    verify_solo(page, port)
    expect(page.get_by_role("textbox", name="Message Jaeger")).to_be_visible()
    expect(dialog).to_have_count(0)
    if updated["first_wake"] != awake["first_wake"]:
        raise RuntimeError("Sleep and Wake reset the original lifetime")
    verify_lifetime(port, updated)
    check_layout(page, provider.nonce, evidence, prompts=(prompt,))
    if len(provider.requests) < 2 or set(provider.requests) != {MODEL} or errors:
        raise RuntimeError(
            f"Unexpected model requests or browser errors: {provider.requests}, {errors}"
        )
    return prompt


def stop_gateway(gateway):
    if gateway.poll() is None:
        gateway.terminate()
        try:
            gateway.wait(timeout=12)
        except subprocess.TimeoutExpired:
            gateway.kill()
            gateway.wait(timeout=5)


def main():
    from playwright.sync_api import sync_playwright
    from workbench_recovery import recovery_check

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=smoke.ROOT)
    parser.add_argument("--venv", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument(
        "--switching",
        action="store_true",
        help="Also exercise specialist tabs, two projects, drafts and a background stream",
    )
    parser.add_argument(
        "--workers",
        action="store_true",
        help="Exercise worker control with a scripted provider",
    )
    args = parser.parse_args()
    if args.evidence:
        args.evidence.mkdir(parents=True, exist_ok=False)
    with (
        tempfile.TemporaryDirectory() as folder,
        ThreadingHTTPServer((smoke.HOST, 0), TestProvider) as model,
    ):
        model.requests = []
        model.fixture_models = (MODEL, ALT_MODEL) if args.switching else (MODEL,)
        if args.workers:
            model.fixture_models += (CLOUD_FIXTURE,)
        model.nonce = "CHAT-" + secrets.token_hex(6).upper()
        with socket.socket() as reserved:
            reserved.bind((smoke.HOST, 0))
            port = reserved.getsockname()[1]
            if port == 33418:
                raise RuntimeError("Refusing to use the default Gateway port")
            env = smoke.environment(Path(folder).resolve(), port, model.server_port)
            # Exercise normal installed desktop startup in this disposable home.
            env.pop("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS")
            env.update(
                JAEGER_VENV=str(args.venv.resolve()),
                JAEGER_UI_CACHE=str(args.cache.resolve()),
                OMLX_BASE_URL=f"http://{smoke.HOST}:{model.server_port}",
            )
        threading.Thread(target=model.serve_forever, daemon=True).start()
        gateway = subprocess.Popen(["./jaeger", "start"], cwd=args.root, env=env)
        try:
            smoke.wait_for_gateway(gateway, env)
            bundle = smoke.verify_assets(args.cache, port)
            print("Bundle", bundle, flush=True)
            with sync_playwright() as client:
                browser = client.chromium.launch(headless=True)
                page = browser.new_page(viewport={"width": 1380, "height": 900})
                prompt = exercise(
                    page,
                    port,
                    model,
                    args.evidence,
                    usage_home=Path(folder) if args.switching else None,
                )
                if not args.workers:
                    before_restart = json.loads(smoke.get(port, "/v1/awake"))
                    with recovery_check(page, env, model, MODEL, prompt) as verify_disconnected:
                        stop_gateway(gateway)
                        verify_disconnected()
                        gateway = subprocess.Popen(
                            ["./jaeger", "start"], cwd=args.root, env=env
                        )
                        smoke.wait_for_gateway(gateway, env)
                        if smoke.verify_assets(args.cache, port) != bundle:
                            raise RuntimeError("The installed bundle changed during restart")
                    verify_lifetime(port, before_restart)
                if args.workers or args.switching:
                    add_test_team(page, port)
                    check_layout(page, model.nonce, None, with_team=True)
                if args.workers:
                    from workbench_workers import (
                        verify_specialist_model,
                        verify_workers,
                    )

                    verify_specialist_model(
                        page, port, model, MODEL, CLOUD_FIXTURE, args.evidence
                    )
                    verify_workers(page, port, model, env, args.evidence)
                if args.switching:
                    from workbench_switching import verify_switching

                    verify_switching(page, port, model, env, MODEL, args.evidence)
                browser.close()
            print(
                "Passed keyboard setup, Awake, chat, reload and five viewport checks with a test provider."
            )
        finally:
            stop_gateway(gateway)
            model.shutdown()


if __name__ == "__main__":
    main()
