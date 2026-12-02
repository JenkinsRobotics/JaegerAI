import { test, expect } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const headers = { "X-Jaeger-Request": "1" };

test("chat activity is optional, persisted and shares real tool receipts with the inspector", async ({
  page,
}) => {
  const folder = mkdtempSync(join(tmpdir(), "jaeger-inline-"));
  try {
    const trace = join(folder, "trace.json");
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
        json: {
          ...(await response.json()),
          activity,
          history: [
            {
              id: 1,
              request_id: "activity-review",
              user: "Prepare the episode outline and check it",
              answer: "Ready for review.",
              outcome: "completed",
            },
          ],
        },
      });
    });
    await page.addInitScript(() => {
      localStorage.setItem("agent-avatar-visible", "0");
      localStorage.setItem("agent-activity-visible", "1");
    });
    await page.goto("/#preferences");
    const toggle = page.getByRole("switch", {
      name: "Show tool activity in chat",
      exact: true,
    });
    await toggle.check();
    await page
      .getByRole("button", { name: "Save & apply", exact: true })
      .click();
    await expect(page.getByRole("status")).toBeVisible();
    await page.goto("/#chat");
    const inline = page.locator(".inline-activity");
    await expect(inline).toContainText("5 tool calls");
    await inline.locator(":scope > summary").click();
    await inline.locator(".activity-tool > summary").first().click();
    await expect(inline).toContainText("workspace/episode.md");
    await expect(page.getByLabel("Agent activity")).toContainText(
      "5 tool calls",
    );
    await page.reload();
    await expect(inline).toHaveCount(1);
    await page.goto("/#preferences");
    await expect(toggle).toBeChecked();
    await toggle.uncheck();
    await page
      .getByRole("button", { name: "Save & apply", exact: true })
      .click();
    await expect(page.getByRole("status")).toBeVisible();
    await page.goto("/#chat");
    await expect(inline).toHaveCount(0);
    await expect(page.getByLabel("Agent activity")).toContainText(
      "5 tool calls",
    );
  } finally {
    rmSync(folder, { recursive: true, force: true });
  }
});

test("shared work filters preserve source controls and explicit automatic pickup", async ({
  page,
  request,
}) => {
  const post = async (path: string, data: object) => {
    const response = await request.post(path, { headers, data });
    expect(response.ok()).toBe(true);
    return response.json();
  };
  await post("/api/workspace/goals", {
    title: "Unified review goal",
    status: "active",
  });
  const card = await post("/api/work/cards/save", {
    title: "Unified board card",
  });
  await post("/api/work/proposals", {
    action: "add",
    title: "Unified Deep Think proposal",
  });
  await post("/api/schedules/save", {
    name: "Unified skill review",
    prompt: "Review installed skills",
    cron: "0 9 * * 1",
  });
  await page.goto("/#board");
  await expect(
    page.locator(".board-tile").filter({ hasText: "Unified review goal" }),
  ).toBeVisible();
  await page.getByLabel("Work type", { exact: true }).selectOption("deepthink");
  await expect(
    page
      .locator(".board-tile")
      .filter({ hasText: "Unified Deep Think proposal" }),
  ).toBeVisible();
  await expect(
    page.locator(".board-tile").filter({ hasText: "Unified board card" }),
  ).toHaveCount(0);
  await page.getByLabel("Work type", { exact: true }).selectOption("scheduled");
  await page
    .locator(".board-tile")
    .filter({ hasText: "Unified skill review" })
    .click();
  await expect(
    page.getByRole("link", { name: "Open schedule controls" }),
  ).toBeVisible();
  await expect(page.getByLabel("Move card to")).toHaveCount(0);
  await page.getByLabel("Work type", { exact: true }).selectOption("board");
  await page
    .locator(".board-tile")
    .filter({ hasText: "Unified board card" })
    .click();
  await page.getByLabel("Allow automatic pickup when Next").click();
  await expect(
    page.getByLabel("Allow automatic pickup when Next"),
  ).toBeChecked();
  await page.reload();
  await page
    .locator(".board-tile")
    .filter({ hasText: "Unified board card" })
    .click();
  await expect(
    page.getByLabel("Allow automatic pickup when Next"),
  ).toBeChecked();
  const board = await (await request.get("/api/work/board")).json();
  expect(
    board.cards.find((c: { id: string }) => c.id === card.id).auto_run,
  ).toBe(true);
  expect(board.dispatch.ready_cards_enabled).toBe(false);
  await page.goto("/#scheduled");
  await page.getByRole("button", { name: "Skill review template" }).click();
  await expect(page.getByLabel("Cron expression")).toHaveValue("0 9 * * 1");
  await expect(page.getByLabel("Task instructions")).toHaveValue(
    /Review installed skills/,
  );
  await expect(
    page.getByRole("switch", { name: "Run scheduled tasks" }),
  ).not.toBeChecked();
});

for (const width of [1440, 700, 390])
  test(`OEE and unified board fit ${width}px`, async ({ page }) => {
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.setViewportSize({ width, height: 980 });
    await page.goto("/#efficiency");
    await expect(page.getByLabel("Agent current status")).toContainText(
      "Offline",
    );
    await expect(
      page.getByRole("heading", { name: "Agent OEE", exact: true, level: 2 }),
    ).toBeVisible();
    await expect(page.locator(".oee-scores")).toContainText("productive");
    await page.getByLabel("OEE time window").selectOption("168");
    await expect(page.getByRole("alert")).toHaveCount(0);
    await expect
      .poll(() =>
        page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
      )
      .toBe(true);
    await page.screenshot({
      path: `/tmp/jaeger-oee-${width}.png`,
      fullPage: true,
    });
    await page.goto("/#board");
    await expect(page.getByLabel("Agent current status")).toContainText(
      "Offline",
    );
    await expect(page.getByLabel("Work type", { exact: true })).toBeVisible();
    await expect
      .poll(() =>
        page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
      )
      .toBe(true);
    expect(errors).toEqual([]);
  });
