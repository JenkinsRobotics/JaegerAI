import { expect, inventoryControls, nativeFeature, test } from './audit-fixture';

for (const width of [390, 565, 1440]) {
  test(`embedded Droid Emergency Stop works during a pending wake at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    let latched = false;
    let rejectStop = true;
    let releaseWake!: () => void;
    const wakeGate = new Promise<void>(resolve => { releaseWake = resolve; });
    const commands: unknown[] = [];
    await page.route('**/v1/droid/status', route => route.fulfill({ json: { sleeping: true, camera: 'parked', estop_active: latched } }));
    await page.route('**/v1/system/resources', route => route.fulfill({ json: { resources: { estop_active: latched } } }));
    await page.route('**/v1/droid/wake', async route => {
      await wakeGate;
      await route.fulfill({ json: { ok: true, sleeping: false, camera: 'ready', estop_active: false } });
    });
    await page.route('**/v1/system/estop', route => {
      const command = route.request().postDataJSON();
      commands.push(command);
      if (command.active && rejectStop) {
        rejectStop = false;
        return route.fulfill({ status: 503, json: { ok: false, error: 'Safety supervisor unavailable.' } });
      }
      latched = command.active;
      return route.fulfill({ json: { ok: true, resources: { estop_active: latched } } });
    });

    await page.goto('/#ai-droid');
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const droid = nativeFeature(page);
    const panel = droid.locator('.jg-droid-panel');
    const frame = await panel.evaluate(() => location.pathname + location.search);
    const wake = droid.getByRole('button', { name: 'Wake Droid', exact: true });
    const mode = droid.getByRole('switch', { name: /Droid Mode:/ });
    const stop = droid.getByRole('button', { name: 'Trigger Emergency Stop', exact: true });
    const release = droid.getByRole('button', { name: 'Release Emergency Stop', exact: true });
    const report = [{ route: 'ai-droid', frame, state: 'page: Embedded Droid safety ready', controls: await inventoryControls(panel) }];
    await expect(mode).toHaveAttribute('aria-checked', 'false');
    const started = page.waitForRequest(request => request.url().endsWith('/v1/droid/wake'));
    const completed = page.waitForResponse(response => response.url().endsWith('/v1/droid/wake'));
    try {
      await wake.click();
      await started;
      await expect(wake).toBeDisabled();
      await expect(stop).toBeEnabled();
      await stop.click();
      await expect(droid.getByText('Safety supervisor unavailable.', { exact: true })).toBeVisible();
      await expect(stop).toBeEnabled();
      await expect(release).toHaveCount(0);
      await stop.click();
      await expect(release).toBeVisible();
      await expect(droid.getByRole('status').filter({ hasText: 'Emergency Stop latched.' })).toBeVisible();
      report.push({ route: 'ai-droid', frame, state: 'page: Embedded Droid safety latched', controls: await inventoryControls(panel) });
    } finally {
      releaseWake();
    }
    expect((await completed).ok()).toBe(true);
    await expect(mode).toHaveAttribute('aria-checked', 'false');
    await expect(release).toBeVisible();
    await expect(wake).toBeDisabled();
    await release.click();
    await expect(stop).toBeVisible();
    await expect(wake).toBeEnabled();
    await expect(mode).toHaveAttribute('aria-checked', 'false');
    expect(commands).toEqual([
      { active: true, reason: 'ui_operator_button' },
      { active: true, reason: 'ui_operator_button' },
      { active: false, reason: 'ui_operator_button' },
    ]);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
