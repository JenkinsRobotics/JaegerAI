"""Check a staged Mac installer with Playwright, without credentials or a real phone."""
from __future__ import annotations

import argparse
import json
import secrets
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import urllib.request


def wait_for_gateway(base: str, proc: subprocess.Popen) -> None:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError("Test Gateway exited. Inspect gateway.log.")
        try:
            with urllib.request.urlopen(base + "/health", timeout=3) as response:
                assert json.load(response)["pid"] == proc.pid, "Unexpected Gateway owner"
            with urllib.request.urlopen(base, timeout=3) as response:
                assert response.geturl().startswith(base + "/web/login?"), "Missing browser sign-in"
            return
        except OSError:
            time.sleep(0.3)
    raise TimeoutError("Test Gateway did not become ready")


def check_ui(base: str, output: Path, record: bool, password: str) -> None:
    from playwright.sync_api import expect, sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        size = {"width": 1280, "height": 850}
        options = {"record_video_dir": str(output), "record_video_size": size} if record else {}
        page = browser.new_page(viewport=size, **options)
        failures = []
        page.on("pageerror", lambda err: failures.append(type(err).__name__))
        page.on("response", lambda r: failures.append((r.status, r.url.split("?")[0])) if r.status >= 400 else None)

        def shot(name: str) -> None:
            if record:
                page.wait_for_timeout(1500)  # Reading time in the optional video.
            page.screenshot(path=str(output / (name + ".png")), animations="disabled")

        try:
            page.goto(base, wait_until="networkidle")
            expect(page.get_by_role("heading", name="Sign in")).to_be_visible()
            expect(page.locator(".nx-chat")).to_have_count(0)
            page.get_by_label("Username").fill("sample")
            page.get_by_label("Password").fill(password)
            page.get_by_role("button", name="Sign in", exact=True).click()
            expect(page.get_by_role("heading", name="Welcome back.")).to_be_visible()
            page.set_viewport_size({"width": 1085, "height": 911})
            expect(page.get_by_role("button", name="New group chat", exact=True)).to_be_visible()
            expect(page.locator(".nx-rail-group-row, .nx-profile")).to_have_count(0)
            expect(page.locator("[data-slot=portal-chat-bar-tools] button")).to_have_count(3)
            expect(page.locator(".nx-chat-main")).to_have_css("background-color", "rgb(14, 14, 27)")
            for kind in ("client", "backend"):
                chip = page.locator(f".nx-sb-chip[data-chip={kind}]")
                expect(chip).to_be_visible()
                expect(chip).to_contain_text(kind + " v")
                expect(chip).not_to_contain_text("unknown")
            shot("welcome")
            page.get_by_role("button", name="New group chat", exact=True).click()
            form = page.locator(".nx-agent-actions form")
            form.get_by_label("Name", exact=True).fill("Sample group")
            members = form.get_by_role("checkbox")
            members.nth(0).check()
            members.nth(1).check()
            form.get_by_role("button", name="Create", exact=True).click()
            groups = page.get_by_role("region", name="Group chats")
            expect(groups.locator(".nx-rail-group-row")).to_have_count(1)
            expect(groups).to_contain_text("Sample group")
            expect(groups).to_contain_text("2 agents")
            page.reload(wait_until="networkidle")
            expect(groups.locator(".nx-rail-group-row")).to_have_count(1)
            expect(groups).to_contain_text("2 agents")
            page.get_by_role("button", name="View", exact=True).click()
            page.get_by_role("menuitem", name="Setup and suggestions").click()
            button = page.get_by_role("button", name="Set up JaegerAI or try a guided task")
            expect(button).to_be_visible()
            expect(button).not_to_have_css("background-color", "rgba(0, 0, 0, 0)")
            button.click()
            dialog = page.get_by_role("dialog", name="Set up JaegerAI")
            owner = dialog.get_by_label("Your name")
            expect(owner).to_be_visible()
            for label in ("Camera · Off", "Microphone · Off"):
                expect(dialog.get_by_role("button", name=label)).to_have_attribute("aria-pressed", "false")
            expect(dialog.get_by_text("Start sign-in")).to_be_visible()
            shot("setup")
            owner.fill("Alex")
            dialog.get_by_role("button", name="Save", exact=True).click()
            expect(owner).to_be_hidden()
            shot("controls")
            summary = dialog.locator("summary")
            summary.click()
            dialog.get_by_text("Create phone login").scroll_into_view_if_needed()
            shot("phone")
            summary.click()
            for label in ("Research something for me", "Organize my files", "Create something",
                          "Work with me", "Connect my phone", "Plan my day"):
                choice = dialog.get_by_role("button", name=label, exact=True)
                choice.click()
                expect(choice).to_have_attribute("aria-pressed", "true")
                if label == "Connect my phone":
                    expect(dialog.get_by_text("iPhone support is still in testing.", exact=False)).to_be_visible()
                    continue
                prompt = dialog.get_by_label("Guided request")
                original = prompt.input_value()
                assert original.strip(), "Empty guided request"
                edited = original + " Ask before making changes."
                prompt.fill(edited)
                expect(prompt).to_have_value(edited)
                dialog.evaluate("e => e.scrollTop = e.scrollHeight")
                shot(label.split()[0].lower())
            page.set_viewport_size({"width": 390, "height": 844})
            expect(dialog).to_be_visible()
            dialog.evaluate("e => e.scrollTop = e.scrollHeight")
            assert dialog.evaluate("e => e.scrollWidth <= e.clientWidth"), "Horizontal overflow"
            shot("narrow")
            dialog.get_by_role("button", name="Close", exact=True).click()
            expect(dialog).to_be_hidden()
            page.set_viewport_size(size)
            page.get_by_role("button", name="Close setup and suggestions").click()
            page.get_by_role("button", name="sample", exact=True).click()
            page.get_by_role("button", name="Sign out", exact=True).click()
            expect(page.get_by_label("Username")).to_be_visible()
            page.goto(base)
            expect(page.locator(".nx-chat")).to_have_count(0)
            expect(page.get_by_label("Username")).to_be_visible()
            assert not failures, failures
        finally:
            page.close()
            browser.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=Path, help="Exact build.* directory from --check-install")
    parser.add_argument("output", type=Path, help="New private directory outside the checkout")
    parser.add_argument("--record", action="store_true", help="Also save a silent browser recording")
    args = parser.parse_args()
    stage = args.stage.resolve(strict=True)
    output = args.output.resolve()
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    dist = stage / "web"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    with tempfile.TemporaryDirectory(dir=output) as home, (output / "gateway.log").open("w") as log:
        workspace = Path(home) / "Jaeger Workspace"
        workspace.mkdir()
        env = dict(HOME=home, PATH="/usr/bin:/bin:/usr/sbin:/sbin", JAEGER_GATEWAY_HOST="127.0.0.1",
                   JAEGER_GATEWAY_PORT=str(port), JAEGER_WEBUI_DIR=str(dist), JAEGER_UI_DIST=str(dist),
                   JAEGER_DISABLE_ALL_OPTIONAL_WORKERS="1", JAEGER_TEST_HEADLESS="1",
                   JAEGER_HERMES_BRIDGE_UPSTREAM="", JAEGER_STATE_DIR=home + "/.jaeger",
                   JAEGER_WORKSPACE=str(workspace))
        command = [str(stage / "venv/bin/python"), "-I", "-B", "-m", "jaeger_ai", "start"]
        password = secrets.token_urlsafe(28)
        subprocess.run([*command[:3], "-c",
                        "import os,sys,pathlib; from jaeger_gateway.web_login import set_web_password; "
                        "set_web_password(pathlib.Path(os.environ['JAEGER_STATE_DIR']), 'sample', sys.stdin.read())"],
                       env=env, input=password, text=True, check=True, cwd=workspace)
        proc = subprocess.Popen(command, cwd=workspace, env=env, stdout=log, stderr=log)
        try:
            base = f"http://127.0.0.1:{port}"
            wait_for_gateway(base, proc)
            check_ui(base, output, args.record, password)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
    print("Sign-in, group chat, setup, six starters, narrow layout and sign-out passed with a temporary local account.")


if __name__ == "__main__":
    main()
