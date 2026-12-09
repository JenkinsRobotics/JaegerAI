import { expect, inventoryControls, test } from './audit-fixture';

for (const [route, kind, path] of [
  ['scenes', 'scene', 'scenes/receipt_fixture.scene'],
  ['sequences', 'mscript', 'assets/mscripts/receipt_fixture.mscript'],
] as const) for (const width of [390, 565, 1440]) {
  test(`Editor checks the current draft and only accepts a matching save receipt on ${route} at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    let checks = 0;
    const posts: unknown[] = [];
    let savedText = '';
    let release!: () => void;
    const held = new Promise<void>(resolve => { release = resolve; });
    await page.route('**/texts', request => request.fulfill({ json: savedText ? [{ path, kind }] : [] }));
    await page.route('**/texts/check', async request => {
      switch (++checks) {
        case 1: return request.fulfill({ json: { ok: true } });
        case 2:
          await held;
          return request.fulfill({ json: { problem: 'Delayed result for the previous draft' } }).catch(() => {});
        default: return request.fulfill({ json: { problem: '' } });
      }
    });
    await page.route('**/texts/file', request => {
      const body = request.request().postDataJSON();
      posts.push(body);
      if (posts.length === 1) return request.fulfill({ json: { path: '/fixture/wrong-file', kind } });
      savedText = body.text;
      return request.fulfill({ json: { path, kind } });
    });
    await page.goto('/#' + route);
    const shell = page.locator('[data-studio-route]');
    const editor = page.locator('.asset-editor');
    await expect(shell).toHaveAttribute('data-studio-route', route);
    const initial = editor.getByRole('button', { name: `${kind} · 0`, exact: true });
    await expect(initial).toBeVisible();
    const report = [{ route, frame: '/', state: 'Empty editor with New and kind controls', controls: await inventoryControls(editor) }];
    await initial.click();
    const name = editor.getByRole('textbox', { name: `New ${kind} name`, exact: true });
    await name.fill('Receipt fixture');
    await editor.getByRole('button', { name: 'New', exact: true }).click();
    const draft = editor.getByRole('textbox', { name: path, exact: true });
    const original = await draft.inputValue();
    const check = editor.getByRole('button', { name: 'Check', exact: true });
    const save = editor.getByRole('button', { name: 'Save', exact: true });
    const notice = editor.getByRole('status');
    await check.click();
    await expect(notice).toHaveText('The server did not return a validation result.', { timeout: 2500 });

    try {
      await check.click();
      await expect.poll(() => checks).toBe(2);
      const cancelled = page.waitForEvent('requestfailed', request => request.url().endsWith('/texts/check'));
      const updated = original + '\n';
      await draft.fill(updated);
      expect((await cancelled).failure()?.errorText).toContain('ERR_ABORTED');
      await check.click();
      await expect(notice).toHaveText('This file is sound.');
    } finally {
      release();
    }
    await save.click();
    await expect(notice).toHaveText('The server did not confirm saving this file.');
    await expect(draft).toHaveValue(original + '\n');
    await expect(save).toBeEnabled();
    await page.reload();
    await expect(draft).toHaveValue(original + '\n');
    await save.click();
    await expect(notice).toHaveText('Saved.');
    await expect(save).toBeDisabled();
    expect(posts).toEqual(Array.from({ length: 2 }, () => ({
      path, text: original + '\n', create_only: true,
    })));
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
