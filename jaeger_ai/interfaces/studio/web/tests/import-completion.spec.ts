import { test, expect } from "@playwright/test";

test("model library keeps discovery and download controls inside Settings", async ({
  page,
}) => {
  const calls: string[] = [];
  await page.route("**/api/models/download", (route) => {
    calls.push(route.request().postDataJSON().name);
    return route.fulfill({ json: { name: "e4b", status: "downloading" } });
  });
  await page.goto("/#models");
  await expect(
    page.getByRole("heading", { name: "Download local models" }),
  ).toBeVisible();
  await page
    .getByLabel("Model folder", { exact: true })
    .fill("/this-model-folder-does-not-exist");
  await page.getByRole("button", { name: "Add folder", exact: true }).click();
  await expect(
    page.getByRole("alert").filter({ hasText: "does not exist" }).first(),
  ).toBeVisible();
  expect(page.url()).toContain("#models");
  await page.screenshot({
    path: "/tmp/jaeger-models-desktop.png",
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByLabel("Model folder", { exact: true })).toBeVisible();
  await page.screenshot({
    path: "/tmp/jaeger-models-mobile.png",
    fullPage: true,
  });
  expect(calls).toEqual([]); // Loading/discovery never initiates downloads.
});

test("body host uses shared chat and starts a fresh server conversation", async ({
  page,
}) => {
  const sent: string[] = [];
  let fresh = 0;
  await page.route("**/ui/config", (r) =>
    r.fulfill({
      json: {
        runtime: "body",
        name: "Jaeger",
        title: "Jaeger",
        stage: null,
        tabs: [],
        suggestions: [],
        voice: false,
        new_conversation: true,
      },
    }),
  );
  await page.route("**/health", (r) =>
    r.fulfill({
      json: { ready: true, brain: "Connected body", voice: "Kokoro" },
    }),
  );
  await page.route("**/agent/events", (r) =>
    r.fulfill({ contentType: "text/event-stream", body: ": keep\n\n" }),
  );
  await page.route("**/agent/new", (r) => {
    fresh++;
    return r.fulfill({ json: {} });
  });
  await page.route("**/agent/text", (r) => {
    sent.push(r.request().postDataJSON().text);
    return r.fulfill({ json: {} });
  });
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "What can I help with?" }),
  ).toBeVisible();
  await page
    .getByRole("button", { name: "New chat", exact: true })
    .first()
    .click();
  await expect.poll(() => fresh).toBe(1);
  const composer = page.getByLabel("Message the agent", { exact: true });
  await composer.fill("Hello body");
  await expect(
    page.getByRole("button", { name: "Send message", exact: true }),
  ).toBeEnabled();
  await composer.press("Enter");
  await expect.poll(() => sent).toEqual(["Hello body"]);
  await expect(page.getByRole("log", { name: "Conversation" })).toContainText(
    "Hello body",
  );
  await expect(
    page.getByRole("button", { name: "Stop agent", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Steer", exact: true }),
  ).toHaveCount(0);
  await page.screenshot({ path: "/tmp/jaeger-body-desktop.png" });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(composer).toBeVisible();
  await page.screenshot({ path: "/tmp/jaeger-body-mobile.png" });
});
