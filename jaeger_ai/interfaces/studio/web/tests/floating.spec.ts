import { expect, test } from "@playwright/test";
const headers = { "X-Jaeger-Request": "1" };

test.afterEach(async ({ context }) => {
  await Promise.all(
    context
      .pages()
      .map((page) => page.unrouteAll({ behavior: "ignoreErrors" })),
  );
});

test("three menu designs preview independently, compact actions open floating input", async ({
  page,
  request,
  context,
}) => {
  const original = (await (await request.get("/api/settings")).json())
    .appearance;
  try {
    await page.goto("/#menubar");
    const style = page.getByLabel("Left-click menu", { exact: true });
    await style.selectOption("compact");
    const compact = page.frameLocator(
      'iframe[title="Lilith compact menu preview"]',
    );
    await expect(compact.getByLabel("Lilith compact menu")).toBeVisible();
    await expect(
      compact.getByRole("button", { name: "Floating Input", exact: true }),
    ).toBeVisible();
    expect(
      (await (await request.get("/api/settings")).json()).appearance,
    ).toEqual(original);
    await style.selectOption("classic");
    await expect(page.getByLabel("Classic menu preview")).toContainText(
      "Floating Input",
    );
    await style.selectOption("control_center");
    await expect(
      page
        .frameLocator('iframe[title="Nexus menu preview"]')
        .getByLabel("System usage"),
    ).toBeVisible();
    await style.selectOption("compact");
    await page.getByRole("button", { name: "Save appearance" }).click();
    await expect
      .poll(
        async () =>
          (await (await request.get("/api/settings")).json()).appearance
            .menu_style,
      )
      .toBe("compact");
    await page.goto("/?surface=menu");
    await page.setViewportSize({ width: 320, height: 180 });
    await expect(page.getByLabel("Lilith compact menu")).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Open chat", exact: true }),
    ).toBeVisible();
    await page.screenshot({ path: "/tmp/jaeger-compact-menu-dark.png" });
    await page
      .getByRole("button", { name: "Power controls", exact: true })
      .click();
    await expect(
      page.getByRole("button", { name: "Stop agent work" }),
    ).toBeVisible();
    const popup = context.waitForEvent("page");
    await page
      .getByRole("button", { name: "Floating Input", exact: true })
      .click();
    const input = await popup;
    await expect(
      input.getByRole("combobox", { name: "Floating message" }),
    ).toBeVisible();
    await input.close();
  } finally {
    await request.post("/api/appearance", { headers, data: original });
  }
});

test("floating input creates one chat, preserves failed drafts, and hands off after acceptance", async ({
  page,
  request,
}) => {
  const before = (await (await request.get("/api/state")).json()).session;
  const calls: { text: string; session: string }[] = [];
  let topics = 0;
  page.on("request", (r) => {
    if (r.method() === "POST" && r.url().endsWith("/api/topic")) topics++;
  });
  await page.route("**/api/state", async (route) => {
    const response = await route.fetch();
    await route.fulfill({
      response,
      json: { ...(await response.json()), status: "ready", ready: true },
    });
  });
  await page.route("**/api/chat", async (route) => {
    calls.push(route.request().postDataJSON());
    await route.fulfill(
      calls.length === 1
        ? { status: 503, json: { error: "Temporary delivery failure" } }
        : { json: { ok: true } },
    );
  });
  await page.addInitScript(() => {
    (window as any).handoff = [];
    (window as any).pywebview = {
      api: {
        open_page: async (page: string) => {
          (window as any).handoff.push(page);
        },
        hide_floating: async () => {
          (window as any).handoff.push("hide");
        },
        resize_floating: async () => {},
      },
    };
  });
  await page.goto("/?surface=floating");
  const input = page.getByRole("combobox", { name: "Floating message" });
  await input.fill("A new conversation from Floating Input");
  await expect(
    page.getByRole("button", { name: "Send message", exact: true }),
  ).toBeEnabled();
  await input.press("Enter");
  await expect(page.getByRole("alert")).toContainText(
    "Temporary delivery failure",
  );
  await expect(input).toHaveValue("A new conversation from Floating Input");
  await expect(page.getByLabel("Conversation target")).toHaveValue("current");
  expect(calls[0].session).not.toBe(before);
  expect(await page.evaluate(() => (window as any).handoff)).toEqual([]);
  await page.getByRole("button", { name: "Send message", exact: true }).click();
  await expect(input).toHaveValue("");
  expect(topics).toBe(1);
  expect(calls[1]).toEqual(calls[0]);
  await expect
    .poll(() => page.evaluate(() => (window as any).handoff))
    .toEqual(["chat", "hide"]);
});

test("floating commands and inline controls fit small windows and both themes", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.addInitScript(() => {
    (window as any).pywebview = {
      api: { resize_floating: async () => {}, hide_floating: async () => {} },
    };
  });
  await page.goto("/?surface=floating");
  await page.setViewportSize({ width: 720, height: 620 });
  const input = page.getByRole("combobox", { name: "Floating message" });
  await input.fill("/he");
  await input.press("Tab");
  await expect(input).toHaveValue("/help");
  await input.press("Enter");
  await expect(
    page.getByLabel("Command result", { exact: true }),
  ).toContainText("/steer");
  await input.fill("/model");
  await input.press("Enter");
  await expect(
    page.getByRole("dialog", { name: "Chat model", exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Close chat controls" }).click();
  await page.getByRole("button", { name: "Dismiss command result" }).click();
  for (const theme of ["dark", "light"]) {
    await page.route("**/api/settings", async (route) => {
      const response = await route.fetch(),
        value = await response.json();
      await route.fulfill({
        response,
        json: { ...value, app: { ...value.app, theme } },
      });
    });
    await page.evaluate(() =>
      window.dispatchEvent(new Event("jaeger-floating-show")),
    );
    await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
    for (const width of [720, 390]) {
      await page.setViewportSize({ width, height: 620 });
      await expect
        .poll(() =>
          page.evaluate(
            () => document.documentElement.scrollWidth <= innerWidth,
          ),
        )
        .toBe(true);
      const row = await page.locator(".floating-input-row").boundingBox();
      const controls = await page.locator(".floating-controls").boundingBox();
      expect(controls!.y).toBeGreaterThanOrEqual(row!.y + row!.height);
      for (const label of ["Commands /", "Open chat", "Shortcuts"]) {
        await expect(
          page.getByRole("button", { name: label, exact: true }),
        ).toHaveCount(0);
      }
      if (width === 720) {
        expect(
          (await page.locator(".floating-input").boundingBox())!.height,
        ).toBeLessThanOrEqual(120);
      }
      await page.screenshot({
        path: `/tmp/jaeger-floating-${theme}-${width}.png`,
      });
    }
  }
  await input.fill("/");
  await input.press("Escape");
  await expect(
    page.getByRole("listbox", { name: "Chat commands" }),
  ).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("floating toolbar shares voice, dictation and conversation controls", async ({
  page,
  request,
}) => {
  let settings = await (await request.get("/api/settings")).json();
  settings.voice = {
    ...settings.voice,
    enabled: false,
    microphone_enabled: false,
  };
  const requests: string[] = [];
  await page.route("**/api/settings", (route) =>
    route.fulfill({ json: settings }),
  );
  await page.route("**/api/state", async (route) => {
    const response = await route.fetch();
    await route.fulfill({
      response,
      json: { ...(await response.json()), status: "ready", ready: true },
    });
  });
  await page.route("**/api/chat/settings", async (route) => {
    requests.push("voice");
    settings = {
      ...settings,
      voice: { ...settings.voice, ...route.request().postDataJSON().voice },
    };
    const state = await (await request.get("/api/state")).json();
    await route.fulfill({
      json: { settings, state: { ...state, status: "ready" } },
    });
  });
  await page.route("**/api/dictate/*", (route) => {
    const name = new URL(route.request().url()).pathname.split("/").pop()!;
    requests.push(name);
    return route.fulfill({
      json: name === "stop" ? { text: "dictated words" } : { recording: true },
    });
  });
  page.on("request", (r) => {
    if (r.method() === "POST" && r.url().endsWith("/api/topic"))
      requests.push("new");
  });
  await page.goto("/?surface=floating");
  const input = page.getByRole("combobox", { name: "Floating message" });
  await expect(
    page.getByRole("button", { name: "Choose chat model" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Chat voice controls" }),
  ).toBeVisible();
  await expect(input).toHaveCSS("resize", "none");
  await expect(page.locator(".pywebview-drag-region")).toHaveCount(0);
  await input.fill("/new");
  await input.press("Enter");
  await expect(page.getByLabel("Conversation target")).toHaveValue("current");
  await page.getByRole("button", { name: "Voice mode", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "Leave voice mode" }),
  ).toBeVisible();
  expect(requests).toEqual(["new", "voice"]);
  await page.getByRole("button", { name: "Leave voice mode" }).click();
  await expect(
    page.getByRole("button", { name: "Dictate", exact: true }),
  ).toBeEnabled();
  await input.fill("Keep my draft");
  await page.getByRole("button", { name: "Dictate", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "Stop and write what I said" }),
  ).toBeVisible();
  await input.fill("Keep my draft and new typing");
  await page
    .getByRole("button", { name: "Stop and write what I said" })
    .click();
  await expect(input).toHaveValue(
    "Keep my draft and new typing dictated words",
  );
  await page.getByRole("button", { name: "Dictate", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "Stop and write what I said" }),
  ).toBeVisible();
  await page.evaluate(() =>
    window.dispatchEvent(new Event("jaeger-floating-hide")),
  );
  await expect.poll(() => requests.at(-1)).toBe("cancel");
  await expect(input).toHaveValue(
    "Keep my draft and new typing dictated words",
  );
});
