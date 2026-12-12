"""Drive genuine worker loops through the installed workbench with a scripted provider."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import check_macos_workbench as smoke


class Delegation:
    """Hold both child model replies so the UI can interrupt each deterministically."""

    def __init__(self, nonce: str):
        self.nonce = nonce
        self.roles = ("coder", "ops")
        self.started = {role: threading.Event() for role in self.roles}
        self.release = {role: threading.Event() for role in self.roles}
        self.corrected = threading.Event()
        self.steering = "Review the release note " + nonce
        self.sent = False
        self.calls = []
        self.errors = []

    def reply(self, handler, request):
        messages = request["messages"]
        systems = "\n".join(m["content"] for m in messages if m["role"] == "system")
        role = next((r for r in self.roles if "sub_" + r + "_" in systems), "lead")
        self.calls.append(role)
        result = {"role": "assistant", "content": ""}
        if role == "lead":
            if self.sent:
                result["content"] = "Lead ready " + self.nonce
            else:
                self.sent = True
                result["tool_calls"] = [
                    {
                        "function": {
                            "name": "delegate_task",
                            "arguments": {
                                "task": f"Review the {r} note {self.nonce}. Only read worker.txt.",
                                "role": r,
                                "read_only": True,
                                "wait": False,
                            },
                        }
                    }
                    for r in self.roles
                ]
        elif any(self.steering in str(row.get("content")) for row in messages):
            if role != "coder":
                self.errors.append("Correction reached the wrong worker")
            self.corrected.set()
            result["content"] = "Corrected review " + self.nonce
        elif "worker-evidence-" + self.nonce not in str(messages):
            result["tool_calls"] = [
                {"function": {"name": "read_file", "arguments": {"path": "worker.txt"}}}
            ]
        else:
            self.started[role].set()
            if not self.release[role].wait(45):
                self.errors.append("Worker timed out")
            result["content"] = "Obsolete result " + self.nonce

        handler.send_response(200)
        handler.send_header("Content-Type", "application/x-ndjson")
        handler.end_headers()
        data = {
            "model": request["model"],
            "message": result,
            "done": True,
            "done_reason": "stop",
            "eval_count": 5,
            "prompt_eval_count": 20,
        }
        try:
            handler.wfile.write((json.dumps(data) + "\n").encode())
        except (BrokenPipeError, ConnectionResetError):
            if role == "lead":
                raise


def verify_specialist_model(page, port, provider, primary, cloud, evidence):
    """Set and clear an advertised cloud tag before any worker starts."""
    from playwright.sync_api import expect

    initial = list(provider.requests)
    for before, after in (("", cloud), (cloud, "")):
        page.locator(".ja-awake-rail button:visible").first.click()
        dialog = page.get_by_role("dialog", name="Sands of Time")
        dialog.get_by_role("button", name="Activity", exact=True).click()
        dialog.get_by_text("Specialist models", exact=True).click(timeout=5000)
        dialog.get_by_label("Specialist", exact=True).select_option("coder")
        picker = dialog.get_by_label("Worker model", exact=True)
        expect(picker).to_have_value(before)
        picker.select_option(after)
        if after:
            expect(
                dialog.get_by_text("This worker can send task context", exact=False)
            ).to_be_visible()
            if evidence:
                dialog.screenshot(path=str(evidence / "specialist-model.png"))
        dialog.get_by_role("button", name="Save specialist model").click()
        expect(dialog.get_by_text("Model saved for Coder", exact=False)).to_be_visible()
        bots = json.loads(smoke.get(port, "/v1/bots"))["bots"]
        overrides = {bot["bot_id"]: bot["model_override"] for bot in bots}
        if overrides.pop("coder") != after or any(overrides.values()):
            raise RuntimeError("Specialist model change affected another worker")
        catalog = json.loads(smoke.get(port, "/v1/models"))
        if catalog["active"] != primary or catalog["routing"]["primary"] != primary:
            raise RuntimeError("Specialist model change altered the lead")
        page.get_by_role("button", name="Close Awake").click()
        page.reload(wait_until="domcontentloaded")
        page.get_by_text(provider.nonce, exact=True).first.wait_for(timeout=15000)
    if provider.requests != initial:
        raise RuntimeError("Changing a model triggered unexpected inference")
    print(
        "Passed specialist override, reload and inheritance with unchanged lead.",
        flush=True,
    )


def verify_workers(page, port, model, env, evidence):
    from playwright.sync_api import expect

    scene = Delegation(model.nonce)
    model.scenario = scene
    (Path(env["JAEGER_WORKSPACE"]) / "worker.txt").write_text(
        "worker-evidence-" + model.nonce
    )
    page.set_viewport_size({"width": 1380, "height": 900})
    page.set_default_timeout(15000)
    page.on("pageerror", lambda error: scene.errors.append(str(error)[:160]))
    edit = page.locator("[role=textbox][contenteditable=true]:visible").first
    url = "/v1/autonomy/subagents?view=workbench"

    def workers():
        return json.loads(smoke.get(port, url))["subagents"]

    try:
        edit.fill(
            "Delegate this work plan to Coder and Ops in parallel. Have both review worker.txt and report back."
        )
        edit.press("Enter")
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not all(
            e.is_set() for e in scene.started.values()
        ):
            page.wait_for_timeout(100)
        if not all(e.is_set() for e in scene.started.values()):
            raise RuntimeError(
                "Both worker loops must reach the provider with file evidence"
            )
        expect(
            page.get_by_text("Lead ready " + model.nonce, exact=True).first
        ).to_be_visible()
        edit.fill("Brainstorm a title while the reviews continue.")
        edit.press("Enter")
        expect(page.get_by_text("Lead ready " + model.nonce, exact=True)).to_have_count(
            2
        )
        page.locator(".ja-awake-rail button:visible").first.click()
        dialog = page.get_by_role("dialog", name="Sands of Time")
        dialog.get_by_role("button", name="Activity", exact=True).click()
        coder = dialog.get_by_role("article", name="coder")
        ops = dialog.get_by_role("article", name="ops")
        for row in (coder, ops):
            expect(row).to_contain_text("read_file")
            expect(row).to_contain_text("Read only")
        expect(dialog).to_contain_text("2 running")
        coder.get_by_role("textbox").fill(scene.steering)
        coder.get_by_role("button", name="Steer").click()
        expect(coder).to_contain_text("Waiting for the worker")
        if evidence:
            dialog.screenshot(path=str(evidence / "workers.png"))
        scene.release["coder"].set()
        expect(coder).to_contain_text("picked up")
        expect(ops).to_contain_text("running")
        ops.get_by_role("button", name="Stop").click()
        expect(ops).not_to_contain_text("running")
        scene.release["ops"].set()
        expect(ops).to_contain_text("cancelled")
        if json.loads(smoke.get(port, "/v1/desktop/menu"))["running"] != 0:
            raise RuntimeError("Stale worker count in menu")
        if {r["role"]: r["status"] for r in workers()} != {
            "coder": "completed",
            "ops": "cancelled",
        } or not scene.corrected.is_set():
            raise RuntimeError("Worker outcomes were not isolated")
        coder.get_by_text("Direct chat", exact=True).click()
        expect(dialog).not_to_be_visible()
        expect(edit).to_have_attribute("aria-label", "Message Coder")
        expect(
            page.get_by_text("Corrected review " + model.nonce, exact=True).first
        ).to_be_visible()
        expect(
            page.get_by_text("Obsolete result " + model.nonce, exact=True)
        ).to_have_count(0)
        if scene.errors:
            raise RuntimeError(scene.errors)
        print(
            "Passed two concurrent workers, lead chat, real file reads, correction, stop and direct chat.",
            flush=True,
        )
    except Exception:
        print(
            "Worker fixture calls",
            scene.calls,
            "activity",
            workers(),
            "UI",
            page.locator("body").inner_text()[-850:],
            flush=True,
        )
        raise
    finally:
        for event in scene.release.values():
            event.set()
        model.scenario = None
