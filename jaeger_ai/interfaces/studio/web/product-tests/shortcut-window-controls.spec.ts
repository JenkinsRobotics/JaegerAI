import { expect, inventoryControls, selectAuditedOption, test } from './audit-fixture';

for (const width of [390, 565, 1440]) {
  test(`Changing the app icon sends only the saved appearance at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    const settings = await (await page.request.get('/api/settings')).json();
    const initial = { ...settings.appearance };
    let saved = false;
    await page.route('**/api/settings', route => route.fulfill({ json: settings }));
    await page.route('**/api/identity', route => route.fulfill({ json: [
      { id: 'legacy', name: 'Original icon', provider: 'fixture', slots: ['app'] },
      { id: 'audit-app-icon', name: 'Fixture app icon', provider: 'fixture', slots: ['app'] },
    ] }));
    await page.route('**/api/appearance', route => {
      expect(route.request().postDataJSON()).toEqual({ ...initial, app_icon: 'audit-app-icon' });
      settings.appearance = route.request().postDataJSON();
      saved = true;
      return route.fulfill({ json: { ok: true } });
    });
    await page.goto('/#appearance');
    const panel = page.locator('.settings-page');
    const pick = panel.getByRole('button', { name: 'Fixture app icon', exact: true });
    await pick.click();
    await expect(pick).toHaveAttribute('aria-pressed', 'true');
    expect(saved).toBe(false);
    await panel.getByRole('button', { name: 'Save appearance', exact: true }).click();
    await expect(page.getByText('Appearance saved. The desktop icon and menu update automatically.')).toBeVisible();
    expect(saved).toBe(true);
    await page.reload();
    await expect(pick).toHaveAttribute('aria-pressed', 'true');
  });
}

for (const width of [390, 565, 1440]) {
  test(`Menu bar appearance and Floating Input work at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    const settings = await (await page.request.get('/api/settings')).json();
    const appearances: unknown[] = [];
    await page.route('**/api/settings', route => route.fulfill({ json: settings }));
    await page.route('**/api/identity', route => route.fulfill({ json: [
      { id: 'legacy', name: 'Original icon', provider: 'fixture', slots: ['menu'] },
      { id: 'audit-menu-icon', name: 'Fixture icon', provider: 'fixture', slots: ['menu'] },
    ] }));
    await page.route('**/api/appearance', route => {
      const appearance = route.request().postDataJSON();
      appearances.push(appearance);
      settings.appearance = appearance;
      return route.fulfill({ json: { ok: true } });
    });

    await page.goto('/#menubar');
    const panel = page.locator('.settings-page');
    await selectAuditedOption(panel.getByRole('combobox', { name: 'Menu icon' }), 'audit-menu-icon');
    const layout = panel.getByRole('combobox', { name: /Left-click menu/ });
    for (const option of ['classic', 'control_center', 'compact']) await selectAuditedOption(layout, option);
    await expect(panel.locator('iframe[title]')).toHaveAttribute('src', /preview=1&style=compact$/);
    await panel.getByRole('button', { name: 'Save appearance' }).click();
    await expect(page.getByText('Appearance saved. The desktop icon and menu update automatically.')).toBeVisible();
    expect(appearances).toEqual([expect.objectContaining({ menu_icon: 'audit-menu-icon', menu_style: 'compact' })]);
    await page.reload();
    await expect(layout).toHaveValue('compact');
    await expect(panel.getByRole('combobox', { name: 'Menu icon' })).toHaveValue('audit-menu-icon');

    const [popup] = await Promise.all([
      page.waitForEvent('popup'), panel.getByRole('button', { name: 'Open Floating Input', exact: true }).click(),
    ]);
    try {
      await expect(popup).toHaveURL(/\?surface=floating$/);
      await expect(popup.getByLabel('Floating message', { exact: true })).toBeEditable();
    } finally {
      await popup.close();
    }
  });
}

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
