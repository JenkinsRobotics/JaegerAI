import { test, expect } from "@playwright/test";

test("personal install migration reviews a copy and exposes its launch command", async ({
  page,
}) => {
  const plan = {
    source: "/old/Lilith/.jaeger_os/instances/default",
    fingerprint: "reviewed",
    name: "Lilith",
    avatar: "hal_9000",
    provider: "llama_cpp",
    credential_count: 1,
    connections: ["telegram"],
    notes: ["Incoming chat starts off."],
    suggested_destination: "/new/Lilith",
  };
  let prepared: unknown;
  await page.route("**/api/updates/legacy/preview", (route) =>
    route.fulfill({ json: plan }),
  );
  await page.route("**/api/updates/legacy/prepare", (route) => {
    prepared = route.request().postDataJSON();
    return route.fulfill({
      json: {
        destination: "/new/Lilith",
        conversations: 3,
        launch_command:
          "python -m jaeger_agent.ui.desktop --state-dir /new/Lilith --port 8796",
      },
    });
  });
  await page.goto("/#updates");
  await page
    .getByLabel("Old installation or instance folder")
    .fill("/old/Lilith");
  await page.getByRole("button", { name: "Review migration" }).click();
  await expect(page.getByText("Lilith · hal_9000 · llama_cpp")).toBeVisible();
  await expect(
    page.getByLabel("Copy saved credentials into the new private instance"),
  ).not.toBeChecked();
  await page.getByRole("button", { name: "Create migrated instance" }).click();
  expect(prepared).toEqual({
    source: plan.source,
    fingerprint: "reviewed",
    destination: "/new/Lilith",
    credentials: false,
  });
  await expect(page.getByLabel("Launch command (uses port 8796)")).toHaveValue(
    /--state-dir \/new\/Lilith/,
  );
  await expect(
    page.getByText("The running app has not switched instances.", {
      exact: false,
    }),
  ).toBeVisible();
  await page.setViewportSize({ width: 430, height: 932 });
  await expect(
    page.getByLabel("Launch command (uses port 8796)"),
  ).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await page.screenshot({
    path: "/tmp/jaeger-legacy-upgrade-phone.png",
    fullPage: true,
  });
});
