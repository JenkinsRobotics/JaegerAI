import { expect, inventoryControls, selectAuditedOption, test } from './audit-fixture';

for (const width of [390, 565, 1440]) {
  test(`Identity loads safely and applies only intentional changes at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    const settings = await (await page.request.get('/api/settings')).json();
    let identity = {
      ai_name: 'Fixture Agent', unit_id: 'FIX-01', owner_name: 'Fixture Owner', voice_id: 'af_heart',
      personality: 'Clear', mission: 'Keep examples synthetic.',
    };
    const identityWrites: unknown[] = [];
    const robotWrites: unknown[] = [];
    const iconWrites: unknown[] = [];
    let identityAvailable = false;
    let rejectWrite = true;
    let unconfirmed = true;
    await page.route('**/v1/identity', route => {
      if (route.request().method() === 'GET') {
        if (!identityAvailable) return route.fulfill({ status: 503, json: { error: 'Fixture identity offline' } });
        return route.fulfill({ json: { ok: true, identity } });
      }
      const changes = route.request().postDataJSON();
      identityWrites.push(changes);
      if (rejectWrite) {
        rejectWrite = false;
        return route.fulfill({ status: 403, json: { ok: false, error: 'Fixture identity write refused' } });
      }
      if (unconfirmed) {
        unconfirmed = false;
        return route.fulfill({ json: { ok: true } });
      }
      identity = { ...identity, ...changes };
      return route.fulfill({ json: { ok: true, identity } });
    });
    await page.route('**/api/settings', route => {
      if (route.request().method() === 'GET') return route.fulfill({ json: settings });
      const update = route.request().postDataJSON();
      robotWrites.push({ name: update.robot_name, profile: update.robot_profile });
      Object.assign(settings, update);
      return route.fulfill({ json: { ok: true } });
    });
    await page.route('**/api/appearance', route => {
      const update = route.request().postDataJSON();
      iconWrites.push(update.agent_icon_pack);
      settings.appearance = update;
      return route.fulfill({ json: update });
    });
    await page.route(url => url.pathname === '/packs', route => route.fulfill({ json: [
      { pack: 'fixture-portrait', name: 'Fixture portrait', card: true },
      { pack: 'fixture-without-card', name: 'Fixture without card', card: false },
    ] }));
    await page.route('**/packs/fixture-portrait/card', route => route.fulfill({ status: 404, body: 'Synthetic portrait fallback' }));
    await page.goto('/#settings');
    const panel = page.locator('.settings-page');
    const name = panel.getByRole('textbox', { name: 'Agent name', exact: true });
    const save = panel.getByRole('button', { name: 'Save agent identity', exact: true });
    await expect(save).toBeDisabled({ timeout: 2800 });
    await expect(name).toBeDisabled();
    await expect(panel.getByRole('status').filter({ hasText: 'Gateway identity unavailable' })).toBeVisible();
    const report = [{ route: 'settings', frame: '/', state: 'page: Identity unavailable', controls: await inventoryControls(panel) }];
    identityAvailable = true;
    await panel.getByRole('button', { name: 'Retry loading identity', exact: true }).click();
    await expect(name).toHaveValue('Fixture Agent');
    await expect(save).toBeDisabled();
    report.push({ route: 'settings', frame: '/', state: 'page: Identity loaded', controls: await inventoryControls(panel) });
    for (const [label, value] of [
      ['Agent name', ' Updated Agent '], ['Model / Unit ID', 'FIX-02'], ['Default voice ID', 'am_adam'],
      ['Personality', 'Concise'], ['Mission', 'Retain only fixture data.'], ['Owner name', 'Fixture Owner'],
    ]) await panel.getByRole('textbox', { name: label, exact: true }).fill(value);
    await expect(panel.locator('output')).toContainText('Updated Agent');
    identity = { ...identity, owner_name: 'Concurrent fixture owner' };
    await save.click();
    await expect(panel.getByRole('status').filter({ hasText: 'Fixture identity write refused' })).toBeVisible();
    await expect(name).toHaveValue(' Updated Agent ');
    await save.click();
    await expect(panel.getByRole('status').filter({ hasText: 'Gateway did not confirm the saved identity' })).toBeVisible();
    await expect(name).toHaveValue(' Updated Agent ');
    await save.click();
    await expect(panel.getByRole('status').filter({ hasText: 'Saved to' })).toBeVisible();
    await expect(name).toHaveValue('Updated Agent');
    await expect(panel.getByRole('textbox', { name: 'Owner name', exact: true })).toHaveValue('Concurrent fixture owner');
    const patch = { ai_name: 'Updated Agent', unit_id: 'FIX-02', voice_id: 'am_adam', personality: 'Concise', mission: 'Retain only fixture data.' };
    expect(identityWrites).toEqual([patch, patch, patch]);
    await expect(save).toBeDisabled();
    const robot = panel.getByRole('textbox', { name: 'Robot name' });
    await robot.fill('Fixture Robot');
    await selectAuditedOption(panel.getByRole('combobox', { name: 'Profile', exact: true }), 'mochi');
    await panel.getByRole('button', { name: 'Save & apply', exact: true }).click();
    await expect.poll(() => robotWrites).toEqual([{ name: 'Fixture Robot', profile: 'mochi' }]);
    const portrait = panel.getByRole('combobox', { name: 'Profile image' });
    await expect(portrait.getByRole('option', { name: 'Fixture without card' })).toHaveCount(0);
    await selectAuditedOption(portrait, 'fixture-portrait');
    await panel.getByRole('button', { name: 'Save agent icon', exact: true }).click();
    await expect(page.getByRole('status').filter({ hasText: 'Agent icon saved.' })).toBeVisible();
    expect(iconWrites).toEqual(['fixture-portrait']);
    await page.reload();
    await expect(name).toHaveValue('Updated Agent');
    await expect(robot).toHaveValue('Fixture Robot');
    await expect(portrait).toHaveValue('fixture-portrait');
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
