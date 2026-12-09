import { expect, inventoryControls, nativeFeature, selectAuditedOption, test } from './audit-fixture';

for (const route of ['ai-office', 'subagents', 'config-subagents']) for (const width of [390, 565, 1440]) {
  test(`Office navigation, roster, and motion editor work on ${route} at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => {
      localStorage.setItem('jaeger.onboarding.dismissed', '1');
      localStorage.setItem('jaeger.office.motion', 'off');
      localStorage.setItem('jaeger.office.render-style', 'sprites');
    });
    const office = await (await page.request.get('/v1/office/state')).json();
    office.rosterDesks = office.rosterDesks.map((desk: object) => ({ ...desk, state: 'idle', agentId: '', currentTask: '' }));
    await page.route('**/v1/office/state', route => route.fulfill({ json: office }));
    const presetA = { id: 'fixture-a', name: 'Fixture A', version: 1, default_view: '3d', views: { '3d': {} } };
    const presetB = { ...presetA, id: 'fixture-b', name: 'Fixture B' };
    const presets = { active_id: presetA.id, can_undo_activation: false, presets: [presetA, presetB] };
    let rule: object | undefined;
    await page.route('**/v1/office/presets**', route => {
      const request = route.request();
      const path = new URL(request.url()).pathname;
      if (path.endsWith('/activate')) {
        presets.active_id = request.postDataJSON().id;
        presets.can_undo_activation = true;
      } else if (path.endsWith('/undo-activation')) {
        presets.active_id = presetA.id;
        presets.can_undo_activation = false;
      } else if (request.method() === 'PUT') {
        const stored = { id: presets.active_id, ...request.postDataJSON() };
        rule = stored.agent_motion;
        presets.presets[0] = stored;
        return route.fulfill({ json: { preset: stored } });
      }
      return route.fulfill({ json: presets });
    });
    await page.goto(`/#${route}`);
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const shell = frame.locator('.lo-shell');
    const framePath = await shell.evaluate(() => location.pathname + location.search);
    const floor = frame.getByRole('region', { name: 'Office floor plan' });
    const agents = frame.getByRole('region', { name: 'Office agents' });
    const inspector = frame.getByRole('complementary', { name: 'Selected agent' });
    const activeRoute = page.locator('[data-studio-route]');
    const report = [{ route, frame: framePath, state: 'page: Sprite Floor Office', controls: await inventoryControls(shell) }];
    const button = (name: string) => frame.getByRole('button', { name, exact: true });

    for (const { name, id } of office.rosterDesks as { name: string; id: string }[]) {
      const agent = agents.getByRole('button').filter({ has: page.getByText(name, { exact: true }) });
      await agent.click();
      await expect(agent).toHaveAttribute('aria-pressed', 'true');
      await expect(inspector.locator('.lo-inspector-inner')).toHaveAttribute('data-agent', id);
    }
    await agents.getByRole('button').last().press('1');
    await expect(agents.getByRole('button').first()).toHaveAttribute('aria-pressed', 'true');
    await floor.getByRole('button', { name: 'Zoom sprite floor out' }).click();
    const reset = floor.getByRole('button', { name: 'Reset sprite view' });
    await expect(reset).toHaveText('85%');
    await floor.getByRole('button', { name: 'Zoom sprite floor in' }).click();
    await floor.getByRole('button', { name: 'Zoom sprite floor in' }).click();
    await expect(reset).toHaveText('115%');
    await reset.click();
    await expect(reset).toHaveText('100%');
    await floor.getByRole('button', { name: 'Pet Pixel' }).click();
    await expect(floor.getByRole('status')).toHaveText('Pixel purrs.');

    const settings = frame.getByText('Settings', { exact: true });
    await settings.press('Enter');
    const motion = frame.getByText('Customize motion', { exact: true });
    await motion.press('Enter');
    const choice = frame.getByRole('combobox', { name: 'Preset', exact: true });
    await expect(choice).toBeVisible({ timeout: 8000 });
    await selectAuditedOption(choice, presetB.id);
    await button('Preview motion').click();
    await expect(frame.getByText(/Previewing motion for Fixture B/)).toBeVisible();
    expect(presets.active_id).toBe(presetA.id);
    await button('Stop preview').click();
    await button('Use preset').click();
    await expect(frame.getByText('Office preset selected.')).toBeVisible();
    await button('Undo activation').click();
    await expect(frame.getByText('Previous Office restored.')).toBeVisible();
    await selectAuditedOption(frame.getByRole('combobox', { name: 'What', exact: true }), 'coder');
    await selectAuditedOption(frame.getByRole('combobox', { name: 'Why', exact: true }), 'queued');
    await selectAuditedOption(frame.getByRole('combobox', { name: 'How', exact: true }), 'slow-walk-to-front');
    report.push({ route, frame: framePath, state: 'disclosure: Office motion presets', controls: await inventoryControls(shell) });
    await button('Save rule').click();
    await expect(frame.getByText('Motion rule saved.')).toBeVisible();
    expect(rule).toEqual({ coder: { queued: 'slow-walk-to-front' } });
    await settings.press('Escape');
    await expect(motion).toBeHidden();

    await button('Agent Logs').click();
    await expect(activeRoute).toHaveAttribute('data-studio-route', 'ai-logs');
    await page.goBack();
    await expect(activeRoute).toHaveAttribute('data-studio-route', route);
    await frame.getByText('Activity & system', { exact: true }).press('Enter');
    report.push({ route, frame: framePath, state: 'disclosure: Office activity', controls: await inventoryControls(shell) });
    await button('All Logs →').click();
    await expect(activeRoute).toHaveAttribute('data-studio-route', 'ai-logs');
    await page.goBack();
    await expect(activeRoute).toHaveAttribute('data-studio-route', route);
    await button('Open Chat').click();
    await expect(activeRoute).toHaveAttribute('data-studio-route', 'chat');
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
