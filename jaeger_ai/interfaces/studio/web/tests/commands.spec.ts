import { expect, test, type Page } from "@playwright/test";
import { readFile } from "node:fs/promises";

test.afterEach(async ({ context }) => {
  // Polling windows may still be reading a mocked snapshot during teardown.
  await Promise.all(
    context
      .pages()
      .map((page) => page.unrouteAll({ behavior: "ignoreErrors" })),
  );
});

const surfaces = [
  { name: "main", url: "/#chat", input: "Message the agent" },
  { name: "quick", url: "/?surface=quick", input: "Message the agent" },
  { name: "tui", url: "/?surface=tui", input: "Rich TUI message" },
];
async function fixture(page: Page, status = "stopped") {
  const calls: { path: string; body: any }[] = [];
  const state = (value: object) => ({
    ...value,
    status,
    ready: status === "ready",
    queued: status === "working" ? 1 : 0,
    current_request: status === "working" ? "active" : undefined,
  });
  await page.route("**/api/state", async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, json: state(await response.json()) });
  });
  await page.route("**/api/conversation", async (route) => {
    const response = await route.fetch(),
      value = await response.json();
    await route.fulfill({
      response,
      json: {
        ...value,
        state: state(value.state),
        history: [
          {
            id: 101,
            user: "Original question",
            answer: "Saved reply",
            outcome: "completed",
          },
        ],
      },
    });
  });
  await page.route("**/api/conversation/export?*", async (route) => {
    const response = await route.fetch(),
      value = await response.json();
    await route.fulfill({
      response,
      json: {
        ...value,
        history: [
          {
            id: 1,
            user: "Old question",
            answer: "Oldest saved reply",
            outcome: "completed",
          },
          {
            id: 101,
            user: "Original question",
            answer: "Saved reply",
            outcome: "completed",
          },
        ],
      },
    });
  });
  for (const path of ["/api/chat", "/api/chat/steer", "/api/stop"])
    await page.route(`**${path}`, async (route) => {
      calls.push({ path, body: route.request().postDataJSON() });
      await route.fulfill({
        json: {
          ok: true,
          delivery: path.endsWith("steer") ? "steering" : "queued",
        },
      });
    });
  return calls;
}

for (const surface of surfaces) {
  test(`${surface.name}: local commands, completion, recall, export and inline controls`, async ({
    page,
  }) => {
    const calls = await fixture(page);
    await page.goto(surface.url);
    const input = page.getByRole("combobox", { name: surface.input });
    const result = page.getByLabel("Command result", { exact: true });
    await expect(page.getByText("Saved reply", { exact: true })).toBeVisible();
    const run = async (command: string) => {
      await input.fill(command);
      await expect(
        surface.name === "tui"
          ? page.locator(".rich-tui > form > button")
          : page.getByRole("button", {
              name: /^(Run command|Queue message|Steer message|Send message)$/,
            }),
      ).toBeEnabled();
      await input.press("Enter");
      await expect(input).toHaveValue("");
      if (command.startsWith("/") && !command.startsWith("//"))
        await expect(
          page.getByLabel("Command result", { exact: true }),
        ).toBeVisible();
    };
    await input.fill("/he");
    await expect(page.getByRole("option", { name: /\/help/ })).toBeVisible();
    await input.press("Tab");
    await expect(input).toHaveValue("/help");
    await input.press("Enter");
    await expect(result).toContainText("/steer <message>");
    expect(calls).toEqual([]);
    await run("/not-a-command");
    await expect(result).toContainText("Unknown command");
    await input.fill("Unsent draft");
    await input.press("Alt+ArrowUp");
    await expect(input).toHaveValue("/not-a-command");
    await input.press("Alt+ArrowDown");
    await expect(input).toHaveValue("Unsent draft");
    await run("/clear");
    await expect(result).toContainText(
      "History and model context are unchanged",
    );
    await expect(page.getByText("Saved reply", { exact: true })).toHaveCount(0);
    // A coupled refresh must not restore hidden transcript rows.
    await run("/status");
    await expect(result).toContainText("stopped");
    await expect(page.getByText("Saved reply", { exact: true })).toHaveCount(0);
    const downloaded = page.waitForEvent("download");
    await run("/save");
    const download = await downloaded;
    const markdown = await readFile((await download.path())!, "utf8");
    expect(markdown).toContain("Saved reply");
    expect(markdown).toContain("Oldest saved reply");
    await run("/history");
    await expect(page.getByText("Saved reply", { exact: true })).toBeVisible();
    for (const [command, label] of [
      ["model", "Chat model"],
      ["voice", "Chat voice"],
      ["tools", "Chat tools"],
      ["permissions", "Chat permissions"],
    ]) {
      await run(`/${command}`);
      await expect(
        page.getByRole("dialog", { name: label, exact: true }),
      ).toBeVisible();
      await page
        .getByRole("button", { name: "Close chat controls", exact: true })
        .click();
    }
    expect(calls).toEqual([]);
    await page.setViewportSize({ width: 390, height: 900 });
    await input.fill("/");
    await expect(
      page.getByRole("listbox", { name: "Chat commands" }),
    ).toBeVisible();
    await input.press("ArrowDown");
    await expect(page.getByRole("option", { selected: true })).toContainText(
      "/new",
    );
    await page.screenshot({
      path: `/tmp/jaeger-commands-${surface.name}.png`,
      animations: "disabled",
    });
    const box = await page
      .getByRole("listbox", { name: "Chat commands" })
      .boundingBox();
    expect(box!.y).toBeGreaterThanOrEqual(0);
    expect(box!.x + box!.width).toBeLessThanOrEqual(391);
    await expect
      .poll(() =>
        page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
      )
      .toBe(true);
    await input.press("Escape");
    await expect(
      page.getByRole("listbox", { name: "Chat commands" }),
    ).toHaveCount(0);
    await expect(input).toHaveValue("/");
    await page.getByRole("button", { name: "Dismiss command result" }).click();
    await input.fill("/help");
    await input.dispatchEvent("keydown", {
      key: "Enter",
      code: "Enter",
      isComposing: true,
    });
    await expect(input).toHaveValue("/help");
    await expect(result).toHaveCount(0);
  });

  test(`${surface.name}: queue, steering, stop and literal slashes use the primary APIs`, async ({
    page,
  }) => {
    const calls = await fixture(page, "working");
    await page.goto(surface.url);
    const input = page.getByRole("combobox", { name: surface.input });
    const run = async (command: string) => {
      await input.fill(command);
      await expect(
        surface.name === "tui"
          ? page.locator(".rich-tui > form > button")
          : page.getByRole("button", {
              name: /^(Run command|Queue message|Steer message|Send message)$/,
            }),
      ).toBeEnabled();
      await input.press("Enter");
      await expect(input).toHaveValue("");
      if (command.startsWith("/") && !command.startsWith("//"))
        await expect(
          page.getByLabel("Command result", { exact: true }),
        ).toBeVisible();
    };
    await expect(page.getByText("Saved reply", { exact: true })).toBeVisible();
    await run("/queue Follow-up one");
    await expect.poll(() => calls.length).toBe(1);
    await run("/steer Use blue");
    await expect.poll(() => calls.length).toBe(2);
    await run("/busy steer");
    await expect(
      page.getByLabel("Command result", { exact: true }),
    ).toContainText("Send will steer");
    await run("Another correction");
    await expect.poll(() => calls.length).toBe(3);
    await run("/busy queue");
    await expect(
      page.getByLabel("Command result", { exact: true }),
    ).toContainText("Send will queue");
    await run("//help");
    await expect.poll(() => calls.length).toBe(4);
    await run("/stop");
    await expect.poll(() => calls.length).toBe(5);
    expect(calls.map((c) => [c.path, c.body.text])).toEqual([
      ["/api/chat", "Follow-up one"],
      ["/api/chat/steer", "Use blue"],
      ["/api/chat/steer", "Another correction"],
      ["/api/chat", "/help"],
      ["/api/stop", undefined],
    ]);
    expect(calls.slice(0, 4).every((c) => c.body.session)).toBe(true);
  });
}

test("new and sessions create and select real saved conversations", async ({
  page,
  request,
}) => {
  await page.goto("/#chat");
  const input = page.getByRole("combobox", { name: "Message the agent" });
  await expect(
    page.getByRole("button", { name: "Start agent", exact: true }),
  ).toBeVisible();
  const before = await (await request.get("/api/conversation")).json();
  await input.fill("/new");
  await input.press("Enter");
  await expect
    .poll(
      async () =>
        (await (await request.get("/api/conversation")).json()).state.session,
    )
    .not.toBe(before.state.session);
  const after = await (await request.get("/api/conversation")).json();
  expect(after.history).toEqual([]);
  expect(
    after.conversations.some((c: any) => c.id === before.state.session),
  ).toBe(true);
  await input.fill("/sessions");
  await input.press("Enter");
  const result = page.getByLabel("Command result", { exact: true });
  await expect(result).toContainText("Saved conversations");
  const index = after.conversations.findIndex(
    (c: any) => c.id === before.state.session,
  );
  await result.locator(".command-actions button").nth(index).click();
  await expect
    .poll(
      async () =>
        (await (await request.get("/api/conversation")).json()).state.session,
    )
    .toBe(before.state.session);
  const removed = await request.post("/api/conversation/delete", {
    headers: { "X-Jaeger-Request": "1" },
    data: { id: after.state.session },
  });
  expect(removed.ok()).toBe(true);
});

test("initial conversation loading preserves a draft typed while connecting", async ({
  page,
}) => {
  let release!: () => void;
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route("**/api/conversation", async (route) => {
    await held;
    await route.continue();
  });
  await page.goto("/#chat");
  const input = page.getByRole("combobox", { name: "Message the agent" });
  await input.fill("Draft while connecting");
  release();
  await expect(
    page.getByRole("button", { name: "Start agent", exact: true }),
  ).toBeVisible();
  await expect(input).toHaveValue("Draft while connecting");
});

test("Rich TUI workspace commands use the native main-window bridge", async ({
  page,
}) => {
  await page.addInitScript(() => {
    const target = window as unknown as {
      openedPage?: string;
      pywebview: unknown;
    };
    target.pywebview = {
      api: {
        open_page: async (value: string) => {
          target.openedPage = value;
        },
      },
    };
  });
  await page.goto("/?surface=tui");
  const input = page.getByRole("combobox", { name: "Rich TUI message" });
  await expect(page.locator(".rich-tui footer")).toContainText("stopped");
  await input.fill("/board");
  await input.press("Enter");
  await page
    .getByRole("button", { name: "Open the Kanban board", exact: true })
    .click();
  await expect
    .poll(() =>
      page.evaluate(
        () => (window as unknown as { openedPage?: string }).openedPage,
      ),
    )
    .toBe("board");
  await expect(page).toHaveURL(/surface=tui/);
});

test("busy preference persists and synchronizes main chat with Quick Ask", async ({
  page,
  context,
}) => {
  await fixture(page, "working");
  await page.goto("/#chat");
  const input = page.getByRole("combobox", { name: "Message the agent" });
  await expect(page.getByText("Saved reply", { exact: true })).toBeVisible();
  await input.fill("/busy steer");
  await input.press("Enter");
  await expect(
    page.getByLabel("Command result", { exact: true }),
  ).toContainText("Send will steer");
  const popup = await context.newPage();
  await fixture(popup, "working");
  await popup.goto("/?surface=quick");
  const popupInput = popup.getByRole("combobox", { name: "Message the agent" });
  await expect(popup.getByText("Saved reply", { exact: true })).toBeVisible();
  await popupInput.fill("Follow-up");
  await expect(
    popup.getByRole("button", { name: "Steer message", exact: true }),
  ).toBeVisible();
  await popup.reload();
  await expect(popup.getByText("Saved reply", { exact: true })).toBeVisible();
  await popupInput.fill("Follow-up");
  await expect(
    popup.getByRole("button", { name: "Steer message", exact: true }),
  ).toBeVisible();
  await input.fill("/busy queue");
  await input.press("Enter");
  await expect(
    popup.getByRole("button", { name: "Queue message", exact: true }),
  ).toBeVisible();
});
