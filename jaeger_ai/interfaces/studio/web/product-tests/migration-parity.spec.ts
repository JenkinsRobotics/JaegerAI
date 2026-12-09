import { expect, nativeFeature, test } from './audit-fixture';

test("1.0.5 spelling coach and multiple appearances survive the Studio migration", async ({ page }) => {
  await page.goto("/#chat");
  await expect(page.getByRole("status").filter({ hasText: "Ready" })).toBeVisible({ timeout: 30000 });
  const composer = page.getByLabel("Message the agent");
  if (process.platform !== "darwin") {
    await page.route("**/api/spellcheck", route => route.fulfill({ json: { issues: [
      { word: "charicter", start: 8, end: 17, suggestions: ["character"], segments: [{ kind: "fix", text: "character" }] },
    ] } }));
  }
  await composer.fill("fix the charicter");
  await expect(page.getByRole("region", { name: "Spelling Coach" })).toBeVisible();
  await page.locator(".spell-pill-main").click();
  await expect(composer).toHaveValue("fix the character");

  await page.addInitScript(() => {
    Object.defineProperty(navigator, "clipboard", { value: { readText: async () => "clipboard test text" } });
  });
  await page.reload();
  await page.getByRole("button", { name: "Preview clipboard" }).click();
  await expect(page.getByRole("region", { name: "Clipboard preview" })).toContainText("clipboard test text");
  await expect(composer).toHaveValue("");
  await page.getByRole("button", { name: "Insert clipboard text" }).click();
  await expect(composer).toHaveValue("clipboard test text");

  await page.goto("/#avatars");
  await page.getByLabel("Filter packs").fill("Migration Sample");
  const card = page.getByRole("article", { name: "Migration Sample" });
  await expect(card.getByRole("button", { name: "2D · card" })).toBeVisible();
  await expect(card.getByRole("button", { name: "3D · sample 3d" })).toBeVisible();
});

test("images are staged and sent separately from the text draft", async ({ page }) => {
  await page.goto("/#chat");
  await expect(page.getByRole("status").filter({ hasText: "Ready" })).toBeVisible({ timeout: 30000 });
  let payload: { text: string; images: string[]; session: string } | undefined;
  await page.route("**/api/chat/attachments", async route => {
    payload = route.request().postDataJSON();
    await route.fulfill({ json: { ok: true, request_id: "fixture-image-receipt" } });
  });
  const png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScLbtAAAAABJRU5ErkJggg==";
  await page.locator('.composer input[type=file][accept*="image/png"]').setInputFiles({
    name: "pixel.png", mimeType: "image/png", buffer: Buffer.from(png, "base64"),
  });
  await expect(page.getByRole("img", { name: "pixel.png" })).toBeVisible();
  await page.getByLabel("Message the agent").fill("Describe this image");
  await page.getByRole("button", { name: "Send message", exact: true }).click();
  await expect.poll(() => payload?.images).toEqual([png]);
  expect(payload?.text).toBe("Describe this image");
  expect(payload?.session).toBeTruthy();
  await expect(page.getByRole("img", { name: "pixel.png" })).toHaveCount(0);
});

test("Live stage attachment buttons open the file picker without adding hidden tab stops", async ({ page }) => {
  await page.goto("/#ai-live");
  await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
  const stage = nativeFeature(page);
  const add = stage.getByRole("button", { name: "Add attachment or choose capability" });
  const editor = stage.getByRole("textbox", { name: /^Message / });
  await editor.focus();
  await page.keyboard.press("Tab");
  await expect(add).toBeFocused();

  await add.press("Enter");
  const [files] = await Promise.all([
    page.waitForEvent("filechooser"),
    stage.getByRole("button", { name: /Add photos & files/ }).press("Enter"),
  ]);
  await files.setFiles({ name: "sample.txt", mimeType: "text/plain", buffer: Buffer.from("Attachment audit") });
  await expect(editor).toHaveValue("sample.txt:\nAttachment audit");

  await add.press("Enter");
  const [photos] = await Promise.all([
    page.waitForEvent("filechooser"),
    stage.getByRole("button", { name: "Photo / Camera" }).press("Enter"),
  ]);
  expect(await photos.element().getAttribute("accept")).toBe("image/*");
});
