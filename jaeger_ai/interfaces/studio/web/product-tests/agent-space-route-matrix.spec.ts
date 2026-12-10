import { expect, test } from './audit-fixture';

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
