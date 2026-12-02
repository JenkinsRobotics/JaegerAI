import { test, expect } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

test("real tool evidence renders commands, created and edited files, failures and filters", async ({
  page,
}) => {
  const folder = mkdtempSync(join(tmpdir(), "jaeger-activity-ui-"));
  const trace = join(folder, "evidence.json");
  try {
    execFileSync(
      process.env.AGENT_PYTHON || "python3",
      ["tests/activity_fixture.py", trace],
      {
        cwd: resolve(".."),
        env: {
          ...process.env,
          PYTHONPATH: resolve(".."),
          JAEGER_AGENT_NO_SKILLS: "1",
        },
      },
    );
    const activity = JSON.parse(readFileSync(trace, "utf8"));
    await page.route("**/api/conversation", async (route) => {
      const response = await route.fetch();
      await route.fulfill({
        response,
        json: { ...(await response.json()), activity },
      });
    });
    await page.addInitScript(() => {
      localStorage.setItem("agent-avatar-visible", "0");
      localStorage.setItem("agent-activity-visible", "1");
    });
    const errors: string[] = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.goto("/#chat");
    const panel = page.getByLabel("Agent activity");
    await expect(panel).toContainText("5 tool calls");
    for (const row of await panel.locator(".activity-tool > summary").all())
      await row.click();
    await expect(
      panel.getByText("Created file · workspace/episode.md", { exact: true }),
    ).toBeVisible();
    await expect(
      panel.getByText("Edited file · workspace/episode.md", { exact: true }),
    ).toBeVisible();
    await expect(panel.locator(".activity-diff").last()).toContainText(
      "-Opening scene",
    );
    await expect(panel.locator(".activity-diff").last()).toContainText(
      "+Opening scene — lights on",
    );
    await expect(
      panel.getByText("Outline check complete", { exact: true }),
    ).toBeVisible();
    await expect(
      panel.getByText("Missing optional sound effect", { exact: true }),
    ).toBeVisible();
    await expect(
      panel.locator('.activity-tool[data-status="failed"]'),
    ).toHaveCount(2);
    await page.locator(".activity-tree").evaluate((el) => {
      el.scrollTop = 0;
    });
    await page.screenshot({ path: "/tmp/jaeger-activity-1440.png" });
    await page.getByLabel("Activity filter").selectOption("Files");
    await expect(panel.locator(".activity-tool")).toHaveCount(3);
    await page.getByLabel("Activity filter").selectOption("Commands");
    await expect(panel.locator(".activity-tool")).toHaveCount(2);
    await page.getByLabel("Search activity").fill("optional sound");
    await expect(panel.locator(".activity-tool")).toHaveCount(1);
    await page.getByLabel("Search activity").fill("");
    await page.getByLabel("Activity filter").selectOption("All");
    for (const width of [700, 390]) {
      await page.setViewportSize({ width, height: 1000 });
      await expect
        .poll(() =>
          page.evaluate(
            () => document.documentElement.scrollWidth <= innerWidth,
          ),
        )
        .toBe(true);
    }
    await page.reload();
    await expect(panel).toContainText("5 tool calls");
    expect(errors).toEqual([]);
  } finally {
    rmSync(folder, { recursive: true, force: true });
  }
});
