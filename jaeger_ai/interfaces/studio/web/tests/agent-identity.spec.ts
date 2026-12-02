import { expect, test } from "@playwright/test";

const portrait = `<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64"><rect width="64" height="64" rx="20" fill="#1d2d49"/><ellipse cx="21" cy="28" rx="5" ry="8" fill="#a0d8ff"/><ellipse cx="43" cy="28" rx="5" ry="8" fill="#a0d8ff"/><path d="M21 44 Q32 55 43 44" fill="none" stroke="#a0d8ff" stroke-width="3"/></svg>`;

test("agent portrait is independent, saved without restarting, and used in both chat windows", async ({ page, request }) => {
  const before = await (await request.get("/api/settings")).json();
  const state = await (await request.get("/api/state")).json();
  let restarts = 0;
  page.on("request", r => {
    if (r.method() === "POST" && /\/api\/(settings|start)$/.test(r.url())) restarts++;
  });
  await page.route("**/packs", route => route.fulfill({ json: [
    { pack: "blue_agent", name: "Blue Agent", card: true },
  ] }));
  await page.route("**/packs/*/card", route => route.fulfill({ contentType: "image/svg+xml", body: portrait }));
  await page.route("**/api/avatar/icon.png?*", route => route.fulfill({ status: 204, body: "" }));
  const rail = page.locator(".nx-menus .agent-profile-icon");
  try {
    await page.goto("/#settings");
    await expect(rail.locator("img.is-loaded")).toHaveAttribute("src", `/packs/${before.avatar.pack}/card`);
    const brand = await page.locator(".nx-brand img").getAttribute("src");
    await page.getByLabel("Profile image", { exact: true }).selectOption("blue_agent");
    await expect(page.locator(".agent-profile-preview img")).toHaveAttribute("src", "/packs/blue_agent/card");
    await expect(rail.locator("img.is-loaded")).toHaveAttribute("src", `/packs/${before.avatar.pack}/card`);
    await page.getByRole("button", { name: "Save agent icon", exact: true }).click();
    await expect(rail.locator("img.is-loaded")).toHaveAttribute("src", "/packs/blue_agent/card");
    await expect(page.locator(".nx-brand img")).toHaveAttribute("src", brand!);
    expect((await (await request.get("/api/state")).json()).status).toBe(state.status);
    expect(restarts).toBe(0);
    await page.reload();
    await expect(page.getByLabel("Profile image", { exact: true })).toHaveValue("blue_agent");
    await page.screenshot({ path: "/tmp/jaeger-agent-identity-settings.png" });
    await page.locator(".nx-menus button").filter({ has: page.locator(".agent-profile-icon") }).click();
    await expect(page.locator(".agent-profile-heading img.is-loaded")).toHaveAttribute("src", "/packs/blue_agent/card");
    await page.keyboard.press("Escape");
    await page.goto("/?surface=quick");
    await expect(rail.locator("img.is-loaded")).toHaveAttribute("src", "/packs/blue_agent/card");
    await page.setViewportSize({ width: 390, height: 840 });
    await expect(rail).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.screenshot({ path: "/tmp/jaeger-agent-identity-390.png" });
  } finally {
    await request.post("/api/appearance", { data: before.appearance });
  }
});

test("current avatar follows pack changes and missing portraits never become app branding", async ({ page, request }) => {
  const settings = await (await request.get("/api/settings")).json();
  settings.appearance.agent_icon_pack = "";
  await page.route("**/api/settings", route => route.fulfill({ json: settings }));
  await page.route("**/packs/*/card", route => route.fulfill({ status: 404, body: "No portrait" }));
  await page.route("**/api/avatar/icon.png?*", route => route.fulfill({ status: 204, body: "" }));
  await page.goto("/#settings");
  const icon = page.locator(".nx-menus .agent-profile-icon");
  await expect(icon).toHaveText(settings.robot_name[0].toUpperCase());
  await expect(icon.locator('img[src^="/packs/"]')).toHaveCount(0);
  await expect(icon.locator("img")).toHaveAttribute("src", /\/api\/avatar\/icon.png/);
  await expect(icon.locator("img.is-loaded")).toHaveCount(0);
  await page.route("**/api/avatar/icon.png?*", route => route.fulfill({ contentType: "image/svg+xml", body: portrait }));
  await page.reload();
  await expect(icon.locator("img.is-loaded")).toHaveAttribute("src", /\/api\/avatar\/icon.png/);
  settings.avatar.pack = "another_avatar";
  await page.route("**/api/avatar/icon.png?*", route => route.fulfill({ status: 204, body: "" }));
  await page.route("**/packs/another_avatar/card", route => route.fulfill({ contentType: "image/svg+xml", body: portrait }));
  await page.reload();
  await expect(icon.locator("img.is-loaded")).toHaveAttribute("src", "/packs/another_avatar/card");
  await page.route("**/api/avatar/icon.png?*", route => route.fulfill({ contentType: "image/svg+xml", body: portrait }));
  await page.reload();
  await expect(icon.locator("img.is-loaded")).toHaveAttribute("src", /\/api\/avatar\/icon.png/);
  settings.appearance.agent_icon_pack = "missing_portrait";
  await page.reload();
  await expect(icon).toHaveText(settings.robot_name[0].toUpperCase());
  await expect(icon.locator("img")).toHaveCount(0);
  await expect(page.getByLabel("Profile image", { exact: true })).toHaveValue("missing_portrait");
});
