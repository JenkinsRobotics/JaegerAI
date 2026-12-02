import { expect, test } from '@playwright/test';
import type { Tool } from '../src/types';

test('the real registry is grouped, searchable and contained within Settings', async ({ page, request }) => {
  const tools: Tool[] = await (await request.get('/api/tools')).json();
  expect(tools.length).toBeGreaterThan(50);
  expect(new Set(tools.map(t => t.name)).size).toBe(tools.length);
  await page.goto('/#config-tools');
  await expect(page.locator('#tools-registry-heading')).toContainText(`${tools.length} of ${tools.length}`);
  await expect(page.getByRole('region', { name: 'Files & code', exact: true })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Memory & identity', exact: true })).toBeVisible();
  await expect(page.locator('.nx-dock .nx-panel-title')).toHaveText('Settings');
  await page.getByRole('searchbox', { name: 'Search tools' }).fill('files & code');
  await expect(page.locator('.tools-group')).toHaveCount(1);
  await page.getByRole('combobox', { name: 'Access', exact: true }).selectOption('read');
  await expect(page.locator('.tool-row')).toHaveCount(tools.filter(t => t.display_category === 'Files & code' && t.side_effect === 'read').length);
  await page.getByRole('searchbox', { name: 'Search tools' }).fill('not-a-real-tool-xyz');
  await expect(page.getByText('No tools match these filters.')).toBeVisible();
  await page.getByRole('button', { name: 'Clear filters' }).click();
  await expect(page.locator('.tool-row')).toHaveCount(tools.length);
  const row = page.locator('.tool-row').filter({ has: page.locator('code').filter({ hasText: /^read_file$/ }) });
  await row.locator('summary').focus();
  await page.keyboard.press('Enter');
  await expect(row.locator('.tool-description')).toBeVisible();
  await expect(row.getByText('Permission tier')).toBeVisible();
  await page.screenshot({ path: '/tmp/jaeger-tools-categories-1440.png' });
  for (const width of [700, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    const outside = await page.locator('.tools-page input, .tools-page select, .tools-page button').evaluateAll(elements => elements.filter(el => {
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0 && (r.left < 0 || r.right > innerWidth + 1);
    }).map(el => el.outerHTML));
    expect(outside).toEqual([]);
    await page.screenshot({ path: `/tmp/jaeger-tools-categories-${width}.png` });
  }
});

test('tool switches preserve preferences across global restrictions and saved reloads', async ({ page, request }) => {
  // Exercise the UI save contract without starting a model or changing real settings.
  let saved = await (await request.get('/api/settings')).json();
  saved.agent.tools_enabled = true;
  saved.agent.read_only_tools = false;
  saved.agent.disabled_tools = ['read_file'];
  const catalog: Tool[] = [
    { name: 'read_file', description: 'Read workspace files.', category: 'files', display_category: 'Files & code', side_effect: 'read', permission: 'READ_ONLY', available: true, enabled: false },
    { name: 'unclassified_tool', description: 'A custom unclassified tool.', category: 'custom', display_category: 'Other tools', side_effect: 'unclassified', permission: '', available: true, enabled: true },
    { name: 'integration_call', description: 'Call an external service.', category: 'mcp', display_category: 'Integrations & messaging', side_effect: 'external', permission: 'EXTERNAL_EFFECT', available: false, enabled: true },
  ];
  await page.route('**/api/settings', async route => {
    if (route.request().method() === 'POST') saved = route.request().postDataJSON();
    await route.fulfill({ json: saved });
  });
  await page.route('**/api/tools', route => route.fulfill({ json: catalog }));
  await page.goto('/#config-tools');
  const read = page.getByRole('checkbox', { name: 'Enable read_file', exact: true });
  const unknown = page.getByRole('checkbox', { name: 'Enable unclassified_tool', exact: true });
  await expect(read).not.toBeChecked();
  await expect(unknown).toBeChecked();
  await page.getByRole('checkbox', { name: 'Read-only tool admission', exact: true }).check();
  await expect(unknown).not.toBeChecked();
  await expect(unknown).toBeDisabled();
  await expect(read).toBeEnabled();
  await page.getByRole('combobox', { name: 'State', exact: true }).selectOption('Disabled');
  await expect(page.locator('.tool-row')).toHaveCount(2);
  await page.getByRole('combobox', { name: 'State', exact: true }).selectOption('all');
  await page.getByRole('checkbox', { name: 'Read-only tool admission', exact: true }).uncheck();
  await expect(unknown).toBeChecked();
  await page.getByRole('checkbox', { name: 'Agentic tools enabled', exact: true }).uncheck();
  await expect(read).toBeDisabled();
  await expect(unknown).not.toBeChecked();
  await page.getByRole('checkbox', { name: 'Agentic tools enabled', exact: true }).check();
  await expect(unknown).toBeChecked();
  await expect(read).not.toBeChecked();
  await read.check();
  // Operating the switch must not open the disclosure row.
  await expect(page.locator('.tool-row details[open]')).toHaveCount(0);
  await unknown.uncheck();
  await page.getByRole('button', { name: 'Save & apply', exact: true }).click();
  await expect.poll(() => saved.agent.disabled_tools).toEqual(['unclassified_tool']);
  await page.reload();
  await expect(read).toBeChecked();
  await expect(unknown).not.toBeChecked();
  await expect(page.locator('.nx-dock .nx-panel-title')).toHaveText('Settings');
  await page.getByRole('combobox', { name: 'Access', exact: true }).selectOption('unclassified');
  await expect(page.locator('.tool-row')).toHaveCount(1);
  await expect(page.locator('.tool-access')).toHaveText('Unspecified access');
  await page.getByRole('combobox', { name: 'Access', exact: true }).selectOption('all');
  await page.getByRole('combobox', { name: 'State', exact: true }).selectOption('Unavailable');
  await expect(page.locator('.tool-row')).toHaveCount(1);
  await expect(page.getByRole('checkbox', { name: 'Enable integration_call', exact: true })).toBeEnabled();
});
