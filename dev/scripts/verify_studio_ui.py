"""Run against an external Nexus dist with Playwright and a new temporary HOME."""

import asyncio
import json
import os
from pathlib import Path
import re
import tempfile
import time

from aiohttp.test_utils import TestServer
from playwright.async_api import async_playwright


async def verify(root):
    from jaeger_gateway import GatewayAuthPolicy, ModularGatewayRuntime
    from jaeger_gateway.workspace_extensions import scaffold_extension
    from jaeger_tools.registry import bind_tool_session

    dist = Path(os.environ["JAEGER_WEBUI_DIR"])
    assert (dist / "index.html").exists()
    rt = ModularGatewayRuntime(
        state_dir=root / "state", workspace=root, static_ui_dir=dist
    )
    try:
        runtime = rt.plugin_runtime
        source = (
            Path(__file__).resolve().parents[2] / "examples/studios/reading_time.py"
        )
        scaffold_extension(
            runtime,
            plugin_id="script-timer",
            name="Script timer",
            description="Time narration",
            entry_source=source.read_text(),
            tools=["reading_time"],
        )
        assert runtime.set_enabled("script-timer", True)["loaded"]
        runtime.install("avatar-production")
        assert runtime.set_enabled("avatar-production", True)["loaded"]
        sid = rt.store.main_chat_session()["session_id"]
        with bind_tool_session(sid):
            call = rt.tools.execute(
                "extension_call",
                {
                    "plugin_id": "script-timer",
                    "tool_name": "reading_time",
                    "arguments_json": json.dumps({"script": "Timing test"}),
                },
            )
            assert call.ok
        auth = GatewayAuthPolicy(tokens={"test-only": "owner:loopback"})
        async with (
            TestServer(rt.build_app(serve_ui=True, auth=auth)) as server,
            async_playwright() as pw,
        ):
            browser = await pw.chromium.launch()
            page = await browser.new_page(
                viewport={"width": 1440, "height": 920},
                extra_http_headers={"Authorization": "Bearer test-only"},
                color_scheme="dark",
                reduced_motion="reduce",
            )
            page.set_default_timeout(10000)
            problems = []
            page.on("pageerror", lambda e: problems.append(str(e)))
            page.on(
                "console",
                lambda m: problems.append(m.text) if m.type == "error" else None,
            )
            await page.route(
                re.compile(r"^https?://(?!127[.]0[.]0[.]1:)"),
                lambda route: route.abort(),
            )
            await page.goto(str(server.make_url("/")) + "#/chat")
            await (
                page.get_by_text("Jaeger", exact=True).filter(visible=True).last.click()
            )
            card = page.locator(".studio-card")
            await card.get_by_text("Open in Work").click()
            editor = page.locator(".studio-page:visible")
            script = editor.locator("textarea[name=script]")
            assert await script.input_value() == "Timing test"
            await page.get_by_label("Pin to sidebar", exact=True).first.click()
            await script.fill("New version")
            await editor.locator(".studio-primary").click()
            await editor.get_by_label("Version", exact=True).wait_for()
            await script.fill("Keep this draft")

            def nav(label):
                return page.locator(f'#jaeger-navigation button[aria-label="{label}"]')

            await nav("Library").click()
            await (
                page.locator(".jg-work-sections").get_by_text("Studio outputs").click()
            )
            await editor.locator("article").first.wait_for()
            assert await editor.locator("article").count() == 2
            await nav("Work").click()
            assert await script.input_value() == "Keep this draft"
            await editor.get_by_text("Open chat", exact=True).click()
            await card.wait_for()

            def stream(session, prompt, generation, hub, *args):
                parts = [
                    "# Draft\n\n",
                    "- one\n- two\n\n",
                    "```python\nprint(1)\n```\n\n",
                    "| Item | Count |\n|---|---|\n| A | 1 |\n\n",
                    "[Example](https://example.org)\n\n",
                ] + [f"part{i:02d} " for i in range(60)]
                for part in parts:
                    hub.publish(
                        session, "text.delta", {"delta": part}, generation=generation
                    )
                    time.sleep(0.045)
                return {"verdict": "complete", "content": "".join(parts)}

            rt.coordinator._executor = stream
            _, future = rt.coordinator.submit(sid, "Stream a fixture")
            transcript = page.locator(".nx-chat-transcript:visible").first
            await transcript.get_by_text("part00", exact=False).first.wait_for()
            for _ in range(3):
                await nav("Work").click()
                assert await script.input_value() == "Keep this draft"
                await nav("Chats").click()
            await asyncio.wrap_future(future)
            await transcript.get_by_text("part59", exact=False).first.wait_for()
            text = await transcript.inner_text()
            assert all(text.count(f"part{i:02d}") == 1 for i in range(60)), text[-500:]
            print(
                "Passed agent handoff, revisions, Library, streaming and draft retention"
            )
            await nav("Work").click()
            await editor.get_by_text("Studios", exact=True).click()
            await (
                editor.locator(".studio-tile")
                .filter(has_text="Avatar Production Studio")
                .click()
            )
            await script.fill("Keep this narration")
            for width, height in [
                (390, 844),
                (768, 1024),
                (900, 860),
                (1024, 768),
                (1440, 920),
                (375, 667),
                (667, 375),
                (402, 874),
                (874, 402),
                (440, 956),
                (956, 440),
                (380, 840),
                (760, 840),
                (840, 760),
                (320, 834),
                (744, 1133),
                (1133, 744),
                (500, 834),
                (920, 780),
                (1376, 1032),
                (1512, 982),
                (2560, 1440),
            ]:
                await page.set_viewport_size({"width": width, "height": height})
                await page.evaluate(
                    "new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true))))"
                )
                assert await page.evaluate(
                    "document.documentElement.scrollWidth<=innerWidth+2"
                )
                assert await script.input_value() == "Keep this narration"
            await editor.get_by_text("Studios", exact=True).click()
            await editor.get_by_text("Browse plugins").click()
            line = (
                page.locator(".ns-line:visible").filter(has_text="Script timer").first
            )
            await line.get_by_text("Disable", exact=True).click()
            await nav("Timing test").wait_for(state="detached")
            assert "script-timer" not in runtime._loaded
            await line.get_by_text("Enable", exact=True).click()
            await line.get_by_label("Open Script timer in Work").click()
            await script.wait_for()
            assert not problems, problems
            print(
                "Passed 22 viewport sizes, disable, pin removal, re-enable, settings launch"
            )
            await browser.close()
    finally:
        rt.close()


if __name__ == "__main__":
    os.environ.update(
        JAEGER_DISABLE_ALL_OPTIONAL_WORKERS="1",
        JAEGER_DISABLE_INTEGRATIONS="1",
        HF_HUB_OFFLINE="1",
    )
    with tempfile.TemporaryDirectory() as folder:
        asyncio.run(verify(Path(folder)))
