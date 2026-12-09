import { expect, inventoryControls, nativeFeature, selectAuditedOption, test } from './audit-fixture';

for (const route of ['ai-settings', 'ai-settings-settings']) for (const width of [390, 565, 1440]) {
  test(`embedded Settings preferences and runtime controls work on ${route} at ${width}px`, async ({ page, context }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => {
      localStorage.setItem('jaeger.onboarding.dismissed', '1');
      Object.defineProperty(window, 'Notification', {
        value: { permission: 'default', requestPermission: async () => 'denied' },
      });
    });
    const resources = { estop_active: false, idle_life_enabled: true, idle_life_status: 'ready' };
    const requests: unknown[] = [];
    const errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    let releaseIdle!: () => void;
    const idleGate = new Promise<void>(resolve => { releaseIdle = resolve; });
    let firstLatch = true;
    let firstRelease = true;
    await page.route('**/v1/system/resources', route => route.fulfill({ json: { resources } }));
    await page.route('**/v1/system/idle-life', async route => {
      const body = route.request().postDataJSON();
      requests.push(body);
      const stale = { ...resources, idle_life_enabled: body.enabled, idle_life_status: 'paused' };
      if (!body.enabled) await idleGate;
      resources.idle_life_enabled = body.enabled;
      return route.fulfill({ json: { ok: true, resources: stale } });
    });
    await page.route('**/v1/system/estop', route => {
      const body = route.request().postDataJSON();
      requests.push(body);
      if (body.active && firstLatch) {
        firstLatch = false;
        return route.abort('connectionrefused');
      }
      if (!body.active && firstRelease) {
        firstRelease = false;
        return route.fulfill({ status: 403, json: { ok: false, error: 'Fixture requires owner release' } });
      }
      resources.estop_active = body.active;
      return route.fulfill({ json: { ok: true, resources } });
    });

    await page.goto(`/#${route}`);
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', route);
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const general = frame.getByRole('region', { name: 'General', exact: true });
    const framePath = await general.evaluate(() => location.pathname + location.search);
    const report = [{ route, frame: framePath, state: 'page: General settings', controls: await inventoryControls(general) }];
    const toggle = (name: string) => general.getByRole('switch', { name, exact: true });
    const button = (name: string) => general.getByRole('button', { name, exact: true });
    for (const name of ['Show predictions', 'Show context window usage', 'Prevent sleep while running', 'Enable permission notifications']) {
      const control = toggle(name);
      const prior = await control.getAttribute('aria-checked');
      await control.click();
      await expect(control).toHaveAttribute('aria-checked', prior === 'true' ? 'false' : 'true');
    }
    await selectAuditedOption(general.getByLabel('Send shortcut'), '⌘ / Ctrl + Enter');
    await selectAuditedOption(general.getByLabel('Turn completion notifications'), 'Never');
    await selectAuditedOption(general.getByLabel('Notification sound'), 'Silent');
    await button('Enable desktop alerts').click();
    await expect(button('denied')).toBeDisabled();
    const notices = general.getByRole('link', { name: 'View', exact: true });
    const url = await notices.getAttribute('href');
    expect(url).toContain('THIRD_PARTY_NOTICES.md');
    await context.route(url!, route => route.fulfill({ body: 'Fixture notices', contentType: 'text/html' }));
    const [popup] = await Promise.all([page.waitForEvent('popup'), notices.click()]);
    await expect(popup.getByText('Fixture notices')).toBeVisible();
    await popup.close();

    const idle = button('Pause Idle Minecraft Life');
    const trigger = button('Trigger Emergency Stop');
    const release = button('Release Emergency Stop');
    try {
      await idle.click();
      await expect.poll(() => requests.length).toBe(1);
      await expect(trigger).toBeEnabled();
      await trigger.click();
      await expect(frame.getByRole('alert')).toContainText('Could not reach the Gateway');
      await expect(trigger).toBeEnabled();
      await trigger.click();
      await expect(release).toBeVisible();
      releaseIdle();
      await expect(button('Allow Idle Minecraft Life')).toBeVisible();
      await expect(release).toBeVisible();
      await release.click();
      await expect(frame.getByRole('alert')).toContainText('Fixture requires owner release');
      await expect(release).toBeEnabled();
      await release.click();
      await expect(trigger).toBeVisible();
      await button('Allow Idle Minecraft Life').click();
      await expect(idle).toBeVisible();
    } finally {
      releaseIdle();
    }
    await page.reload();
    await expect(toggle('Show predictions')).toHaveAttribute('aria-checked', 'false');
    await expect(toggle('Show context window usage')).toHaveAttribute('aria-checked', 'false');
    await expect(toggle('Prevent sleep while running')).toHaveAttribute('aria-checked', 'true');
    await expect(toggle('Enable permission notifications')).toHaveAttribute('aria-checked', 'false');
    await expect(general.getByLabel('Send shortcut')).toHaveValue('⌘ / Ctrl + Enter');
    await expect(general.getByLabel('Turn completion notifications')).toHaveValue('Never');
    await expect(general.getByLabel('Notification sound')).toHaveValue('Silent');
    expect(requests).toEqual([
      { enabled: false },
      ...Array.from({ length: 2 }, () => ({ active: true, reason: 'ui_operator_button' })),
      ...Array.from({ length: 2 }, () => ({ active: false, reason: 'ui_operator_button' })),
      { enabled: true },
    ]);
    expect(errors).toEqual([]);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
