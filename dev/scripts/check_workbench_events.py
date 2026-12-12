"""Run the current workbench adapter against an ephemeral canonical Gateway.

Requires Bun and Python Playwright with Chromium. A deterministic executor and
fresh SQLite store keep the browser proof independent of accounts and models.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path

from aiohttp.test_utils import TestServer
from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[2]
for package in (ROOT / "packages").glob("jaeger-*/src"):
    sys.path.insert(0, str(package))


class Fixture:
    def __init__(self, store):
        self.store = store
        self.barrier = threading.Barrier(4, timeout=8)
        self.calls = Counter()
        self.sessions = set()
        self.lock = threading.Lock()
        self.approvals = {}
        self.decisions = {}

    def resolve(self, approval_id, decision, session):
        key = (approval_id, session)
        self.decisions[key] = decision
        self.approvals[key].set()

    def run(self, sid, prompt, generation, hub):
        with self.lock:
            self.calls[prompt] += 1
            self.sessions.add(sid)

        def publish(name, **fields):
            hub.publish(sid, name, fields, generation=generation)

        if prompt == "interrupt":
            publish("text.delta", delta="Hold")
            job = self.store.create_scheduled_job(
                session_id=sid, prompt="fixture", due_at=time.time()
            )
            if self.store.claim_due_job()["job_id"] != job["job_id"]:
                raise RuntimeError("Wrong fixture job claimed")
            self.store.settle_scheduled_job(
                job["job_id"],
                status="done",
                result={"verdict": "complete", "content": "fixture-routine-receipt"},
                on_delivery=lambda row: hub.publish_scheduled_result(**row),
            )
            mailbox = self.coordinator.get_active_mailbox(sid)
            if mailbox is None or not mailbox.abort_event.wait(20):
                raise RuntimeError("Turn did not receive the requested interruption")
            # Simulate a late provider response after the owner has stopped the turn.
            return {"ok": True, "content": "Stale fixture success", "verdict": "complete"}
        if prompt in ("approved", "denied"):
            row = self.store.create_approval(
                sid, "fixture", "Approve the fixture?", execution_generation=generation
            )
            aid = row["approval_id"]
            key = (aid, sid)
            self.approvals[key] = threading.Event()
            publish(
                "approval.requested",
                approval_id=aid,
                tool_name="fixture",
                prompt="Approve the fixture?",
            )
            if not self.approvals[key].wait(15):
                raise RuntimeError("No fixture decision arrived")
            return {"ok": True, "content": self.decisions[key]}
        if not prompt.startswith("parallel-"):
            raise ValueError("Unexpected fixture prompt")
        publish("text.delta", delta=prompt + "/first")
        self.barrier.wait()
        publish("thinking.delta", delta="fixture-progress")
        publish("tool.started", tool="fixture", call_id=prompt)
        publish("tool.completed", tool="fixture", call_id=prompt, output=prompt)
        publish(
            "turn.recovery_wait",
            notice="Retrying fixture",
            cycle=1,
            total_cycles=2,
            wait_seconds=1,
        )
        publish("text.delta", delta="/done")
        return {"ok": True, "content": prompt + "/first/done"}

    def verify(self, result):
        from jaeger_gateway.contracts import GATEWAY_EVENTS, validate_event_payload

        names = set()
        for entry in result["wire"]:
            name = entry["event"]
            names.add(name)
            validate_event_payload(name, entry["payload"])
        if names != set(GATEWAY_EVENTS):
            raise RuntimeError(
                f"Unverified Gateway events: {set(GATEWAY_EVENTS) - names}"
            )
        required = [
            "interrupt",
            "approved",
            "denied",
            *(f"parallel-{index}" for index in range(4)),
        ]
        if self.calls != Counter(required):
            raise RuntimeError(f"Unexpected turn executions: {self.calls}")
        for i, session in enumerate(result["streams"]):
            expected = f"parallel-{i}/first/done"
            answers = [
                row["content"]
                for row in self.store.list_messages(session)
                if row["role"] == "assistant"
            ]
            if answers != [expected]:
                raise RuntimeError("Expected a single durable, session-scoped answer")
        interrupted = [
            (row["metadata"].get("verdict"), row["content"])
            for row in self.store.list_messages(result["hold"])
            if row["role"] == "assistant" and not row["metadata"].get("job_id")
        ]
        if interrupted != [("interrupted", "Aborted: Stopped by owner")]:
            raise RuntimeError("Interruption was not preserved in the journal")
        if sorted(result["approvals"].values()) != ["approved", "denied"]:
            raise RuntimeError("Expected both approval outcomes")
        for aid, expected in result["approvals"].items():
            if self.store.get_approval(aid)["status"] != expected:
                raise RuntimeError("Approval result was not persisted")
        print(
            json.dumps(
                {
                    "events": sorted(names),
                    "turns": sum(self.calls.values()),
                    "parallel_sessions": 4,
                    "approved": True,
                    "denied": True,
                    "interrupted": True,
                    "reconnected": True,
                    "routine_delivered": True,
                }
            )
        )


async def exercise(folder: Path, bundle: Path) -> None:
    from jaeger_gateway import (
        GatewayStore,
        RunCoordinator,
        SessionEventHub,
        create_gateway_app,
    )
    from jaeger_gateway.tool_workspace import ToolWorkspace

    store, hub = GatewayStore(folder / "state"), SessionEventHub()
    project = folder / "fixture"
    project.mkdir()
    fixture = Fixture(store)
    fixture.coordinator = RunCoordinator(store=store, hub=hub, executor=fixture.run)
    try:
        app = create_gateway_app(
            store=store,
            hub=hub,
            coordinator=fixture.coordinator,
            tool_workspace=ToolWorkspace(project),
            on_approval_resolved=fixture.resolve,
        )
        async with TestServer(app) as server, async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                await page.goto(str(server.make_url("/health")))
                await page.add_script_tag(path=str(bundle))
                result = await page.evaluate(
                    "path => window.exerciseWorkbench(path)", str(project)
                )
                if errors:
                    raise RuntimeError(f"Unhandled browser errors: {errors}")
                fixture.verify(result)
            finally:
                await browser.close()
    finally:
        fixture.barrier.abort()
        for sid in tuple(fixture.sessions):
            mailbox = fixture.coordinator.get_active_mailbox(sid)
            if mailbox is not None:
                mailbox.abort("Fixture closing")
        for key, signal in tuple(fixture.approvals.items()):
            fixture.decisions.setdefault(key, "denied")
            signal.set()
        fixture.coordinator.close()


def main() -> None:
    bun = shutil.which("bun")
    if not bun:
        raise RuntimeError("Install Bun before running the browser event check.")
    with tempfile.TemporaryDirectory(prefix="jaeger-workbench-events-") as temporary:
        folder = Path(temporary).resolve()
        os.environ["JAEGER_HOME"] = str(folder / "state")
        bundle = folder / "check.js"
        subprocess.run(
            [
                bun,
                "build",
                str(Path(__file__).with_suffix(".ts")),
                "--target",
                "browser",
                "--outfile",
                str(bundle),
            ],
            cwd=ROOT,
            check=True,
            timeout=30,
        )
        asyncio.run(asyncio.wait_for(exercise(folder, bundle), timeout=45))


if __name__ == "__main__":
    main()
