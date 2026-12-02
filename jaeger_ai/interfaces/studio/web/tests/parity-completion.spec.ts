import { test, expect } from "@playwright/test";

test("Deep Think preferences persist and plans remain separate from chat", async ({
  page,
  request,
}) => {
  const before = await (await request.get("/api/conversation")).json();
  await page.goto("/#proposals");
  await expect(
    page.getByRole("heading", { name: "Deep Think · Idle" }),
  ).toBeVisible();
  await page.getByLabel("Cooldown (minutes)", { exact: true }).fill("20");
  await page.getByLabel("Automatic runs per hour").fill("3");
  await page.getByText("Deep Think model", { exact: true }).click();
  await page.getByLabel("Model", { exact: true }).fill("review-model");
  await page.getByRole("button", { name: "Save Deep Think settings" }).click();
  await expect
    .poll(
      async () =>
        (await (await request.get("/api/work/deepthink")).json()).config.model,
    )
    .toBe("review-model");
  await page.reload();
  await expect(
    page.getByLabel("Cooldown (minutes)", { exact: true }),
  ).toHaveValue("20");
  expect(await (await request.get("/api/conversation")).json()).toEqual(before);
  await page.setViewportSize({ width: 700, height: 900 });
  await expect(page.locator(".nx-app")).toHaveCount(1);
  await expect
    .poll(() =>
      page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
    )
    .toBe(true);
  await page.screenshot({ path: "/tmp/jaeger-deepthink-narrow.png" });
});

test("instance backup can be downloaded, uploaded, reviewed and scheduled without changing the live instance", async ({
  page,
  request,
}) => {
  const before = await (await request.get("/api/state")).json();
  await page.goto("/#data-settings");
  await page
    .getByRole("button", { name: "Create instance backup", exact: true })
    .click();
  await expect(page.getByRole("status")).toContainText(
    "Instance backup created",
  );
  const list = await (await request.get("/api/backups")).json();
  const archive = await request.get(
    `/api/backups/download?id=${list.backups[0].id}`,
  );
  await page
    .getByLabel("Import backup")
    .setInputFiles({
      name: "instance.zip",
      mimeType: "application/zip",
      buffer: await archive.body(),
    });
  await expect(page.getByRole("status")).toContainText(
    "Backup uploaded and validated",
  );
  page.once("dialog", (d) => d.accept());
  await page.getByRole("button", { name: "Restore on next launch" }).click();
  await expect(
    page.getByRole("button", { name: "Cancel restore" }),
  ).toBeVisible();
  const after = await (await request.get("/api/state")).json();
  expect(after.session).toBe(before.session);
  expect(after.status).toBe(before.status);
  await page.getByRole("button", { name: "Cancel restore" }).click();
  await expect(page.getByRole("status")).toContainText(
    "Scheduled restore cancelled",
  );
  await page.setViewportSize({ width: 700, height: 900 });
  await expect
    .poll(() =>
      page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
    )
    .toBe(true);
  await page.screenshot({ path: "/tmp/jaeger-instance-backups.png" });
});

test("Home Assistant and fal appear in the existing integration browser with scoped configuration", async ({
  page,
}) => {
  await page.goto("/#integrations");
  await page
    .getByRole("searchbox", { name: "Search integrations" })
    .fill("Home Assistant");
  await page.getByRole("button", { name: /Add/ }).click();
  const details = page.getByRole("complementary", {
    name: "Integration details",
  });
  await expect(details.getByLabel("Home Assistant URL")).toHaveValue(
    "http://homeassistant.local:8123",
  );
  await details
    .getByLabel("Allowed entity IDs (comma-separated)")
    .fill("light.desk");
  await details
    .getByLabel("Allowed services (domain.service, comma-separated)")
    .fill("light.turn_on");
  await page
    .getByRole("button", { name: "Save connections", exact: true })
    .click();
  await expect(
    page.getByRole("button", { name: "Save connections", exact: true }),
  ).toBeDisabled();
  await page
    .getByRole("searchbox", { name: "Search integrations" })
    .fill("fal.ai");
  await page.getByRole("button", { name: /Add/ }).click();
  await expect(
    details.getByLabel("Allowed model endpoints (comma-separated)"),
  ).toHaveValue("fal-ai/flux/schnell");
  await expect(details).toContainText(
    "Submitting a generation uses your fal account balance",
  );
  await page
    .getByRole("button", { name: "Save connections", exact: true })
    .click();
  await expect(
    page.getByRole("button", { name: "Save connections", exact: true }),
  ).toBeDisabled();
});
