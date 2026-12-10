import { expect, inventoryControls, selectAuditedOption, test } from './audit-fixture';

for (const width of [390, 565, 1440]) {
  test(`Agent space opens each destination and uses its own controls outside Settings at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const report = [];
    await page.goto('/#board');
    let route = 'board';
    const shell = page.locator('[data-studio-route]');
    const nav = page.getByRole('navigation', { name: 'Agent space views' });
    const choose = async (section: 'Work' | 'Agents', label: string, destination: string) => {
      await page.getByRole('button', { name: section + ' section', exact: true }).click();
      const panel = page.getByLabel('Section pages').filter({ visible: true });
      report.push({ route, frame: '/', state: section + ' sidebar before choosing ' + label, controls: await inventoryControls(panel) });
      await panel.getByRole('button', { name: label, exact: true }).click();
      await expect(shell).toHaveAttribute('data-studio-route', destination);
      await expect(nav).toHaveCount(0);
      route = destination;
    };
    await expect(nav).toHaveCount(0);
    await choose('Work', 'Workspace', 'workspace');
    await expect(page.getByRole('searchbox', { name: 'Search the workspace' })).toBeVisible();
    await choose('Work', 'Tasks', 'tasks');
    await expect(page.getByRole('textbox', { name: 'Agent task' })).toBeVisible();
    await choose('Work', 'Goals', 'goals');
    await expect(page.getByRole('button', { name: 'New goal' })).toBeVisible();
    await choose('Work', 'Work board', 'board');
    await choose('Work', 'Autonomy', 'cadence');
    await expect(page.getByText('Ready-card pickup')).toBeVisible();
    await choose('Work', 'Proposals', 'proposals');
    await choose('Agents', 'Sub-agents', 'subagents');
    await expect(page.getByRole('combobox', { name: 'Filter sub-agents' })).toBeVisible();
    await choose('Agents', 'Agent OEE', 'efficiency');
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
