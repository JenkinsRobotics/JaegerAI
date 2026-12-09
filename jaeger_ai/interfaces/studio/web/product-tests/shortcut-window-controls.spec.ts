import { expect, inventoryControls, test } from './audit-fixture';

for (const width of [390, 565, 1440]) {
  test(`Keyboard and windows opens the three conversation surfaces at ${width}px`, async ({ page, context }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    const sends: string[] = [];
    await context.route('**/api/chat', route => {
      if (route.request().method() === 'POST') {
        sends.push(route.request().url());
        return route.abort();
      }
      return route.continue();
    });
    await page.goto('/#shortcuts');
    const panel = page.locator('.settings-page');
    const floating = panel.getByRole('button', { name: 'Open Floating Input', exact: true });
    const report = [{ route: 'shortcuts', frame: '/', state: 'Windows launch controls', controls: await inventoryControls(panel) }];
    const surfaces = [
      [floating, 'floating', 'Floating message'],
      [panel.getByRole('link', { name: 'Open Quick Ask ↗', exact: true }), 'quick', 'Message the agent'],
      [panel.getByRole('link', { name: 'Open Rich TUI ↗', exact: true }), 'tui', 'Rich TUI message'],
    ] as const;
    for (const [launch, surface, composer] of surfaces) {
      const opener = page.waitForEvent('popup');
      await launch.click();
      const popup = await opener;
      try {
        await expect(popup).toHaveURL(new RegExp('[?&]surface=' + surface + '$'));
        await expect(popup.getByLabel(composer, { exact: true })).toBeEditable();
      } finally {
        await popup.close();
      }
    }
    let nativeLaunches = 0;
    await page.exposeFunction('fixtureOpenFloating', () => { nativeLaunches++; });
    await page.evaluate(() => {
      const openFloating = (window as Window & { fixtureOpenFloating?: () => Promise<void> }).fixtureOpenFloating;
      Object.defineProperty(window, 'pywebview', { configurable: true, value: { api: { open_floating: openFloating } } });
    });
    await floating.click();
    await expect.poll(() => nativeLaunches).toBe(1);
    expect(sends).toEqual([]);
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', 'shortcuts');
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
