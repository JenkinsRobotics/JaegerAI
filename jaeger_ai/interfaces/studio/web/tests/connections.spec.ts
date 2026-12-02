import { test, expect } from "@playwright/test";
const headers = { "X-Jaeger-Request": "1" };
test("integration list and details persist edits without restarting the runtime", async ({
  page,
  request,
}) => {
  const before = await (await request.get("/api/state")).json();
  await page.goto("/#config-integrations");
  for (const name of [
    "Discord",
    "Slack",
    "Aether Studio & Aether-CAD",
    "Minecraft / Mindcraft",
    "REA",
  ])
    await expect(
      page
        .getByRole("table", { name: "Integrations", exact: true })
        .getByText(name, { exact: true }),
    ).toBeVisible();
  await page.getByRole("button", { name: "Add Discord", exact: true }).click();
  const card = page.locator("section.card").filter({
    has: page.getByRole("heading", { name: "discord", exact: true }),
  });
  await expect(
    card.getByRole("button", { name: "Test & discover" }),
  ).toBeDisabled();
  await card
    .getByLabel("Allowed channel IDs (comma-separated)")
    .pressSequentially("123, 456");
  await card
    .getByLabel("Granted tool names (comma-separated)")
    .fill("send_message");
  await card.getByLabel("Enable this connection").check();
  await Promise.all([
    page.waitForResponse(r => r.url().endsWith("/api/integrations/save") && r.request().method() === "POST"),
    page.getByRole("button", { name: "Save connections", exact: true }).click(),
  ]);
  await expect(
    page.getByRole("button", { name: "Save connections", exact: true }),
  ).toBeDisabled();
  const settings = await (await request.get("/api/settings")).json();
  expect(
    settings.integrations.find((c: { name: string }) => c.name === "discord")
      .allowed_channels,
  ).toEqual(["123", "456"]);
  const after = await (await request.get("/api/state")).json();
  expect(after.session).toBe(before.session);
  expect(after.model).toBe(before.model);
  expect(after.status).toBe(before.status);
  await page.reload();
  await expect(
    card.getByLabel("Allowed channel IDs (comma-separated)"),
  ).toHaveValue("123, 456");
  await card.getByRole("button", { name: "Test & discover" }).click();
  await expect(
    page
      .getByRole("alert")
      .filter({ hasText: "Credential environment variable" })
      .first(),
  ).toBeVisible();
  await card.getByRole("button", { name: "Remove", exact: true }).click();
  await page
    .getByRole("button", { name: "Save connections", exact: true })
    .click();
  await expect(
    page.getByRole("button", { name: "Save connections", exact: true }),
  ).toBeDisabled();
});
test("stale connection edits cannot overwrite another window", async ({
  page,
  request,
}) => {
  await page.goto("/#config-integrations");
  await page
    .getByRole("button", { name: "Add Custom MCP", exact: true })
    .click();
  await page.getByLabel("MCP endpoint").fill("http://127.0.0.1:9/mcp");
  const current = await (await request.get("/api/settings")).json();
  const saved = await request.post("/api/integrations/save", {
    headers,
    data: {
      expected: current.integrations,
      connections: [{ name: "other", url: "http://127.0.0.1:9/mcp" }],
    },
  });
  expect(saved.ok()).toBe(true);
  await page
    .getByRole("button", { name: "Save connections", exact: true })
    .click();
  await expect(
    page.getByRole("alert").filter({ hasText: "another window" }),
  ).toBeVisible();
  expect(
    (await (await request.get("/api/settings")).json()).integrations[0].name,
  ).toBe("other");
  await page.getByRole("button", { name: "Discard & reload" }).click();
  await expect(page.getByLabel("Connection name")).toHaveValue("other");
});
test("settings groups and permissions are reachable; external approval is explicit", async ({
  page,
}) => {
  await page.goto("/#settings-home");
  await page
    .getByRole("searchbox", { name: "Search all settings" })
    .fill("embodiment");
  await page
    .getByRole("link")
    .filter({ hasText: "Models & embodiment" })
    .click();
  await expect(
    page
      .getByRole("heading", { name: "Models & embodiment", exact: true })
      .last(),
  ).toBeVisible();
  await page.goto("/#permissions");
  await expect(
    page.getByRole("heading", { name: "External actions", exact: true }),
  ).toBeVisible();
  let pending = true,
    answer: unknown;
  await page.route("**/api/permissions", (route) =>
    route.fulfill({
      json: {
        pending: pending
          ? [
              {
                id: "test",
                skill: "slack",
                operation: "send_message",
                summary: '{"channel":"C1","text":"Review this exact message"}',
                tier: "EXTERNAL_EFFECT",
                expires_at: Date.now() / 1000 + 120,
              },
            ]
          : [],
      },
    }),
  );
  await page.route("**/api/permissions/answer", (route) => {
    answer = route.request().postDataJSON();
    pending = false;
    return route.fulfill({ json: { ok: true } });
  });
  const dialog = page.getByRole("dialog", { name: "Action approval" });
  await expect(dialog).toContainText("Review this exact message");
  await dialog.getByRole("button", { name: "Deny", exact: true }).click();
  await expect(dialog).not.toBeVisible();
  expect(answer).toEqual({ id: "test", approved: false });
});
for (const width of [1440, 880, 390])
  test(`integration layout fits ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/#config-integrations");
    await expect(
      page
        .getByRole("table", { name: "Integrations", exact: true })
        .getByText("Discord", { exact: true }),
    ).toBeVisible();
    if (width === 390) {
      await page.getByRole('button', {name: 'Discord', exact:true}).click();
      const details=page.getByRole('complementary',{name:'Integration details'});
      await expect(details.getByRole('heading',{name:'Discord',exact:true})).toBeVisible();
      await expect(details.getByRole('button',{name:'Add connection',exact:true})).toBeVisible();
      await page.getByRole('button',{name:'Close integration details'}).click();
    }
    const size = await page.evaluate(() => ({
      width: innerWidth,
      scroll: document.documentElement.scrollWidth,
    }));
    expect(size.scroll).toBeLessThanOrEqual(size.width + 1);
    await page.screenshot({ animations: "disabled", path: `/tmp/jaeger-integrations-${width}.png` });
  });

test("integrations switch between list and cards, retain details, and filter configured entries", async ({
  page,
}) => {
  await page.goto("/#config-integrations");
  await expect(
    page.getByRole("table", { name: "Integrations", exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Add Slack", exact: true }).click();
  await expect(
    page
      .getByRole("complementary", { name: "Integration details" })
      .getByLabel("Connection name"),
  ).toHaveValue("slack");
  await page.getByRole("button", { name: "Close integration details" }).click();
  await page.getByRole("button", { name: "Integration view" }).click();
  await page.getByRole("menuitemradio", { name: "Card view" }).click();
  await expect(page.locator(".integration-grid")).toBeVisible();
  await page
    .getByRole("group", { name: "Integration scope" })
    .getByRole("button", { name: "Configured", exact: true })
    .click();
  await expect(
    page.getByRole("button", { name: "Add Slack", exact: true }),
  ).toHaveCount(0);
  await page
    .getByRole("button", { name: "Configure slack", exact: true })
    .click();
  await expect(page.getByLabel("Connection name")).toHaveValue("slack");
  await page.screenshot({ animations: "disabled", path: "/tmp/jaeger-integration-cards.png" });
  await page.getByRole("button", { name: "Discard & reload" }).click();
  await page.getByRole("button", { name: "Integration view" }).click();
  await page.getByRole("menuitemradio", { name: "List view" }).click();
  await page.getByRole("button", { name: "Close integration details" }).click();
  await page
    .getByRole("group", { name: "Integration scope" })
    .getByRole("button", { name: "All", exact: true })
    .click();
  await page.screenshot({ animations: "disabled", path: "/tmp/jaeger-integration-list.png" });
});
