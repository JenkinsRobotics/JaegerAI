import { expect, inventoryControls, nativeFeature, selectAuditedOption, test } from './audit-fixture';

const groups = [
  ['Core', ['General', 'Appearance', 'Profile & Identity']],
  ['Safety & Autonomy', ['Permissions & Safety', 'Autonomy & Governor']],
  ['Models & Embodiment', ['Models & JEV', 'Voice & Droid', 'Avatar']],
  ['Connections & System', ['Browser & Vault', 'Remote Devices', 'Notifications & Channels', 'Connections (MCP)', 'Import from Agents', 'System Health']],
] as const;

for (const route of ['ai-settings', 'ai-settings-settings']) for (const width of [390, 565, 1440]) {
  test(`embedded Settings filters and opens every category on ${route} at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    await page.route(url => url.pathname.endsWith('/v1/skills/importers'), request => request.fulfill({
      json: { ok: true, sources: [{ source: 'fixture-audit', name: 'Fixture Agent', skill_count: 1 }] },
    }));
    await page.goto(`/#${route}`);
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', route);
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const nav = frame.getByRole('navigation', { name: 'Settings categories' });
    const list = nav.locator('.jg-settings-groups');
    const filter = nav.getByRole('button', { name: 'Filter settings categories' });
    const group = nav.getByRole('combobox', { name: 'Category group' });
    const menu = nav.locator('.jg-category-toggle');
    const search = nav.getByRole('searchbox', { name: 'Search settings' });
    await filter.click();
    const framePath = await nav.evaluate(() => location.pathname + location.search);
    const compact = await menu.isVisible();
    const results = [];
    const report = [];
    try {
      for (const [groupName, categories] of groups) {
        await selectAuditedOption(group, groupName);
        await expect(list.getByRole('button')).toHaveCount(categories.length, { timeout: 2500 });
        for (const category of categories) {
          if (compact && await menu.getAttribute('aria-expanded') !== 'true') await menu.click();
          await list.getByRole('button', { name: category, exact: true }).click();
          const panel = frame.getByRole('region', { name: category, exact: true });
          await expect(panel).toBeVisible();
          report.push({ route, frame: framePath, state: `category: ${category}`, controls: await inventoryControls(panel) });
          if (compact) {
            await expect(menu).toHaveAttribute('aria-expanded', 'false');
            await expect(menu).toBeFocused({ timeout: 2500 });
          }
          results.push({ route, category, group: groupName, width, opened: true });
        }
      }
      await selectAuditedOption(group, 'All');
      await search.fill('no matching category in audit');
      await expect(frame.getByRole('status').filter({ hasText: /No settings match/ })).toBeVisible();
      await search.fill('foreground font');
      await expect(list.getByRole('button')).toHaveCount(1);
      await list.getByRole('button', { name: 'Appearance', exact: true }).click();
      await expect(frame.getByRole('region', { name: 'Appearance', exact: true })).toBeVisible();
      await search.clear();
      await filter.click();
      await expect(group).toHaveCount(0);
    } finally {
      await info.attach('embedded-settings-category-results', { body: JSON.stringify(results), contentType: 'application/json' });
      await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
    }
  });
}
