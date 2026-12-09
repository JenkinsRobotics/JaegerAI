import { expect, inventoryControls, nativeFeature, selectAuditedOption, test } from './audit-fixture';

for (const width of [390, 565, 1440]) {
  test(`Agent space opens each destination and uses its own controls outside Settings at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const report = [];
    await page.goto('/#board');
    let route = 'board';
    const shell = page.locator('[data-studio-route]');
    const nav = page.getByRole('navigation', { name: 'Agent space views' });
    const choose = async (label: string, destination: string, selection = true) => {
      await expect(nav).toBeVisible();
      report.push({ route, frame: '/', state: `Agent space views before choosing ${label}`, controls: await inventoryControls(nav) });
      const button = nav.getByRole('button', { name: label, exact: true });
      await button.click();
      await expect(shell).toHaveAttribute('data-studio-route', destination);
      if (selection) await expect(button).toHaveAttribute('aria-current', 'page');
      route = destination;
    };
    await choose('Files', 'workspace');
    await choose('Tasks', 'workspace');
    await expect(page.getByRole('textbox', { name: 'Agent task' })).toBeVisible();
    await choose('Goals', 'workspace');
    await expect(page.getByRole('button', { name: 'New goal' })).toBeVisible();
    await choose('Work board', 'board');
    await choose('Autonomy', 'cadence');
    await choose('Proposals', 'proposals');
    await choose('Sub-agents', 'subagents', false);
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    await expect(nativeFeature(page)).toBeVisible();
    await page.goto('/#board');
    route = 'board';
    await choose('Agent OEE', 'efficiency');
    const period = page.getByRole('combobox', { name: 'OEE time window' });
    await expect(period).toHaveValue('24');
    const heading = page.locator('.oee-heading');
    report.push({ route, frame: '/', state: 'Agent OEE time window', controls: await inventoryControls(heading) });
    for (const hours of [1, 168, 24]) {
      const response = page.waitForResponse(result => result.url().endsWith('/api/work/metrics')
        && result.request().postDataJSON()?.hours === hours);
      await selectAuditedOption(period, String(hours));
      expect((await response).ok()).toBe(true);
    }
    await page.goto('/#config-board');
    await expect(shell).toHaveAttribute('data-studio-route', 'config-board');
    await expect(page.getByRole('searchbox', { name: 'Search board' })).toBeVisible();
    await expect(nav).toBeHidden();
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
