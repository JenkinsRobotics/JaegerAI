import { test, expect } from "@playwright/test";

test.afterEach(async ({ page }) => {
  await page.unrouteAll({ behavior: "wait" });
});

const task = {
  id: "interrupted1",
  task: "Prepare release report",
  status: "interrupted",
  kind: "primary",
  result: "Interrupted",
  session: "robot",
  goal_id: "",
  parent_task: "",
  created: 1,
  updated: 2,
};

test("recovery requires review of uncertain effects and prevents a second continuation", async ({
  page,
}) => {
  await page.route("**/api/workspace/work", async (route) => {
    const response = await route.fetch();
    const work = await response.json();
    await route.fulfill({ json: { ...work, tasks: [task] } });
  });
  let continued = false,
    submitted: unknown;
  await page.route("**/api/work/recovery", (route) =>
    route.fulfill({
      json: {
        can_continue: !continued,
        uncertain: [{ id: "call", name: "send_message" }],
        message_count: 4,
        updated: 1,
        continued_by: continued ? "next" : "",
      },
    }),
  );
  await page.route("**/api/work/recovery/continue", (route) => {
    continued = true;
    submitted = route.request().postDataJSON();
    return route.fulfill({ json: { ok: true, request_id: "next" } });
  });
  await page.goto("/#tasks");
  await page
    .locator(".work-task summary")
    .filter({ hasText: task.task })
    .click();
  await page
    .getByRole("button", { name: "Review recovery", exact: true })
    .click();
  await expect(
    page.getByRole("button", { name: "Continue from checkpoint" }),
  ).toBeDisabled();
  await page
    .getByLabel("Recovery review")
    .fill(
      "Checked the remote chat: the message was delivered. Continue with the remaining files.",
    );
  await page.getByRole("button", { name: "Continue from checkpoint" }).click();
  expect(submitted).toMatchObject({ id: task.id });
  await expect(page.getByText("Already continued as next.")).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Continue from checkpoint" }),
  ).toHaveCount(0);
});

for (const width of [1440, 430])
  test(`worker deliverables can be reviewed and published at ${width}px`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 950 });
    await page.route("**/api/workspace/work", async (route) => {
      const response = await route.fetch();
      const work = await response.json();
      await route.fulfill({
        json: {
          ...work,
          tasks: [
            { ...task, id: "worker1", kind: "helper", status: "completed" },
          ],
        },
      });
    });
    let published = false,
      submitted: unknown;
    await page.route("**/api/work/helper/review", (route) =>
      route.fulfill({
        json: {
          files: [
            {
              path: "report.json",
              kind: "created",
              validation: "Syntax valid",
              diff: '+{"ok":true}',
            },
          ],
          published,
          review_token: "review-hash",
          boundary: "Private workspace; syntax checks only.",
        },
      }),
    );
    await page.route("**/api/work/helper/publish", (route) => {
      published = true;
      submitted = route.request().postDataJSON();
      return route.fulfill({ json: { ok: true } });
    });
    await page.goto("/#subagents");
    await page.getByLabel("Filter sub-agents").selectOption("all");
    await page
      .locator(".work-task summary")
      .filter({ hasText: task.task })
      .click();
    await page.getByRole("button", { name: "Review deliverables" }).click();
    await page.getByText("report.json · created · Syntax valid").click();
    await expect(
      page.locator("pre").filter({ hasText: '{"ok":true}' }),
    ).toBeVisible();
    await page
      .getByRole("button", { name: "Approve and publish separate copy" })
      .click();
    expect(submitted).toEqual({ id: "worker1", review_token: "review-hash" });
    await expect(
      page.getByRole("button", { name: "Published to workspace" }),
    ).toBeDisabled();
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBe(true);
  });
