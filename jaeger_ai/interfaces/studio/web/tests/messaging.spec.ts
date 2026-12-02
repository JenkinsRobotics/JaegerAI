import { test, expect } from "@playwright/test";
const headers = { "X-Jaeger-Request": "1" };

test("Telegram setup persists scopes, credentials and two-way controls in Settings", async ({
  page,
  request,
}) => {
  const original = await (await request.get("/api/settings")).json();
  // All credential writes and connection tests are mocked; no real bot is enabled.
  let secretWrite: unknown;
  await page.route("**/api/credentials", (route) => {
    secretWrite = route.request().postDataJSON();
    return route.fulfill({ json: { ok: true } });
  });
  await page.goto("/#config-integrations");
  await page.getByRole("button", { name: "Add Telegram", exact: true }).click();
  const card = page.locator("section.card").filter({
    has: page.getByRole("heading", { name: "telegram", exact: true }),
  });
  await card.getByText("Setup instructions", { exact: true }).click();
  await expect(card.getByRole("link", { name: "BotFather" })).toBeVisible();
  await card.getByLabel("Replace credential").fill("test-only-placeholder");
  await card.getByRole("button", { name: "Store credential" }).click();
  expect(secretWrite).toEqual({
    name: "TELEGRAM_BOT_TOKEN",
    value: "test-only-placeholder",
  });
  await expect(card.getByLabel("Replace credential")).toHaveValue("");
  await card.getByLabel("Allowed chat IDs (comma-separated)").fill("-123, 42");
  await card.getByLabel("Allowed user IDs (comma-separated)").fill("42");
  await card.getByLabel("Receive messages and reply", { exact: true }).check();
  await card.getByLabel("Allow agent tools after task approval").check();
  await card.getByLabel("Allow approvals from the initiating chat").check();
  await card.getByLabel("Send task progress notifications").check();
  await page
    .getByRole("button", { name: "Save connections", exact: true })
    .click();
  await expect(
    page.getByRole("button", { name: "Save connections", exact: true }),
  ).toBeDisabled();
  const saved = await (await request.get("/api/settings")).json();
  expect(
    saved.integrations.find((c: { name: string }) => c.name === "telegram"),
  ).toMatchObject({
    enabled: false,
    receive_messages: true,
    remote_tools: true,
    remote_approvals: true,
    progress_notifications: true,
    allowed_channels: ["-123", "42"],
    allowed_users: ["42"],
    allowed_tools: ["send_message"],
  });
  await page.reload();
  await expect(
    card.getByLabel("Receive messages and reply", { exact: true }),
  ).toBeChecked();
  await expect(
    card.getByLabel("Allowed user IDs (comma-separated)"),
  ).toHaveValue("42");
  await page.setViewportSize({ width: 430, height: 932 });
  await expect(
    card.getByLabel("Allowed chat IDs (comma-separated)"),
  ).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await request.post("/api/integrations/save", {
    headers,
    data: { expected: saved.integrations, connections: original.integrations },
  });
});

test("Home Assistant exposes setup, credential replacement and entity/service grants", async ({
  page,
}) => {
  await page.goto("/#config-integrations");
  await page
    .getByRole("button", { name: "Add Home Assistant", exact: true })
    .click();
  const card = page.locator("section.card").filter({
    has: page.getByRole("heading", { name: "homeassistant", exact: true }),
  });
  await card.getByText("Setup instructions", { exact: true }).click();
  await expect(card).toContainText("long-lived access token");
  await expect(
    card.getByLabel("Home Assistant URL", { exact: true }),
  ).toBeVisible();
  await expect(card.getByLabel("Replace credential")).toBeVisible();
  await expect(
    card.getByLabel("Allowed entity IDs (comma-separated)"),
  ).toBeVisible();
  await expect(
    card.getByLabel("Allowed services (domain.service, comma-separated)"),
  ).toBeVisible();
});
