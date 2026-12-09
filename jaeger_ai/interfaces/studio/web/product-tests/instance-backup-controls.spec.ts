import { readFile } from 'node:fs/promises';
import { expect, inventoryControls, test } from './audit-fixture';

for (const width of [390, 565, 1440]) {
  test(`Data & storage opens its linked pages and handles settings imports and exports at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    const settings = await (await page.request.get('/api/settings')).json();
    const exported = { format: 'fixture-export', conversations: [{ title: 'Fixture chat' }] };
    const applied: unknown[] = [];
    await page.route('**/api/settings/export', request => request.fulfill({ json: exported }));
    await page.route('**/api/settings', request => {
      if (request.request().method() === 'GET') return request.fulfill({ json: settings });
      applied.push(request.request().postDataJSON());
      return request.fulfill({ json: { ok: true } });
    });
    await page.goto('/#data-settings');
    const active = page.locator('[data-studio-route]');
    const settingsPage = page.locator('.nx-main');
    const report = [{ route: 'data-settings', frame: '/', state: 'page: Data and storage', controls: await inventoryControls(settingsPage) }];
    for (const [name, target] of [
      ['History recording & context', 'runtime-settings'],
      ['Manage saved facts', 'memory'],
      ['Manage conversations', 'config-chat'],
    ]) {
      await settingsPage.getByRole('link', { name, exact: true }).click();
      await expect(active).toHaveAttribute('data-studio-route', target);
      await page.goBack({ waitUntil: 'commit' });
      await expect(active).toHaveAttribute('data-studio-route', 'data-settings');
    }
    for (const [name, fileName, expected] of [
      ['Export settings', 'jaeger-agent-settings.json', settings],
      ['Export conversation data', 'jaeger-agent-export.json', exported],
    ] as const) {
      const [download] = await Promise.all([
        page.waitForEvent('download'),
        settingsPage.getByRole('button', { name, exact: true }).click(),
      ]);
      expect(download.suggestedFilename()).toBe(fileName);
      expect(JSON.parse(await readFile(await download.path(), 'utf8'))).toEqual(expected);
    }
    const editor = settingsPage.getByRole('textbox', { name: 'Settings JSON' });
    const apply = settingsPage.getByRole('button', { name: 'Import & apply', exact: true });
    await expect(apply).toBeDisabled();
    const draft = { agent: { temperature: 0.31 } };
    await editor.fill(JSON.stringify(draft));
    report.push({ route: 'data-settings', frame: '/', state: 'page: Settings import ready', controls: await inventoryControls(apply.locator('../..')) });
    page.once('dialog', dialog => dialog.dismiss());
    await apply.click();
    await expect(editor).toHaveValue(JSON.stringify(draft));
    expect(applied).toEqual([]);
    page.once('dialog', dialog => dialog.accept());
    await apply.click();
    await expect(settingsPage.getByRole('status').filter({ hasText: 'Settings imported' })).toBeVisible();
    await expect(editor).toHaveValue('');
    expect(applied).toEqual([draft]);
    await editor.fill('{"unknown":true}');
    page.once('dialog', dialog => dialog.accept());
    await apply.click();
    await expect(settingsPage.getByRole('alert')).toContainText('Choose an exported Jaeger AI settings object.');
    await expect(settingsPage.getByRole('status').filter({ hasText: 'Settings imported' })).toHaveCount(0);
    await expect(editor).toHaveValue('{"unknown":true}');
    expect(applied).toEqual([draft]);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });

  test(`instance backup creation, review, import and restore controls at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    let failInventory = false;
    await page.route('**/api/backups', request => {
      if (!failInventory) return request.continue();
      failInventory = false;
      return request.fulfill({ status: 503, json: { error: 'Fixture backup list unavailable' } });
    });
    await page.goto('/#data-settings');
    const backup = page.locator('.settings-section').filter({ has: page.getByRole('heading', { name: 'Instance backups', exact: true }) });
    const button = (name: string) => backup.getByRole('button', { name, exact: true });
    const credentials = backup.getByRole('checkbox', { name: /^Include credentials/ });
    const file = backup.getByLabel('Import backup');
    const restore = button('Restore on next launch');
    const beforeSession = (await (await page.request.get('/api/state')).json()).session;
    const report = [{ route: 'data-settings', frame: '/', state: 'page: Instance backups', controls: await inventoryControls(backup) }];
    await expect(credentials).not.toBeChecked();
    const [created] = await Promise.all([
      page.waitForResponse(response => response.url().endsWith('/api/backups/create')),
      button('Create instance backup').click(),
    ]);
    expect(created.ok()).toBe(true);
    const { id, manifest } = await created.json();
    expect(manifest.credentials).toBe(false);
    expect(manifest.files['operator.json']).toBeTruthy();
    expect(Object.keys(manifest.files).some(path => path.startsWith('credentials/'))).toBe(false);
    expect(manifest.files['workspace/dispatcher-brief.txt']).toBeUndefined();
    await expect(backup.getByRole('status')).toHaveText('Instance backup created.');
    await expect(backup.getByText('Existing credentials will be retained.', { exact: false })).toBeVisible();

    const downloadLink = backup.locator(`a[download="jaeger-instance-${id}.zip"]`);
    const [download] = await Promise.all([page.waitForEvent('download'), downloadLink.click()]);
    expect(download.suggestedFilename()).toBe(`jaeger-instance-${id}.zip`);
    const contents = await readFile(await download.path());
    expect(contents.subarray(0, 4)).toEqual(Buffer.from([0x50, 0x4b, 3, 4]));
    const row = downloadLink.locator('../..');
    await row.getByRole('button', { name: 'Review backup', exact: true }).click();
    await expect(restore).toBeEnabled();
    report.push({ route: 'data-settings', frame: '/', state: 'page: Backup reviewed', controls: await inventoryControls(row) });
    report.push({ route: 'data-settings', frame: '/', state: 'confirm: Backup reviewed', controls: await inventoryControls(restore.locator('..')) });

    await file.setInputFiles({ name: 'invalid.zip', mimeType: 'application/zip', buffer: Buffer.from('not an archive') });
    await expect(backup.getByRole('alert')).toBeVisible();
    await expect.soft(restore).toHaveCount(0, { timeout: 2000 });
    await expect.soft(backup.getByRole('status')).toHaveCount(0, { timeout: 1500 });
    const [chooser] = await Promise.all([page.waitForEvent('filechooser'), file.click()]);
    const [uploaded] = await Promise.all([
      page.waitForResponse(response => response.url().endsWith('/api/backups/upload') && response.request().postDataJSON().finish === true),
      chooser.setFiles({ name: 'fixture.zip', mimeType: 'application/zip', buffer: contents }),
    ]);
    expect(uploaded.ok()).toBe(true);
    const { id: imported } = await uploaded.json();
    expect(imported).not.toBe(id);
    await expect(backup.getByRole('status')).toContainText('Backup uploaded and validated');
    await expect(backup.getByRole('alert')).toHaveCount(0);
    page.once('dialog', dialog => dialog.dismiss());
    await restore.click();
    expect((await (await page.request.get('/api/backups')).json()).pending).toBeNull();
    failInventory = width === 565;
    const [scheduled] = await Promise.all([
      page.waitForResponse(response => response.url().endsWith('/api/backups/restore')),
      (async () => {
        page.once('dialog', dialog => dialog.accept());
        await restore.click();
      })(),
    ]);
    expect(scheduled.ok()).toBe(true);
    expect(scheduled.request().postDataJSON()).toEqual({ id: imported });
    await expect(restore).toBeDisabled();
    const cancel = button('Cancel restore');
    await expect(cancel).toBeVisible();
    if (width === 565) {
      await expect(backup.getByRole('alert')).toContainText('Could not refresh the backup list');
      await expect(backup.getByRole('status')).toContainText('Restore scheduled');
      await expect(cancel).toBeEnabled();
      await expect(restore).toBeDisabled();
    }
    report.push({ route: 'data-settings', frame: '/', state: 'page: Restore pending', controls: await inventoryControls(cancel.locator('..')) });
    await cancel.click();
    await expect(backup.getByRole('status')).toHaveText('Scheduled restore cancelled.');
    await expect(cancel).toHaveCount(0);
    expect((await (await page.request.get('/api/backups')).json()).pending).toBeNull();
    expect((await (await page.request.get('/api/state')).json()).session).toBe(beforeSession);

    await credentials.check();
    const [withCredentials] = await Promise.all([
      page.waitForResponse(response => response.url().endsWith('/api/backups/create')),
      button('Create instance backup').click(),
    ]);
    expect(withCredentials.ok()).toBe(true);
    expect((await withCredentials.json()).manifest.credentials).toBe(true);
    await expect(backup.getByText('Contains credentials.', { exact: false })).toBeVisible();
    await credentials.uncheck();
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
