"""Production workbench checks for keyboard access and recovery in an owned test home."""

from __future__ import annotations

import json
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path


def activate(page, dialog, name, *, key="Enter", backwards=False):
    """Do not use locator.press, which can focus a control skipped by Tab."""
    from playwright.sync_api import expect

    target = dialog.get_by_role("button", name=name, exact=True)
    expect(target).to_be_visible(timeout=15000)
    expect(target).to_be_enabled()
    # Sleep briefly disables the focused button and may move the Tab start
    # past it. A Custom panel has more controls than the default setup dialog.
    controls = dialog.locator(
        "button,input,select,textarea,a[href],summary,[tabindex],[contenteditable=true]"
    )
    for _ in range(min(128, controls.count() * 2 + 16)):
        if target.evaluate("button => button === document.activeElement"):
            expect(target).to_be_in_viewport()
            page.keyboard.press(key)
            return
        page.keyboard.press("Shift+Tab" if backwards else "Tab")
        if not dialog.evaluate(
            "node => node.contains(document.activeElement) || document.activeElement === document.body"
        ):
            raise RuntimeError(f"Focus escaped the dialog before reaching {name!r}")
    raise RuntimeError(f"{name!r} is not reachable by keyboard")


def settled_chat(database, turns):
    """Check terminal receipts and the persisted transcript, including duplicate checks."""
    deadline = time.monotonic() + 12
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        while True:
            rows = db.execute(
                "SELECT session_id, request_id, status, admitted_prompt, result_json "
                "FROM requests ORDER BY rowid"
            ).fetchall()
            if len(rows) == len(turns) and all(row[2] == "completed" for row in rows):
                break
            if len(rows) > len(turns) or time.monotonic() >= deadline:
                raise RuntimeError("Unexpected or unfinished request during recovery")
            time.sleep(0.05)
        session = rows[0][0]
        for (sid, _, _, prompt, raw), (question, reply) in zip(
            rows, turns, strict=True
        ):
            result = json.loads(raw)
            if (
                sid != session
                or prompt != question
                or result.get("verdict") != "complete"
                or result.get("content") != reply
            ):
                raise RuntimeError("Wrong session, request or verdict during recovery")
        transcript = db.execute(
            "SELECT role, content FROM messages WHERE session_id=? "
            "AND role IN ('user','assistant') ORDER BY id",
            (session,),
        ).fetchall()
        expected = [
            (role, message)
            for pair in turns
            for role, message in zip(("user", "assistant"), pair, strict=True)
        ]
        if transcript != expected:
            raise RuntimeError("Missing or duplicated persisted conversation")
        return [(row[0], row[1]) for row in rows]


@contextmanager
def recovery_check(page, env, provider, model, prompt):
    """Keep the workbench open across a real restart. No reload or second submit."""
    from playwright.sync_api import expect

    database = Path(env["JAEGER_STATE_DIR"]) / "modular_gateway.sqlite3"
    original = [(prompt, provider.nonce)]
    receipt = settled_chat(database, original)
    requests = provider.requests.copy()
    draft = "Confirm the follow-up review. Reply with its new confirmation code only."
    editor = page.get_by_role("textbox", name="Message Jaeger")
    editor.fill(draft)
    expect(editor).to_have_text(draft)
    send = page.get_by_role("button", name="Send", exact=True)
    expect(send).to_be_enabled()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)[:180]))

    def verify_disconnected():
        expect(send).to_be_disabled(timeout=15000)
        editor.press("Enter")
        expect(editor).to_have_text(draft)
        print("Offline Enter preserved the draft while Send was disabled.")

    yield verify_disconnected

    # The editor can accept typing before the chat is ready to submit.
    expect(send).to_be_visible(timeout=20000)
    expect(send).to_be_enabled(timeout=20000)
    editor.click(trial=True, timeout=20000)
    expect(editor).to_have_text(draft)
    expect(page.get_by_text(provider.nonce, exact=True)).to_be_visible()
    if settled_chat(database, original) != receipt or provider.requests != requests:
        raise RuntimeError("The first request changed or replayed during restart")
    provider.nonce = "FOLLOWUP-" + secrets.token_hex(6).upper()
    editor.press("Enter")
    expect(page.get_by_text(provider.nonce, exact=True)).to_be_visible(timeout=20000)
    turns = [*original, (draft, provider.nonce)]
    both = settled_chat(database, turns)
    if both[:1] != receipt or provider.requests != [*requests, model]:
        raise RuntimeError("Recovery must continue this chat exactly once on its model")
    page.reload(wait_until="domcontentloaded")
    for _, reply in turns:
        expect(page.get_by_text(reply, exact=True)).to_be_visible(timeout=15000)
    expect(editor).to_have_text("")
    if settled_chat(database, turns) != both or provider.requests != [*requests, model]:
        raise RuntimeError("Reload changed or replayed a recovered request")
    if errors:
        raise RuntimeError(f"Browser error during restart: {errors}")
    print(
        "Passed Gateway restart, draft, same-session follow-up and persisted replies."
    )
