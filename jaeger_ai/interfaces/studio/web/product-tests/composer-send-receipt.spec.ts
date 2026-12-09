import { expect, inventoryControls, test } from './audit-fixture';

const picture = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a+6sAAAAASUVORK5CYII=', 'base64');

for (const route of ['chat', 'config-chat']) for (const width of [390, 565, 1440]) {
  test(`Send keeps text and attachments until a receipt on ${route} at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const attempts: { text: string; images: string[]; session: string }[] = [];
    let release!: () => void;
    const held = new Promise<void>(resolve => { release = resolve; });
    await page.route('**/api/chat/attachments', async request => {
      attempts.push(request.request().postDataJSON());
      if (attempts.length === 1) return request.fulfill({ json: { ok: false, error: 'Fixture rejected the attachment.' } });
      if (attempts.length === 2) return request.fulfill({ json: { ok: true } });
      await held;
      return request.fulfill({ json: { ok: true, request_id: 'fixture-attachment-receipt' } });
    });
    await page.goto(`/#${route}`);
    const composer = page.locator('.composer');
    const editor = composer.getByRole('combobox', { name: 'Message the agent' });
    const send = composer.getByRole('button', { name: 'Send message', exact: true });
    const remove = composer.getByRole('button', { name: 'Remove receipt.png', exact: true });
    await expect(editor).toBeEditable();
    await expect(send).toBeDisabled();
    const session = await page.locator('[data-chat-session]').getAttribute('data-chat-session');
    const original = 'Fixture message with a synthetic attachment';
    await editor.fill(original);
    await composer.locator('input[type=file]').setInputFiles({ name: 'receipt.png', mimeType: 'image/png', buffer: picture });
    await expect(remove).toBeVisible();
    const report = [{ route, frame: '/', state: 'composer: Image ready to send', controls: await inventoryControls(composer) }];
    await remove.click();
    await expect(remove).toHaveCount(0);
    await expect(editor).toHaveValue(original);
    await composer.locator('input[type=file]').setInputFiles({ name: 'receipt.png', mimeType: 'image/png', buffer: picture });
    await expect(remove).toBeVisible();
    await send.click();
    await expect(page.getByRole('alert').filter({ hasText: 'Fixture rejected the attachment.' })).toBeVisible({ timeout: 2500 });
    await expect(editor).toHaveValue(original);
    await expect(remove).toBeVisible();
    await send.click();
    await expect(page.getByRole('alert').filter({ hasText: 'Studio could not confirm this message was sent.' })).toBeVisible({ timeout: 2500 });
    await expect(editor).toHaveValue(original);
    await expect(remove).toBeVisible();
    try {
      await send.click();
      await expect.poll(() => attempts.length).toBe(3);
      await expect(send).toBeDisabled();
      await editor.fill('A new draft typed while Send was pending');
      await editor.press('Enter');
      expect(attempts).toHaveLength(3);
    } finally {
      release();
    }
    await expect(remove).toHaveCount(0);
    await expect(send).toBeEnabled();
    await expect(editor).toHaveValue('A new draft typed while Send was pending');
    expect(attempts).toEqual(Array.from({ length: 3 }, () => ({ text: original, images: [picture.toString('base64')], session })));
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}

for (const width of [390, 565, 1440]) {
  test(`an attachment finishing after a tab switch stays in its originating draft at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => {
      const read = FileReader.prototype.readAsDataURL;
      FileReader.prototype.readAsDataURL = function (file) {
        Object.assign(window, { finishAttachmentRead: () => read.call(this, file) });
      };
    });
    await page.goto('/#config-chat');
    const tabs = page.locator('.settings-surface .chat-tabs');
    const current = page.locator('[data-chat-session]');
    const editor = current.getByRole('combobox', { name: 'Message the agent' });
    const image = current.getByRole('button', { name: 'Remove delayed.png', exact: true });
    await expect(editor).toBeEditable();
    const origin = (await current.getAttribute('data-chat-session'))!;
    await editor.fill('Originating draft');
    await current.locator('input[type=file]').setInputFiles({ name: 'delayed.png', mimeType: 'image/png', buffer: picture });
    await page.waitForFunction(() => typeof Reflect.get(window, 'finishAttachmentRead') === 'function');
    await tabs.getByRole('button', { name: 'New chat tab', exact: true }).click();
    await expect(current).not.toHaveAttribute('data-chat-session', origin);
    await editor.fill('Another draft');
    await page.evaluate(() => Reflect.get(window, 'finishAttachmentRead')());
    await expect(image).toHaveCount(0);
    await expect(editor).toHaveValue('Another draft');
    await tabs.getByRole('tab').first().click();
    await expect(current).toHaveAttribute('data-chat-session', origin);
    await expect(image).toBeVisible();
    await expect(editor).toHaveValue('Originating draft');
    await image.click();
    await expect(image).toHaveCount(0);
    await expect(editor).toHaveValue('Originating draft');
  });

  test(`a send receipt clears only its originating chat after switching tabs at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    let release!: () => void;
    let submitted: { text: string; session: string } | undefined;
    const receipt = new Promise<void>(resolve => { release = resolve; });
    await page.route('**/api/chat', async request => {
      submitted = request.request().postDataJSON();
      await receipt;
      return request.fulfill({ json: { ok: true, request_id: 'fixture-tab-receipt' } });
    });
    await page.goto('/#config-chat');
    const tabs = page.locator('.settings-surface .chat-tabs');
    const tab = (index: number) => tabs.getByRole('tab').nth(index);
    const current = page.locator('[data-chat-session]');
    const editor = current.getByRole('combobox', { name: 'Message the agent' });
    await expect(editor).toBeEditable();
    const original = await current.getAttribute('data-chat-session');
    await tabs.getByRole('button', { name: 'New chat tab', exact: true }).click();
    await expect(current).not.toHaveAttribute('data-chat-session', original!);
    const origin = await current.getAttribute('data-chat-session');
    await expect(tabs.getByRole('tab')).toHaveCount(2);
    await editor.fill('This text belongs to the second tab');
    const send = current.getByRole('button', { name: 'Send message', exact: true });
    try {
      await send.click();
      await expect.poll(() => submitted).toEqual({ text: 'This text belongs to the second tab', session: origin });
      await tab(0).click();
      await expect(current).toHaveAttribute('data-chat-session', original!);
      await editor.fill('Preserve this draft in the first tab');
    } finally {
      release();
    }
    await expect(send).toBeEnabled();
    await expect(editor).toHaveValue('Preserve this draft in the first tab');
    await tab(1).click();
    await expect(current).toHaveAttribute('data-chat-session', origin!);
    await expect(editor).toHaveValue('');
    await tab(0).click();
    await expect(current).toHaveAttribute('data-chat-session', original!);
    await expect(editor).toHaveValue('Preserve this draft in the first tab');
  });
}
