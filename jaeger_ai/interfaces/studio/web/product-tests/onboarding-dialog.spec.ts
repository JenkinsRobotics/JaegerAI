import { expect, inventoryControls, nativeFeature, test } from './audit-fixture';

for (const width of [390, 565, 1440]) {
  test(`first-run setup keeps keyboard focus inside the dialog at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 724 });
    await page.route('**/v1/onboarding/status', route => route.fulfill({
      json: { completed: false, droid_available: false },
    }));
    let saves = 0;
    await page.route('**/v1/onboarding/complete', route => {
      saves++;
      return route.fulfill({ json: { ok: true } });
    });
    await page.goto('/#ai-models');
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const setup = frame.getByRole('dialog', { name: 'Jaeger Day-1 Awakening Setup' });
    const skip = setup.getByRole('button', { name: 'Skip for now' });
    const library = frame.locator('button[role="tab"]').filter({ hasText: 'Library' });
    const isFocusInSetup = () => setup.evaluate(dialog => dialog.contains(dialog.ownerDocument.activeElement));

    await expect(setup).toBeVisible();
    await expect(skip).toBeFocused();
    await library.waitFor({ state: 'attached' });
    await library.focus();
    expect(await isFocusInSetup()).toBe(true);
    await page.keyboard.press('Tab');
    await page.keyboard.press('Tab');
    expect(await isFocusInSetup()).toBe(true);
    await expect(library).toHaveAttribute('aria-selected', 'false');
    const shell = frame.getByTestId('jaeger-modular-app');
    const leftOpen = await shell.getAttribute('data-left-open');
    await page.keyboard.press('Control+b');
    expect(await shell.getAttribute('data-left-open')).toBe(leftOpen);
    const framePath = await setup.evaluate(() => location.pathname + location.search);
    const report = [{ route: 'ai-models', frame: framePath, state: 'First-run setup', controls: await inventoryControls(setup) }];
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });

    await page.keyboard.press('Escape');
    await expect(setup).toBeHidden();
    await library.click();
    await expect(frame.getByRole('tabpanel', { name: 'Library' })).toBeVisible();
    expect(saves).toBe(0);
  });

  test(`first-run setup saves the three steps only after Gateway confirmation at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    let completed = false;
    let wakeCalls = 0;
    let sleepCalls = 0;
    const saves: unknown[] = [];
    await page.route('**/v1/onboarding/status', route => route.fulfill({ json: { completed, droid_available: true } }));
    await page.route('**/v1/droid/wake', route => ++wakeCalls === 1
      ? route.fulfill({ status: 409, json: { ok: false, error: 'Fixture E-Stop is latched' } })
      : route.fulfill({ json: { ok: true, camera: 'ready' } }));
    await page.route('**/v1/droid/sleep', route => {
      sleepCalls++;
      return route.fulfill({ json: { ok: true, camera: 'parked' } });
    });
    await page.route('**/v1/onboarding/complete', route => {
      saves.push(route.request().postDataJSON());
      completed = saves.length > 1;
      return route.fulfill({ json: { ok: true, completed } });
    });
    await page.goto('/#ai-models');
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const setup = frame.getByRole('dialog', { name: 'Jaeger Day-1 Awakening Setup' });
    const button = (name: string) => setup.getByRole('button', { name, exact: true });
    const location = await setup.evaluate(() => window.location.pathname + window.location.search);
    const report = [];
    const capture = async (step: string) => report.push({ route: 'ai-models', frame: location, state: step, controls: await inventoryControls(setup) });
    const mission = setup.getByRole('textbox', { name: 'Mission', exact: true });
    const goal = setup.getByRole('textbox', { name: 'First goal', exact: true });
    await capture('First-run setup identity');
    await setup.getByRole('textbox', { name: 'Owner name' }).fill('  Fixture Owner  ');
    await setup.getByRole('textbox', { name: 'Assistant name' }).fill('Fixture Jaeger');
    await mission.fill('  Audit the WebUI.  ');
    await goal.fill('  Verify the setup wizard.  ');
    await button('Next').click();
    await expect(setup.getByRole('heading', { name: 'Hybrid Cloud + Local Models' })).toBeVisible();
    await capture('First-run setup model roles');
    const models = [
      ['Primary model', 'fixture/primary'], ['Background model', 'fixture/background'],
      ['Vision model', 'fixture/vision'], ['Fallback model', 'fixture/fallback'],
    ] as const;
    for (const [name, value] of models) await setup.getByLabel(name, { exact: true }).fill(value);
    await button('Back').click();
    await expect(mission).toHaveValue('  Audit the WebUI.  ');
    await expect(goal).toHaveValue('  Verify the setup wizard.  ');
    await button('Next').click();
    for (const [name, value] of models) await expect(setup.getByLabel(name, { exact: true })).toHaveValue(value);
    await button('Next').click();
    await expect(setup.getByRole('heading', { name: 'Body, Privacy & Autonomy' })).toBeVisible();
    await capture('First-run setup privacy and autonomy');
    const autonomy = setup.getByRole('checkbox', { name: /^Allow gentle autonomous/ });
    await expect(autonomy).toBeChecked();
    await autonomy.uncheck();
    await button('Test Wake Camera').click();
    await expect(setup.getByText('Could not wake camera (check E-Stop).')).toBeVisible();
    await button('Test Wake Camera').click();
    await expect(setup.getByText('Camera woke and centered.')).toBeVisible();
    await button('Demo Privacy Park (-85°)').click();
    await expect(setup.getByText('Privacy park engaged (-85° lens down).')).toBeVisible();
    await button('Finish Setup').click();
    await expect(setup.getByRole('alert')).toContainText('Gateway did not confirm completion', { timeout: 2500 });
    await expect(autonomy).not.toBeChecked();
    await button('Back').click();
    for (const [name, value] of models) await expect(setup.getByLabel(name, { exact: true })).toHaveValue(value);
    await button('Next').click();
    await button('Finish Setup').click();
    await expect(setup).toBeHidden();
    const expected = {
      owner_name: 'Fixture Owner', ai_name: 'Fixture Jaeger', mission: 'Audit the WebUI.',
      first_goal: 'Verify the setup wizard.', primary_model: 'fixture/primary', background_model: 'fixture/background',
      vision_model: 'fixture/vision', fallback_model: 'fixture/fallback', autonomy_enabled: false,
    };
    expect(saves).toEqual([expected, expected]);
    expect([wakeCalls,sleepCalls]).toEqual([2,1]);
    await page.reload();
    await expect(frame.getByRole('tabpanel', { name: 'Overview' })).toBeVisible();
    await expect(setup).toBeHidden();
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
