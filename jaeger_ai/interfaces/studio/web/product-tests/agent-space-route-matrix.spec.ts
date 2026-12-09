import { expect, inventoryControls, nativeFeature, test } from './audit-fixture';

const destinations = [
  ['Work board', 'board'], ['Agent OEE', 'efficiency'], ['Files', 'workspace'],
  ['Tasks', 'tasks'], ['Goals', 'goals'], ['Sub-agents', 'subagents'],
  ['Autonomy', 'cadence'], ['Proposals', 'proposals'],
] as const;
const inline = new Set(['workspace', 'tasks', 'goals']);

for (const route of ['config-board', 'config-cadence', 'config-proposals']) for (const width of [390, 565, 1440]) {
  test(`Agent space refresh reloads data on ${route} at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto(`/#${route}`);
    const refresh = page.getByRole('button', { name: 'Refresh Agent space', exact: true });
    await expect(refresh).toBeEnabled();
    const response = page.waitForResponse(result => new URL(result.url()).pathname === '/api/workspace/work');
    await refresh.click();
    expect((await response).ok()).toBe(true);
    await expect(refresh).toBeEnabled();
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', route);
  });
}

for (const route of ['board', 'efficiency', 'tasks', 'goals', 'cadence', 'proposals']) for (const width of [390, 565, 1440]) {
  test(`each Agent space navigation control works from ${route} at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    await page.goto(`/#${route}`);
    const shell = page.locator('[data-studio-route]');
    const nav = page.getByRole('navigation', { name: 'Agent space views' });
    await expect(shell).toHaveAttribute('data-studio-route', route);
    await expect(nav).toBeVisible();
    const space = page.locator('.page-body .workspace');
    const report = [{ route, frame: '/', state: 'page: Agent space nav', controls: await inventoryControls(space) }];

    if (route !== 'efficiency') {
      const refresh = space.getByRole('button', { name: 'Refresh Agent space', exact: true });
      const response = page.waitForResponse(result => new URL(result.url()).pathname === '/api/workspace/work');
      await refresh.click();
      expect((await response).ok()).toBe(true);
      await expect(refresh).toBeEnabled();
    }

    for (const [label, destination] of destinations) {
      const stayOnRoute = inline.has(route) && inline.has(destination);
      const button = nav.getByRole('button', { name: label, exact: true });
      await button.click();
      await expect(shell).toHaveAttribute('data-studio-route', stayOnRoute ? route : destination);
      if (destination === 'subagents') {
        await expect(page.locator('.page-body .ai-feature iframe')).toHaveCount(0);
        await expect(nativeFeature(page)).toBeVisible();
      } else {
        await expect(button).toHaveAttribute('aria-current', 'page');
        if (destination === 'workspace') await expect(space.getByRole('searchbox', { name: 'Search the workspace' })).toBeVisible();
        if (destination === 'tasks') await expect(space.getByRole('textbox', { name: 'Agent task' })).toBeVisible();
        if (destination === 'goals') await expect(space.getByRole('button', { name: 'New goal', exact: true })).toBeVisible();
      }
      if (!stayOnRoute && destination !== route) {
        await page.goBack();
        await expect(shell).toHaveAttribute('data-studio-route', route);
      }
    }
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
