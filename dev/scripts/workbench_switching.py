"""Exercise real workbench tabs and saved Gateway sessions using only a loopback Ollama fixture."""

from __future__ import annotations

import base64
import json
import re
import sqlite3
import subprocess
import threading
from contextlib import closing
from pathlib import Path


class Scenario:
    """No responses are injected into the browser or Gateway."""

    def __init__(self, workspace: Path, nonce: str):
        self.workspace = workspace
        self.nonce = nonce
        self.systems: list[str] = []
        self.served: list[str] = []
        self.waiting = False
        self.release = threading.Event()
        self.proof = f"read-proof-{nonce}"
        self.read_verified = False
        self.file_verified = False

    def reply(self, handler, request):
        handler.send_response(200)
        handler.send_header("Content-Type", "application/x-ndjson")
        handler.end_headers()

        def send(content, done=True, **fields):
            chunk = {
                "model": request["model"],
                "message": {"role": "assistant", "content": content, **fields},
                "done": done,
                "eval_count": 5,
                "prompt_eval_count": 23,
            }
            if done:
                chunk["done_reason"] = "stop"
            handler.wfile.write((json.dumps(chunk) + "\n").encode())
            handler.wfile.flush()

        messages = request["messages"]
        if not self.waiting:
            self.served.append(request["model"])
            self.systems.append(
                "\n".join(
                    m.get("content", "") for m in messages if m["role"] == "system"
                )
            )
            send(f"{self.nonce}-{len(self.systems)}")
            return

        project = self.workspace / "Alpha"
        self.file_verified |= f"attachment-{self.nonce}" in str(messages)
        selected = project / "selected.txt"
        if not any(self.proof in str(row.get("content", "")) for row in messages):
            send(
                "",
                tool_calls=[
                    {
                        "function": {
                            "name": "read_file",
                            "arguments": {"path": str(selected)},
                        }
                    }
                ],
            )
            return

        self.read_verified = True
        paragraphs = "\n\n".join(
            f"Paragraph {n} with sample text." for n in range(1, 53)
        )
        send(f"First {self.nonce}\n\n{paragraphs}\n\n", done=False)
        if not self.release.wait(45):
            send("Hold timed out")
            return
        send(
            "## Sample\n\n```python\nprint(42)\n```\n\n"
            "| Group | Number |\n|---|---|\n| Total | 42 |\n\n"
            "[Reference](https://example.org/test-fixture) and "
            f"[Project file]({selected})\n\n![Project icon]({project / 'icon.png'})\n\nFinal {self.nonce}"
        )


def verify_switching(page, port, model, env, selected_model, evidence):
    from playwright.sync_api import expect

    workspace = Path(env["JAEGER_WORKSPACE"])
    scenario = Scenario(workspace, model.nonce)
    for name in ("Alpha", "Beta"):
        folder = workspace / name
        subprocess.run(["git", "init", "-q", str(folder)], env=env, check=True)
        (folder / "selected.txt").write_text(
            scenario.proof if name == "Alpha" else name
        )
    (workspace / "Alpha/icon.png").write_bytes(
        base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        )
    )
    model.scenario = scenario
    origin = f"http://127.0.0.1:{port}"
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)[:180]))
    page.set_default_timeout(12000)
    # Receive the copy button's payload without modifying the host clipboard.
    page.add_init_script("""Object.defineProperty(navigator, 'clipboard', {
        value: {writeText: async text => { window.copiedCode = text }}
    })""")

    def configure(**data):
        response = page.request.post(
            origin + "/v1/bots",
            data={"bot_id": "weaver", **data},
            headers={"Sec-Fetch-Site": "same-origin", "Origin": origin},
        )
        if response.status != 200:
            raise RuntimeError(
                f"Cannot configure the disposable bot ({response.status})"
            )

    configure(name="Weaver", instructions="Speak with precise weaving metaphors.")
    bots = page.request.get(origin + "/v1/bots").json()["bots"]
    names = [bot["name"] for bot in bots]
    if set(names) != {"Coder", "Ops", "Researcher", "Creator", "Weaver"}:
        raise RuntimeError(f"Unexpected specialist roster: {names}")
    bots.sort(
        key=lambda item: ["Coder", "Ops", "Researcher", "Creator", "Weaver"].index(
            item["name"]
        )
    )
    editor = page.locator("[role=textbox][contenteditable=true]:visible").first
    page.reload(wait_until="domcontentloaded")
    editor.wait_for(timeout=20000)
    show = page.get_by_role("button", name="Show sidebar", exact=True)
    if show.count():
        show.first.click()

    def send(text):
        editor.fill(text)
        editor.press("Enter")

    def verify_owner(label, index):
        expect(page.locator("[data-slot=chat-agent-chip]:visible")).to_have_text(
            label, timeout=12000
        )
        expect(editor).to_have_attribute("aria-label", f"Message {label}")
        expect(
            page.locator(".portal-session-row[aria-current=page]:visible")
        ).to_contain_text(label + " session")
        expect(page.get_by_text(f"{scenario.nonce}-{index}", exact=True)).to_have_count(
            1, timeout=12000
        )

    def choose(name):
        page.get_by_role(
            "button", name=re.compile(r"^(project|Home|Beta|Alpha)$")
        ).last.click()
        page.get_by_role("menuitem", name="Change working directory").first.click()
        dialog = page.get_by_role("dialog", name="Change working directory")
        dialog.get_by_role("button", name=name, exact=True).click()
        expect(dialog.get_by_role("button", name="..", exact=True)).to_be_enabled()
        dialog.get_by_role("button", name="Select folder").click()
        expect(page.get_by_role("button", name=name, exact=True).last).to_be_visible()

    projects = {"Coder": "Alpha", "Ops": "Beta"}
    for index, bot in enumerate(bots, start=1):
        label = bot["name"]
        page.get_by_role(
            "button", name=re.compile("^New chat with this agent: " + label)
        ).first.click()
        expect(editor).to_have_attribute("aria-label", f"Message {label}")
        if label in projects:
            choose(projects[label])
        send(f"{label} session for the project readiness check.")
        page.get_by_text(f"{scenario.nonce}-{index}", exact=True).first.wait_for(
            timeout=20000
        )
        if bot["instructions"] not in scenario.systems[index - 1]:
            raise RuntimeError(f"The provider did not receive {label}'s instructions")
        verify_owner(label, index)
        editor.fill(f"{label} unsent draft 👋 end")
        page.reload(wait_until="domcontentloaded")
        verify_owner(label, index)
        expect(editor).to_have_text(f"{label} unsent draft 👋 end")
        print("Restored", label, flush=True)
    configure(enabled=False)
    send("Refuse this disabled turn.")
    expect(
        page.get_by_text("This specialist is unavailable.", exact=False).first
    ).to_be_visible()
    expect(editor).to_have_text("Refuse this disabled turn.")
    if len(scenario.systems) != len(bots):
        raise RuntimeError("The disabled specialist reached inference")
    database = Path(env["JAEGER_STATE_DIR"]) / "modular_gateway.sqlite3"
    try:
        with closing(sqlite3.connect(f"file:{database}?mode=ro", uri=True)) as db:
            for index, bot in enumerate(bots, start=1):
                records = db.execute(
                    "SELECT s.workspace, s.metadata_json FROM sessions s JOIN messages m "
                    "ON s.session_id=m.session_id WHERE m.role='assistant' AND m.content=?",
                    (f"{scenario.nonce}-{index}",),
                ).fetchall()
                if (
                    len(records) != 1
                    or json.loads(records[0][1]).get("bot_id") != bot["bot_id"]
                ):
                    raise RuntimeError(f"Incorrect stored owner for {bot['name']}")
                if (
                    bot["name"] in projects
                    and Path(records[0][0]) != workspace / projects[bot["name"]]
                ):
                    raise RuntimeError(f"Incorrect stored project for {bot['name']}")
            verify_stream(page, scenario, db, editor, projects, evidence)
            if set(model.requests) != {selected_model}:
                raise RuntimeError("The default model changed before an explicit pick")
            verify_model_switch(
                page, scenario, db, editor, model.fixture_models, origin
            )
    finally:
        scenario.release.set()
    if set(model.requests) != set(model.fixture_models) or errors:
        raise RuntimeError(
            f"Unexpected provider or browser errors: {model.requests}, {errors}"
        )


def verify_model_switch(page, scenario, db, editor, ids, origin):
    from playwright.sync_api import expect

    scenario.waiting = False
    primary, alternate = ids
    picker = page.get_by_role(
        "button", name=re.compile(r"^(Switch model|Model ·)")
    ).last

    def select(role):
        page.locator(".portal-session-open:visible").filter(
            has_text=role + " session"
        ).first.click()
        expect(editor).to_have_attribute("aria-label", f"Message {role}")
        expect(
            page.locator(".portal-session-row[aria-current=page]:visible")
        ).to_contain_text(role + " session")
        expect(
            page.get_by_text(
                f"{scenario.nonce}-{1 if role == 'Coder' else 2}", exact=True
            )
        ).to_be_visible()

    def confirm(role, expected):
        expect(editor).to_have_attribute("aria-label", f"Message {role}")
        expect(picker).to_have_text(
            re.compile(re.escape(expected), re.IGNORECASE), timeout=12000
        )
        number = len(scenario.served) + 1
        editor.fill(f"Confirm {role} model choice {number}.")
        editor.press("Enter")
        receipt = f"{scenario.nonce}-{number}"
        page.get_by_text(receipt, exact=True).first.wait_for(timeout=18000)
        if scenario.served[-1] != expected:
            raise RuntimeError(f"{role} picker disagrees with the model request")
        records = db.execute(
            "SELECT s.metadata_json FROM sessions s JOIN messages m ON s.session_id=m.session_id "
            "WHERE m.role='assistant' AND m.content=?",
            (receipt,),
        ).fetchall()
        if len(records) != 1:
            raise RuntimeError(
                f"{role} model selection did not produce one durable receipt"
            )
        metadata = json.loads(records[0][0])
        if (
            metadata.get("bot_id") != role.lower()
            or (metadata.get("model") or primary) != expected
        ):
            raise RuntimeError(
                f"{role} owner or model differs from the persisted choice"
            )

    select("Ops")
    expect(editor).to_have_text("Ops unsent draft 👋 end")
    editor.focus()
    expect(picker).to_have_text(re.compile(re.escape(primary), re.IGNORECASE))
    picker.click()
    expect(picker).to_have_attribute("aria-expanded", "true")
    choice = page.locator("[role=menuitem]:visible, [role=option]:visible").filter(
        has_text=re.compile(re.escape(alternate), re.IGNORECASE)
    )
    choice.last.click()
    confirm("Ops", alternate)
    expect(page.get_by_text("Model option update failed", exact=True)).to_have_count(0)
    select("Coder")
    confirm("Coder", primary)
    select("Ops")
    page.reload(wait_until="domcontentloaded")
    confirm("Ops", alternate)
    select("Coder")
    confirm("Coder", primary)
    if page.request.get(origin + "/v1/models").json().get("active") != primary:
        raise RuntimeError("An individual model pick changed the global default")
    print("Verified per-chat model routing before and after reload.", flush=True)


def verify_stream(page, scenario, db, editor, projects, evidence):
    from playwright.sync_api import expect

    def select(label):
        page.locator(".portal-session-open:visible").filter(
            has_text=label + " session"
        ).first.click()
        expect(editor).to_have_attribute("aria-label", f"Message {label}")
        expect(
            page.get_by_role("button", name=projects[label], exact=True).last
        ).to_be_visible()

    offsets = {}
    for label in ["Coder", "Ops", "Coder", "Ops", "Coder"]:
        select(label)
        expect(editor).to_have_text(f"{label} unsent draft 👋 end")
        editor.focus()
        if label not in offsets:
            editor.press("ArrowLeft")
            editor.press("ArrowLeft")
            offsets[label] = editor.evaluate("() => getSelection().anchorOffset")
        elif editor.evaluate("() => getSelection().anchorOffset") != offsets[label]:
            raise RuntimeError(f"Lost {label}'s caret on switch")

    page.get_by_role("button", name="Add files or links", exact=True).first.click()
    with page.expect_file_chooser() as selected:
        page.get_by_text("Files and photos", exact=True).first.click()
    selected.value.set_files(
        {
            "name": "notes.txt",
            "mimeType": "text/plain",
            "buffer": f"attachment-{scenario.nonce}".encode(),
        }
    )
    chip = page.get_by_text("notes.txt", exact=True).first
    expect(chip).to_be_visible()
    select("Ops")
    expect(chip).not_to_be_visible()
    select("Coder")
    expect(chip).to_be_visible()
    scenario.waiting = True
    editor.fill("Read selected.txt and show a report.")
    editor.press("Enter")
    first = f"First {scenario.nonce}"
    last = f"Final {scenario.nonce}"
    page.get_by_text(first, exact=True).first.wait_for(timeout=18000)
    view = page.locator('[data-slot="aui_thread-viewport"]:visible').first
    expect(
        view.get_by_text("Paragraph 52 with sample text.", exact=True)
    ).to_be_visible()
    page.wait_for_function("""() => [...document.querySelectorAll('[data-slot=aui_thread-viewport]')]
        .some(v => v.clientHeight && v.scrollTop > 600 && v.scrollHeight-v.clientHeight-v.scrollTop < 10)""")
    view.hover()
    page.mouse.wheel(0, -600)
    page.wait_for_function("""() => [...document.querySelectorAll('[data-slot=aui_thread-viewport]')]
        .some(v => v.clientHeight && v.scrollHeight-v.clientHeight-v.scrollTop > 300)""")
    prior = view.evaluate("v => v.scrollTop")
    sample = view.get_by_text("Paragraph 34 with sample text.", exact=True)
    sample.select_text()
    if page.evaluate("getSelection().toString()") != sample.inner_text():
        raise RuntimeError("Streaming text did not remain selectable")
    page.evaluate("getSelection().removeAllRanges()")
    select("Ops")
    expect(editor).to_have_text("Ops unsent draft 👋 end")
    expect(page.get_by_text(first, exact=True).first).not_to_be_visible()
    scenario.release.set()
    select("Coder")
    expect(page.get_by_text(last, exact=True)).to_have_count(1, timeout=15000)
    expect(view.locator("table")).to_contain_text("42")
    current = view.evaluate("v => v.scrollTop")
    if abs(current - prior) > 60:
        if evidence:
            page.screenshot(path=str(evidence / "scroll.png"))
        raise RuntimeError(
            f"The background turn lost its saved scroll position ({prior} → {current})"
        )
    if evidence:
        page.screenshot(path=str(evidence / "return.png"))
    page.get_by_role("button", name=re.compile("^Scroll to bottom")).first.click()
    expect(page.get_by_text(last, exact=True)).to_be_in_viewport()
    for attempt in range(2):
        if attempt:
            page.reload(wait_until="domcontentloaded")
        expect(page.get_by_text(last, exact=True)).to_have_count(1, timeout=15000)
        expect(page.get_by_text(first, exact=True)).to_have_count(1)
        expect(view.locator("pre").filter(has_text="print(42)").first).to_be_visible()
        expect(view.locator("table")).to_contain_text("42")
        expect(view.get_by_role("link", name="Reference")).to_have_attribute(
            "href", "https://example.org/test-fixture"
        )
        expect(view.get_by_text("selected.txt", exact=True).first).to_be_visible()
        expect(view.locator("img:visible").first).to_have_js_property("naturalWidth", 1)
    if (
        not scenario.file_verified
        or not scenario.read_verified
        or db.execute(
            "SELECT count(*) FROM messages WHERE role='assistant' AND content LIKE ?",
            ("%" + last + "%",),
        ).fetchone()
        != (1,)
    ):
        raise RuntimeError("No tool result or duplicate durable answer")
    if evidence:
        page.screenshot(path=str(evidence / "rich-chat.png"))
    page.get_by_role("button", name="Copy code", exact=True).first.click()
    page.wait_for_function("() => window.copiedCode?.trim() === 'print(42)'")
    session = db.execute(
        "SELECT session_id FROM messages WHERE role='assistant' AND content LIKE ?",
        ("%" + last + "%",),
    ).fetchone()[0]
    select("Ops")
    page.locator(".ja-awake-rail button:visible").first.click()
    dialog = page.get_by_role("dialog", name="Sands of Time")
    dialog.get_by_role("button", name="Activity", exact=True).click()
    dialog.locator(f'a[href="#/{session}?profile=default"]').first.click()
    expect(dialog).not_to_be_visible()
    expect(editor).to_have_attribute("aria-label", "Message Coder")
    expect(page.get_by_text(last, exact=True).first).to_be_visible()
    print(
        "Passed project switches, disabled bot, tool read, drafts, caret, stream and formatted reply.",
        flush=True,
    )
