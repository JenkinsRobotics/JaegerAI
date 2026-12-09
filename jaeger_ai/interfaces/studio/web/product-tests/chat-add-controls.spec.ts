import { expect, inventoryControls, test } from './audit-fixture';

for (const route of ['chat', 'config-chat']) for (const width of [390, 565, 1440]) {
  test(`chat Add menu handles text files and routes on ${route} at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => {
      localStorage.setItem('jaeger.onboarding.dismissed', '1');
      const original = Blob.prototype.text;
      let release!: () => void;
      const gate = new Promise<void>(resolve => { release = resolve; });
      Object.assign(window, { releaseAuditFile: release, holdAuditFile: false });
      Blob.prototype.text = async function () {
        if ((window as Window & { holdAuditFile?: boolean }).holdAuditFile) await gate;
        return original.call(this);
      };
    });
    await page.goto(`/#${route}`);
    const composer = page.getByRole('combobox', { name: 'Message the agent' });
    await expect(composer).toBeEditable();
    const add = page.getByRole('button', { name: 'Add to the message' });
    const dialog = page.getByRole('dialog', { name: 'Add', exact: true });
    const files = dialog.getByRole('button', { name: /^Files / });
    const attach = async (name: string, content: string) => {
      const [picker] = await Promise.all([page.waitForEvent('filechooser'), files.click()]);
      await picker.setFiles({ name, mimeType: 'text/plain', buffer: Buffer.from(content) });
    };
    await add.click();
    const report = [{ route, frame: '/', state: 'dialog: Add to the message', controls: await inventoryControls(dialog) }];
    await attach('binary.txt', 'binary\0content');
    await expect(dialog.getByRole('alert')).toContainText('is not a text file');
    await expect(composer).toHaveValue('');
    await attach('sample.txt', 'Fixture file content.');
    await expect(dialog).toBeHidden();
    await expect(composer).toHaveValue(/File sample\.txt:[\s\S]*Fixture file content/);

    await composer.clear();
    await add.click();
    await page.evaluate(() => { (window as Window & { holdAuditFile?: boolean }).holdAuditFile = true; });
    const draft = 'a'.repeat(15980);
    try {
      await attach('pending.txt', 'This attachment is larger than the space left after typing.');
      await composer.fill(draft);
    } finally {
      await page.evaluate(() => { (window as Window & { releaseAuditFile: () => void }).releaseAuditFile(); });
    }
    await expect(dialog.getByRole('alert')).toContainText('The message is full');
    await expect(composer).toHaveValue(draft);
    await composer.clear();
    await attach('large.txt', 'b'.repeat(17000));
    await expect(dialog).toBeHidden();
    const result = await composer.inputValue();
    expect(result.length).toBeLessThanOrEqual(16000);
    expect(result).toMatch(/the rest is left out\n```\n$/);
    await composer.clear();

    await add.click();
    await dialog.getByRole('button', { name: /^Tools / }).click();
    const tools = page.getByRole('dialog', { name: 'Chat tools' });
    await tools.getByRole('textbox', { name: 'Search tools' }).fill('fixture-missing-tool');
    await expect(tools.locator('input[type=checkbox]')).toHaveCount(0);
    await tools.getByRole('button', { name: 'Close chat controls' }).click();
    for (const [name, destination] of [[/^Skill /, 'skills'], [/^Memory /, 'memory'], [/^Connect an integration|^Add another/, 'integrations']] as const) {
      await add.click();
      await dialog.getByRole('button', { name }).click();
      await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', destination);
      await page.goBack();
      await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', route);
    }
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
