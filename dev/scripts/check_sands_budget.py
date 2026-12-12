"""Measure the real Sands canvas and chat adapter using a disposable model-free Gateway.

Run with the desktop dependencies available, Bun and Playwright Chromium. CPU is
reported for processes owned by this headless browser. GPU-process CPU time is
not GPU utilization. Chat timing covers submit to completion with a fixed executor.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from uuid import UUID

from aiohttp.test_utils import TestServer
from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[2]
for package in (ROOT / "packages").glob("jaeger-*/src"):
    sys.path.insert(0, str(package))

CAPS = {
    "off": 0,
    "visible": 8,
    "busy": 15,
    "low-power": 4,
    "mac-low-power": 4,
    "mac-occluded": 0,
    "hidden": 0,
    "reduced-motion": 0,
    "static": 0,
}


async def process_stats(browser, session):
    processes = (await browser.send("SystemInfo.getProcessInfo"))["processInfo"]
    metrics = (await session.send("Performance.getMetrics"))["metrics"]
    return {
        "cpu": sum(
            row["cpuTime"] for row in processes if row["type"].lower() == "renderer"
        ),
        "gpu_process": sum(
            row["cpuTime"] for row in processes if row["type"].lower() == "gpu"
        ),
        "heap": next(
            row["value"] for row in metrics if row["name"] == "JSHeapUsedSize"
        ),
    }


async def sample(page, browser, session, mode, seconds, folder):
    await page.emulate_media(
        reduced_motion="reduce" if mode == "reduced-motion" else "no-preference"
    )
    await page.evaluate("mode => window.showScene(mode)", mode)
    # Wait for React, the media query and IntersectionObserver to settle.
    await asyncio.sleep(0.35)
    frames = await page.evaluate("window.framesDrawn()")
    before = await process_stats(browser, session)
    start = time.monotonic()
    await asyncio.sleep(seconds)
    elapsed = time.monotonic() - start
    after = await process_stats(browser, session)
    count = await page.evaluate("window.framesDrawn()") - frames
    cap = CAPS[mode]
    if (count == 0) != (cap == 0):
        raise RuntimeError(f"Unexpected frame count {count} for {mode}")
    if count > elapsed * cap + 1:
        raise RuntimeError(f"Over budget in {mode}: {count} frames in {elapsed}s")
    latencies = [
        await page.evaluate("cwd => window.sceneTurn(cwd)", str(folder))
        for _ in range(5)
    ]
    return {
        "mode": mode,
        "frames": count,
        "fps": round(count / elapsed, 2),
        "renderer_cpu_pct_one_core": round(
            (after["cpu"] - before["cpu"]) / elapsed * 100, 2
        ),
        "gpu_process_cpu_pct_one_core": round(
            (after["gpu_process"] - before["gpu_process"]) / elapsed * 100, 2
        ),
        "js_heap_mib": round(after["heap"] / 2**20, 2),
        "fixture_chat_median_ms": round(statistics.median(latencies), 2),
    }


async def exercise(folder: Path, bundle: Path, duration: float):
    from jaeger_gateway import (
        GatewayStore,
        RunCoordinator,
        SessionEventHub,
        create_gateway_app,
    )
    from jaeger_gateway.tool_workspace import ToolWorkspace

    calls = []

    def executor(sid, prompt, generation, events):
        calls.append(str(UUID(prompt)))
        return {"ok": True, "content": prompt, "verdict": "complete"}

    store, hub = GatewayStore(folder / "db"), SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=executor)
    try:
        app = create_gateway_app(
            store=store,
            coordinator=coordinator,
            hub=hub,
            tool_workspace=ToolWorkspace(folder),
        )
        async with TestServer(app) as server, async_playwright() as driver:
            browser = await driver.chromium.launch(headless=True)
            try:
                page = await browser.new_page()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                await page.goto(str(server.make_url("/health")))
                await page.add_script_tag(path=str(bundle))
                browser_session = await browser.new_browser_cdp_session()
                session = await page.context.new_cdp_session(page)
                await session.send("Performance.enable")
                await page.evaluate("cwd => window.sceneTurn(cwd)", str(folder))
                for mode in CAPS:
                    data = await sample(
                        page, browser_session, session, mode, duration, folder
                    )
                    print(json.dumps(data), flush=True)
                if (
                    errors
                    or len(calls) != 1 + 5 * len(CAPS)
                    or len(set(calls)) != len(calls)
                ):
                    raise RuntimeError(
                        f"Unexpected executions or errors: {len(calls)}, {errors}"
                    )
                print(
                    json.dumps({"explicit_fixture_turns": len(calls), "model_calls": 0})
                )
            finally:
                await browser.close()
    finally:
        coordinator.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=3)
    args = parser.parse_args()
    if not 1 <= args.seconds <= 60:
        parser.error("--seconds must be between 1 and 60")
    with tempfile.TemporaryDirectory(prefix="jaeger-sands-") as temporary:
        folder = Path(temporary).resolve()
        os.environ["JAEGER_HOME"] = str(folder / "state")
        entry = ROOT / "frontend/web/apps/desktop/src/test/sands-budget.fixture.tsx"
        bundle = folder / "sands.js"
        subprocess.run(
            [
                "bun",
                "build",
                "--target=browser",
                "--minify",
                str(entry),
                "--outfile",
                str(bundle),
            ],
            cwd=ROOT,
            check=True,
            timeout=30,
            stdout=sys.stderr,
        )
        asyncio.run(
            asyncio.wait_for(
                exercise(folder, bundle, args.seconds),
                timeout=60 + len(CAPS) * args.seconds,
            )
        )


if __name__ == "__main__":
    main()
