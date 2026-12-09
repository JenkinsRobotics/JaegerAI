import { confirmAuditedSelection, expect, inventoryControls, selectAuditedOption, test } from './audit-fixture';
import { SCHEMA_PAGES } from '../src/settings/catalog';

const pages = [
  ...[390, 565, 1440].map(width => ({ id: 'preferences', width })),
  ...[390, 565, 1440].map(width => ({ id: 'desktop-settings', width })),
  ...[390, 565, 1440].map(width => ({ id: 'audio-settings', width })),
  ...[390, 565, 1440].map(width => ({ id: 'avatar-settings', width })),
];

for (const { id, width } of pages) {
  test(`${id} exercises every field and sends only changed settings at ${width}px`, async ({ page }, info) => {
    const { section, fields } = SCHEMA_PAGES[id];
    const settings = await (await page.request.get('/api/settings')).json();
    const original = settings[section];
    const changes: Record<string, string | number | boolean> = {};
    const results: { field: string; value: unknown }[] = [];
    const requests: unknown[] = [];
    await page.route('**/api/settings', route => {
      if (route.request().method() === 'GET') return route.fulfill({ json: settings });
      return route.fulfill({ status: 405, json: { error: 'Use the fixture patch endpoint.' } });
    });
    await page.route('**/api/settings/patch', route => {
      const payload = route.request().postDataJSON();
      requests.push(payload);
      settings[section] = { ...settings[section], ...payload.changes[section] };
      return route.fulfill({ json: { settings, restarted: false } });
    });
    await page.setViewportSize({ width, height: 900 });
    await page.goto(`/#${id}`);
    const save = page.getByRole('button', { name: 'Save & apply', exact: true });
    const form = page.locator('.settings-fields');
    await expect(form).toBeVisible();
    await expect(save).toBeDisabled();
    const report = [{ route: id, frame: '/', state: 'default', controls: await inventoryControls(form) }];

    try {
      for (const key of fields) {
        const field = page.locator(`#setting-${section}-${key}`);
        const { tag, type } = await field.evaluate((element: HTMLInputElement) => ({ tag: element.tagName, type: element.type }));
        if (tag === 'SELECT') {
          const options = await field.locator('option').evaluateAll(items => items.map(option => (option as HTMLOptionElement).value));
          for (const value of options) {
            await selectAuditedOption(field, value);
            results.push({ field: key, value });
          }
          changes[key] = options.find(value => value !== original[key] && (key !== 'floating_input_hotkey' || value !== changes.quick_ask_hotkey))!;
          await selectAuditedOption(field, String(changes[key]));
        } else if (type === 'checkbox') {
          changes[key] = !original[key];
          await field.setChecked(Boolean(changes[key]));
          await expect(field).toBeChecked({ checked: Boolean(changes[key]) });
          results.push({ field: key, value: changes[key] });
        } else {
          changes[key] = type === 'number' ? Number(original[key]) - 1
            : type === 'color' ? '#124578' : 'audit';
          await field.fill(String(changes[key]));
          if (type === 'color') await confirmAuditedSelection(field, String(changes[key]));
          else await expect(field).toHaveValue(String(changes[key]));
          results.push({ field: key, value: changes[key] });
        }
      }
      // Native and hardware effects stay at the HTTP boundary of the fixture.
      await save.click();
      await expect(page.getByRole('status').filter({ hasText: 'Preferences saved.' })).toBeVisible();
      expect(requests).toEqual([{ changes: { [section]: changes }, expected: { [section]: original } }]);
      await expect(save).toBeDisabled();
      await page.reload();
      for (const [key, value] of Object.entries(changes)) {
        const field = page.locator(`#setting-${section}-${key}`);
        if (typeof value === 'boolean') await expect(field).toBeChecked({ checked: value });
        else await expect(field).toHaveValue(String(value));
      }
      await expect(save).toBeDisabled();
    } finally {
      await info.attach('settings-field-results', { body: JSON.stringify({ id, width, results }), contentType: 'application/json' });
      await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
    }
  });
}

test('invalid avatar resolution blocks Save until it is corrected', async ({ page }) => {
  let submitted = 0;
  await page.route('**/api/settings/patch', route => {
    submitted++;
    return route.fulfill({ status: 400, json: { error: 'An invalid resolution reached the server.' } });
  });
  await page.goto('/#avatar-settings');
  const width = page.locator('#setting-avatar-width');
  const save = page.getByRole('button', { name: 'Save & apply', exact: true });
  await width.fill('15');
  await save.click();
  await expect(width).toBeFocused();
  expect(submitted).toBe(0);
  await width.fill('');
  await save.click();
  await expect(width).toBeFocused();
  expect(submitted).toBe(0);

  await width.fill('256');
  const sent = page.waitForRequest(request => request.url().endsWith('/api/settings/patch') && request.method() === 'POST');
  await width.press('Enter');
  expect((await sent).postDataJSON().changes.avatar.width).toBe(256);
});
