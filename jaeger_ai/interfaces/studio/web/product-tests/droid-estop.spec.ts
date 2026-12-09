import { expect, test } from './audit-fixture';

for (const width of [390, 565, 1440]) {
  test(`Droid Emergency Stop can latch and retry independently of a slow request at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    let latched = false;
    let failLatch = true;
    let failRelease = true;
    let holdPower = false;
    let heldPowerReads = 0;
    let staleSafetyRead = false;
    let finishLook!: () => void;
    let finishLatch!: () => void;
    let finishPower!: () => void;
    let finishStaleSafety!: () => void;
    const lookPending = new Promise<void>(resolve => { finishLook = resolve; });
    const latchPending = new Promise<void>(resolve => { finishLatch = resolve; });
    const powerPending = new Promise<void>(resolve => { finishPower = resolve; });
    const staleSafetyPending = new Promise<void>(resolve => { finishStaleSafety = resolve; });
    const commands: { active: boolean; reason: string }[] = [];
    await page.route('**/v1/droid/status', route => route.fulfill({ json: { awake: false, estop_latched: latched } }));
    await page.route('**/v1/safety', async route => {
      const reply = { ok: true, estop_engaged: latched, armed: false };
      if (holdPower && !staleSafetyRead) {
        staleSafetyRead = true;
        await staleSafetyPending;
      }
      await route.fulfill({ json: reply }).catch(() => {});
    });
    await page.route('**/v1/droid/look', async route => {
      await lookPending;
      await route.fulfill({ json: { ok: true, observation: 'Synthetic camera response' } });
    });
    await page.route('**/v1/power', async route => {
      if (holdPower) {
        heldPowerReads++;
        await powerPending;
      }
      await route.fulfill({ json: { ok: true, tier: 'normal' } });
    });
    await page.route('**/v1/system/estop', async route => {
      const payload = route.request().postDataJSON();
      commands.push(payload);
      if (payload.active && failLatch) return route.fulfill({ status: 503, json: { ok: false, error: 'Fixture latch unavailable' } });
      if (!payload.active && failRelease) return route.fulfill({ status: 403, json: { ok: false, error: 'Fixture release declined' } });
      if (payload.active) await latchPending;
      latched = payload.active;
      await route.fulfill({ json: { ok: true, resources: { estop_active: latched }, safety: { estop_engaged: latched, armed: false } } });
    });

    await page.goto('/#droid');
    const look = page.getByRole('button', { name: 'What Am I Holding?', exact: true });
    const stop = page.getByRole('button', { name: 'Emergency Stop (Latch)', exact: true });
    const release = page.getByRole('button', { name: 'Release E-Stop', exact: true });
    const arm = page.getByRole('button', { name: 'Arm Motion', exact: true });
    const notice = (message: string) => page.getByRole('status').filter({ hasText: message });
    await expect(page.getByText('Safety Supervisor', { exact: true })).toBeVisible();
    const looking = page.waitForRequest(request => request.url().endsWith('/v1/droid/look') && request.method() === 'POST');
    try {
      await look.click();
      await looking;
      await expect(look).toBeDisabled();
      await expect(stop).toBeEnabled({ timeout: 1500 });
      holdPower = true;
      await expect.poll(() => heldPowerReads).toBeGreaterThan(0);
      await expect.poll(() => staleSafetyRead).toBe(true);

      await stop.click();
      await expect(notice('Fixture latch unavailable')).toBeVisible();
      await expect(release).toBeHidden();
      await expect(stop).toBeEnabled();
      failLatch = false;
      await stop.click();
      await expect.poll(() => commands.length).toBe(2);
      await expect(stop).toBeDisabled();
      await expect(arm).toBeDisabled();
      finishLatch();
      await expect(notice('Durable E-Stop latched')).toBeVisible();
      await expect(release).toBeVisible();
      await expect(release).toBeDisabled();
      await expect(arm).toBeHidden();
      await expect(look).toBeDisabled();

      finishStaleSafety();
      finishLook();
      await expect(look).toBeEnabled();
      await expect(notice('Durable E-Stop latched')).toBeVisible();
      await release.click();
      await expect(notice('Fixture release declined')).toBeVisible();
      await expect(arm).toBeHidden();
      failRelease = false;
      await release.click();
      await expect(notice('remain DISARMED')).toBeVisible();
      await expect(arm).toBeVisible();
    } finally {
      finishLook();
      finishLatch();
      finishPower();
      finishStaleSafety();
    }
    await expect(arm).toBeVisible();
    expect(commands).toEqual([
      { active: true, reason: 'studio_droid_tab' },
      { active: true, reason: 'studio_droid_tab' },
      { active: false, reason: 'studio_operator_release' },
      { active: false, reason: 'studio_operator_release' },
    ]);
  });
}
