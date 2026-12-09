import { expect, test } from './audit-fixture';

for (const width of [390, 565, 1440]) test(`saved facts can be searched, edited and forgotten at ${width}px in the temporary Gateway`, async ({ page }) => {
  await page.setViewportSize({ width, height: 900 });
  await page.goto('/#memory');
  const key = page.getByRole('textbox', { name: 'Key', exact: true });
  const value = page.getByRole('textbox', { name: 'Value', exact: true });
  const save = page.getByRole('button', { name: 'Save fact' });
  const filter = page.getByRole('searchbox', { name: 'Filter items' });
  const name = `ui_audit_fact_${width}`;
  const row = page.locator('.list-row').filter({ hasText: name });
  await expect(save).toBeDisabled();
  await key.fill(name);
  await value.fill('first synthetic value');
  await save.click();
  await expect(row).toContainText('first synthetic value');
  await filter.fill('missing fixture fact');
  await expect(row).toHaveCount(0);
  await filter.fill('first synthetic');
  await expect(row).toBeVisible();
  await row.getByRole('button', { name: 'Edit', exact: true }).click();
  await expect(key).toHaveValue(name);
  await expect(value).toHaveValue('first synthetic value');
  await value.fill('updated synthetic value');
  await filter.clear();
  await save.click();
  await expect(row).toContainText('updated synthetic value');
  await page.reload();
  await expect(row).toContainText('updated synthetic value');
  await row.getByRole('button', { name: 'Forget', exact: true }).click();
  await expect(row).toHaveCount(0);
  const response = await page.request.get('/api/memory');
  expect(await response.json()).not.toHaveProperty(name);
});

for (const width of [390, 565, 1440]) test(`Diagnostics handles a busy selfcheck, a failed request and a clean retry at ${width}px`, async ({ page }) => {
  let run = 0;
  let finish!: () => void;
  const first = new Promise<void>(resolve => { finish = resolve; });
  await page.route('**/api/diagnostics', async route => {
    run++;
    if (run === 1) {
      await first;
      return route.fulfill({ status: 503, json: { error: 'Fixture runner unavailable.' } });
    }
    const ok = run === 3;
    return route.fulfill({ json: { ok, checks: [{ name: 'Fixture adapter', ok, detail: ok ? 'Adapter ready.' : 'Adapter unavailable.', count: 1 }] } });
  });
  await page.setViewportSize({ width, height: 900 });
  await page.goto('/#diagnostics');
  const start = page.getByRole('button', { name: 'Run selfcheck' });
  await start.click();
  try {
    await expect(page.getByRole('button', { name: 'Checking…' })).toBeDisabled();
  } finally {
    finish();
  }
  await expect(page.getByRole('alert').filter({ hasText: 'Fixture runner unavailable.' })).toBeVisible();
  await start.click();
  await expect(page.getByRole('status').filter({ hasText: 'Some checks need attention.' })).toBeVisible();
  await expect(page.getByText('Adapter unavailable.', { exact: true })).toBeVisible();
  await start.click();
  await expect(page.getByRole('status').filter({ hasText: 'All checks passed.' })).toBeVisible();
  await expect(page.getByText('Adapter ready.', { exact: true })).toBeVisible();
  expect(run).toBe(3);
});
