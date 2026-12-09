import { readFile } from 'node:fs/promises';
import { confirmAuditedSelection, expect, inventoryControls, openSettings, selectAuditedOption, test } from './audit-fixture';

for (const route of ['ai-settings', 'ai-settings-settings']) for (const width of [390, 565, 1440]) {
  test(`Appearance saves, exports and restores themes on ${route} at ${width}px`, async ({ page }, info) => {
    await page.emulateMedia({ colorScheme: 'light' });
    await page.addInitScript(() => Object.defineProperty(navigator, 'clipboard', {
      value: {
        writeText: async (value: string) => sessionStorage.setItem('auditTheme', value),
      },
    }));
    const panel = await openSettings(page, route, width, 'Appearance');
    const frame = await panel.evaluate(() => location.pathname + location.search);
    const report = [{ route, frame, state: 'category: Appearance', controls: await inventoryControls(panel) }];
    for (const mode of ['Dark', 'System', 'Light']) {
      const button = panel.getByRole('button', { name: `${mode} mode` });
      await button.click();
      await expect(button).toHaveAttribute('aria-pressed', 'true');
      await expect(page.locator('html')).toHaveAttribute('data-theme', mode === 'Dark' ? 'dark' : 'light');
    }
    const font = panel.getByRole('combobox', { name: 'Font' });
    const accent = panel.getByRole('combobox', { name: 'Accent' });
    const colorTheme = panel.getByRole('combobox', { name: 'Color theme' });
    const advanced = panel.locator('summary').filter({ hasText: /^Advanced$/ });
    await advanced.click();
    await expect(colorTheme).toBeVisible();
    report.push({ route, frame, state: 'Appearance advanced open', controls: await inventoryControls(panel) });
    await selectAuditedOption(colorTheme, 'dark');
    await expect(panel.getByRole('button', { name: 'Dark mode' })).toHaveAttribute('aria-pressed', 'true');
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
    await selectAuditedOption(colorTheme, 'light');
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
    await advanced.click();
    await expect(colorTheme).toBeHidden();
    for (const choice of ['White', 'Green', 'Blue']) await selectAuditedOption(accent, choice);
    for (const choice of ['Serif', 'Monospace']) await selectAuditedOption(font, choice);
    const background = panel.getByLabel('Background', { exact: true });
    const foreground = panel.getByLabel('Foreground', { exact: true });
    await background.fill('#f5eae0');
    await foreground.fill('#171717');
    await confirmAuditedSelection(background, '#f5eae0');
    await confirmAuditedSelection(foreground, '#171717');
    await foreground.fill('#f5eae0');
    await expect(panel.getByRole('status').filter({ hasText: /Low-contrast/ })).toBeVisible();
    await foreground.fill('#171717');
    const saved = { mode: 'Light', theme: 'Jaeger', accent: 'Blue', font: 'Monospace', background: '#f5eae0', foreground: '#171717' };
    await panel.getByRole('button', { name: 'Copy theme' }).click();
    await expect(panel.getByRole('status').filter({ hasText: 'Theme copied' })).toBeVisible();
    expect(await panel.evaluate(() => JSON.parse(sessionStorage.getItem('auditTheme')!))).toEqual(saved);
    const pendingDownload = page.waitForEvent('download');
    await panel.getByRole('link', { name: 'Download theme' }).click();
    const download = await pendingDownload;
    expect(download.suggestedFilename()).toBe('jaeger-theme.json');
    expect(JSON.parse(await readFile((await download.path())!, 'utf8'))).toEqual(saved);
    await page.reload();
    await openSettings(page, route, width, 'Appearance');
    await expect(panel.getByRole('button', { name: 'Light mode' })).toHaveAttribute('aria-pressed', 'true');
    await expect(font).toHaveValue('Monospace');
    await expect(background).toHaveValue('#f5eae0');
    await panel.getByRole('button', { name: 'Restore theme defaults' }).click();
    await expect(font).toHaveValue('System');
    await expect(accent).toHaveValue('Theme default');
    await expect(background).toHaveValue('#eef0f4');
    await expect(foreground).toHaveValue('#111827');
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });

  test(`Profile & Identity recovers and saves only loaded data on ${route} at ${width}px`, async ({ page }, info) => {
    let identity = {
      owner_name: 'Fixture Owner', ai_name: 'Fixture Assistant', unit_id: 'FIX-01',
      voice_id: 'af_heart', personality: 'Direct', mission: 'Make local audit results readable.',
    };
    let readOffline = true;
    let writeOffline = true;
    const writes = [];
    await page.route(url => url.pathname.endsWith('/v1/identity'), async request => {
      if (request.request().method() === 'PUT') {
        if (writeOffline) return request.abort('connectionrefused');
        const update = request.request().postDataJSON();
        writes.push(update);
        identity = update;
        return request.fulfill({ json: { ok: true, identity } });
      }
      if (readOffline) return request.abort('connectionrefused');
      return request.fulfill({ json: { ok: true, identity, compiled_prompt: `You are ${identity.ai_name}.` } });
    });
    await page.route(url => url.pathname.endsWith('/v1/identity/owner-profile'), request => request.fulfill({
      json: { ok: true, profile: { entries: [], learning: false } },
    }));
    const panel = await openSettings(page, route, width, 'Profile & Identity');
    const frame = await panel.evaluate(() => location.pathname + location.search);
    const save = panel.getByRole('button', { name: 'Save Identity' });
    const owner = panel.getByRole('textbox', { name: 'Owner name' });
    await expect(save).toBeDisabled({ timeout: 3500 });
    await expect(owner).toBeDisabled();
    await expect(panel.getByRole('status').filter({ hasText: 'Could not load identity' })).toBeVisible();
    const report = [{ route, frame, state: 'Identity load failed', controls: await inventoryControls(panel) }];
    readOffline = false;
    await panel.getByRole('button', { name: 'Retry loading identity' }).click();
    await expect(owner).toHaveValue(identity.owner_name);
    report.push({ route, frame, state: 'category: Profile & Identity', controls: await inventoryControls(panel) });
    for (const [label, value] of [
      ['Owner name', 'Updated Owner'], ['AI name', 'Updated Assistant'], ['Unit ID', 'FIX-02'],
      ['Voice ID', 'am_adam'], ['Personality', 'Concise'], ['Mission', 'Check the whole UI.'],
    ]) await panel.getByRole('textbox', { name: label, exact: true }).fill(value);
    await save.click();
    await expect(panel.getByRole('status').filter({ hasText: 'Could not save identity' })).toBeVisible();
    await expect(owner).toHaveValue('Updated Owner');
    writeOffline = false;
    await save.click();
    await expect(panel.getByRole('status').filter({ hasText: 'Saved to' })).toBeVisible();
    expect(writes).toEqual([{
      owner_name: 'Updated Owner', ai_name: 'Updated Assistant', unit_id: 'FIX-02',
      voice_id: 'am_adam', personality: 'Concise', mission: 'Check the whole UI.',
    }]);
    await panel.locator('summary').filter({ hasText: 'Inspect compiled identity system prompt' }).click();
    await expect(panel.getByText('You are Updated Assistant.')).toBeVisible();
    await page.reload();
    await openSettings(page, route, width, 'Profile & Identity');
    await expect(owner).toHaveValue('Updated Owner');
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });

  test(`Owner profile reviews, edits, removes and clears fixture entries on ${route} at ${width}px`, async ({ page }, info) => {
    type Entry = { key: string; category: string; value: string; status: string; use_in_chat: boolean };
    let entries: Entry[] = [{ key: 'reported-entry', category: 'preferences', value: 'Review concise updates.', status: 'reported', use_in_chat: false }];
    let learning = false;
    const mutations: string[] = [];
    await page.route(url => url.pathname.endsWith('/v1/identity/owner-profile'), async request => {
      const method = request.request().method();
      if (method === 'PUT') {
        const draft = request.request().postDataJSON();
        if ('learning' in draft) {
          learning = draft.learning;
          mutations.push(`learning:${learning}`);
        } else {
          entries = [...entries.filter(entry => entry.key !== draft.key), { ...draft, status: 'confirmed' }];
          mutations.push(`save:${draft.key}`);
        }
      } else if (method === 'DELETE') {
        const query = new URL(request.request().url()).searchParams;
        if (query.get('all') === 'true') {
          entries = [];
          learning = false;
          mutations.push('clear');
        } else {
          const key = query.get('key');
          entries = entries.filter(entry => entry.key !== key);
          mutations.push(`remove:${key}`);
        }
      }
      await request.fulfill({ json: { ok: true, profile: { entries, learning } } });
    });
    const panel = await openSettings(page, route, width, 'Profile & Identity');
    const frame = await panel.evaluate(() => location.pathname + location.search);
    const review = panel.getByRole('button', { name: 'Review', exact: true });
    await expect(review).toBeVisible();
    const report = [{ route, frame, state: 'Owner profile reported entries', controls: await inventoryControls(panel) }];
    const learn = panel.getByRole('checkbox', { name: 'Learn from Main Chat' });
    await learn.click();
    await expect(learn).toBeChecked();
    await review.click();
    const key = panel.getByRole('textbox', { name: 'Profile entry key' });
    const entry = panel.getByRole('textbox', { name: 'Profile entry', exact: true });
    const save = panel.getByRole('button', { name: 'Save confirmed entry' });
    await expect(key).toHaveValue('reported-entry');
    await key.fill('INVALID KEY');
    await save.click();
    expect(await key.evaluate(input => (input as HTMLInputElement).validity.patternMismatch)).toBe(true);
    expect(mutations).toEqual(['learning:true']);
    await key.fill('reported-entry');
    await selectAuditedOption(panel.getByRole('combobox', { name: 'Profile category' }), 'routines');
    await entry.fill('Concise audit reports.');
    const share = panel.getByRole('checkbox', { name: 'Share this entry with Main Chat' });
    await share.check();
    await save.click();
    const edit = panel.getByRole('button', { name: 'Edit', exact: true });
    await expect(edit).toBeVisible();
    report.push({ route, frame, state: 'Owner profile confirmed entries', controls: await inventoryControls(panel) });
    expect(entries).toEqual([{ key: 'reported-entry', category: 'routines', value: 'Concise audit reports.', status: 'confirmed', use_in_chat: true }]);
    await edit.click();
    await expect(share).toBeChecked();
    await share.uncheck();
    await save.click();
    await expect(panel.getByText('Shared with Main Chat model')).toHaveCount(0);
    await panel.getByRole('button', { name: 'Remove', exact: true }).click();
    await expect(edit).toHaveCount(0);
    const clear = panel.getByRole('button', { name: 'Clear profile', exact: true });
    const confirm = panel.getByRole('button', { name: 'Confirm clear profile' });
    await clear.click();
    report.push({ route, frame, state: 'Owner profile clear confirmation', controls: await inventoryControls(panel) });
    await panel.getByRole('button', { name: 'Keep profile' }).click();
    await expect(confirm).toHaveCount(0);
    await clear.click();
    await confirm.click();
    await expect(learn).not.toBeChecked();
    await expect(clear).toBeDisabled();
    expect(mutations).toEqual(['learning:true', 'save:reported-entry', 'save:reported-entry', 'remove:reported-entry', 'clear']);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
