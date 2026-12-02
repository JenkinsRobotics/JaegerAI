import { expect, test } from "@playwright/test";

test("menu preview responds to draft icon and layout, without starting or navigating the app", async ({
  page,
  request,
}) => {
  const before = await (await request.get("/api/settings")).json();
  try {
    await page.goto("/#menubar");
    await page.getByLabel("Menu icon", { exact: true }).selectOption("shield");
    await expect(page.locator(".menu-icon-preview img")).toHaveAttribute(
      "src",
      /icon=shield$/,
    );
    await page.getByLabel("Menu icon", { exact: true }).selectOption("pillbot");
    await expect(page.locator(".menu-icon-preview svg")).toBeVisible();
    await page
      .getByLabel("Left-click menu", { exact: true })
      .selectOption("classic");
    await expect(
      page.getByLabel("Classic menu preview", { exact: true }),
    ).toBeVisible();
    await expect(page.getByTitle("Nexus menu preview")).toHaveCount(0);
    expect(
      (await (await request.get("/api/settings")).json()).appearance,
    ).toEqual(before.appearance);
    await page
      .getByRole("button", { name: "Save appearance", exact: true })
      .click();
    await page.reload();
    await expect(
      page.getByLabel("Left-click menu", { exact: true }),
    ).toHaveValue("classic");
    await page
      .getByLabel("Left-click menu", { exact: true })
      .selectOption("control_center");
    const preview = page.frameLocator('iframe[title="Nexus menu preview"]');
    let starts = 0;
    page.on("request", (r) => {
      if (r.method() === "POST" && r.url().endsWith("/api/start")) starts++;
    });
    await preview
      .getByRole("button", { name: "Start / reload", exact: true })
      .click();
    expect(starts).toBe(0);
    await expect(page).toHaveURL(/#menubar$/);
    await expect(preview.locator('.control-head small')).not.toHaveText('connecting');
    await expect(preview.getByRole('region', { name: 'System usage' })).toContainText('GB');
    await page.screenshot({ path: "/tmp/jaeger-menu-draft-preview.png" });
  } finally {
    await request.post("/api/appearance", { data: before.appearance });
  }
});

test("robot and computer inventory shows live readings, real hardware and software separately", async ({
  page,
  request,
}) => {
  const device = await (await request.get("/api/device")).json();
  expect(device.cpu_threads).toBeGreaterThan(0);
  expect(device.processes.length).toBeGreaterThan(0);
  await page.goto("/#config-device");
  await expect(page.locator(".nx-dock .nx-panel-title")).toHaveText("Settings");
  await expect(
    page.getByRole("heading", { name: "Processes", exact: true }),
  ).toBeVisible();
  await expect(page.locator(".system-metric")).toHaveCount(4);
  await expect
    .poll(() => page.locator(".system-trend polyline").count(), {
      timeout: 7000,
    })
    .toBeGreaterThan(0);
  await page.screenshot({ path: "/tmp/jaeger-device-monitor-1440.png" });
  await page.getByRole("tab", { name: "Hardware", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Connected hardware", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Audio devices", exact: true }),
  ).toBeVisible();
  await page
    .getByRole("tab", { name: "Software & runtime", exact: true })
    .click();
  for (const m of device.modules)
    await expect(
      page.locator(".device-rows").getByText(m.name, { exact: true }),
    ).toBeVisible();
  await page.getByRole("tab", { name: "Monitor", exact: true }).click();
  for (const width of [700, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await expect
      .poll(() =>
        page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
      )
      .toBe(true);
    await page.screenshot({ path: `/tmp/jaeger-device-monitor-${width}.png` });
  }
});
