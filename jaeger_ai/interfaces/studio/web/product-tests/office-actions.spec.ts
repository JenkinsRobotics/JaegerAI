import { expect, inventoryControls, nativeFeature, selectAuditedOption, test } from './audit-fixture';

for (const width of [390, 565, 1440]) {
  test(`Office roster keeps updating while system monitoring is pending at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => {
      localStorage.setItem('jaeger.office.motion', 'off');
      localStorage.setItem('jaeger.office.render-style', 'illustrated');
    });
    const payload = await (await page.request.get('/v1/office/state')).json();
    const coder = payload.rosterDesks.find((desk: { id: string }) => desk.id === 'coder');
    Object.assign(coder, { state: 'idle', agentId: '', currentTask: '' });
    let monitorStarted = false;
    let releaseMonitor!: () => void;
    const monitorGate = new Promise<void>(resolve => { releaseMonitor = resolve; });
    await page.route('**/v1/system/monitor', async route => {
      monitorStarted = true;
      await monitorGate;
      await route.fulfill({ json: {} });
    });
    await page.route('**/v1/office/state', route => route.fulfill({ json: payload }));
    await page.goto('/#ai-office');
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const agents = frame.getByRole('region', { name: 'Office agents' });
    const worker = agents.getByRole('button', { name: /^Coder/ });
    try {
      await expect.poll(() => monitorStarted).toBe(true);
      await expect(worker).toBeVisible({ timeout: 2500 });
      await worker.click();
      Object.assign(coder, { state: 'working', agentId: 'fixture-late-coder', currentTask: 'Fixture arrived during slow monitoring' });
      await expect(frame.getByRole('complementary', { name: 'Selected agent' }))
        .toContainText('Fixture arrived during slow monitoring', { timeout: 5500 });
    } finally {
      releaseMonitor();
    }
  });
}

for (const route of ['ai-office', 'subagents', 'config-subagents']) for (const width of [390, 565, 1440]) {
  test(`Office controls show Gateway outcomes on ${route} at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => {
      localStorage.setItem('jaeger.office.motion', 'off');
      localStorage.setItem('jaeger.office.render-style', 'illustrated');
    });
    const initial = await (await page.request.get('/v1/office/state')).json();
    const coder = initial.rosterDesks.find((desk: { id: string }) => desk.id === 'coder');
    const researcher = initial.rosterDesks.find((desk: { id: string }) => desk.id === 'researcher');
    Object.assign(coder, { agentId: 'fixture-coder', state: 'working', currentTask: 'Fixture coding task' });
    Object.assign(researcher, { boardItemId: 'fixture-question', state: 'needs_you', question: 'Which fixture should I read?' });
    initial.autonomyEnabled = true;
    const failures = new Set(['autonomy', 'steer', 'abort', 'answer', 'dispatch']);
    const actions: { action: string; body: unknown }[] = [];
    const errors: string[] = [];
    let releaseSteer!: () => void;
    const heldSteer = new Promise<void>(resolve => { releaseSteer = resolve; });
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/v1/office/state', route => route.fulfill({ json: initial }));
    await page.route(/\/v1\/(?:cognition\/autonomy|autonomy\/(?:subagents\/[^/]+\/message|board\/items(?:\/[^/]+\/move)?))$/, async route => {
      const path = new URL(route.request().url()).pathname;
      const body = route.request().postDataJSON();
      const action = path.endsWith('/autonomy') ? 'autonomy' : path.endsWith('/message') ? body.kind
        : path.endsWith('/move') ? 'answer' : 'dispatch';
      actions.push({ action, body });
      if (failures.delete(action)) {
        if (action === 'abort') return route.abort('connectionrefused');
        return route.fulfill({ status: 409, json: { ok: false, error: `Fixture rejected ${action}` } });
      }
      if (action === 'steer' && body.message === 'Hold fixture response') await heldSteer;
      if (action === 'autonomy') initial.autonomyEnabled = body.enabled;
      if (action === 'abort') coder.state = 'idle';
      if (action === 'answer') researcher.state = 'working';
      return route.fulfill({ json: { ok: true } });
    });

    await page.goto(`/#${route}`);
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const shell = frame.locator('.lo-shell');
    const framePath = await shell.evaluate(() => location.pathname + location.search);
    const button = (name: string) => frame.getByRole('button', { name, exact: true });
    const inspector = frame.getByRole('complementary', { name: 'Selected agent' });
    const agents = frame.getByRole('region', { name: 'Office agents' });
    const notice = frame.locator('.lo-toast');
    const report: { route: string; frame: string; state: string; controls: Awaited<ReturnType<typeof inventoryControls>> }[] = [];
    const capture = async (state: string) => {
      report.push({ route, frame: framePath, state, controls: await inventoryControls(shell) });
    };
    await frame.getByText('Settings', { exact: true }).click();
    await button('Pause autonomy').click();
    await expect(notice).toHaveText('Fixture rejected autonomy');
    await expect(button('Pause autonomy')).toBeEnabled();
    await button('Pause autonomy').click();
    await expect(notice).toHaveText('Autonomy paused.');
    await button('Resume autonomy').click();
    await expect(notice).toHaveText('Autonomy resumed.');
    await selectAuditedOption(frame.getByLabel('Office motion'), 'reduced');
    await frame.getByText('Customize motion', { exact: true }).click();
    await selectAuditedOption(frame.getByRole('combobox', { name: 'What', exact: true }), 'coder');
    await selectAuditedOption(frame.getByRole('combobox', { name: 'Why', exact: true }), 'queued');
    await selectAuditedOption(frame.getByRole('combobox', { name: 'How', exact: true }), 'slow-walk-to-front');
    await capture('disclosure: Office settings');
    await frame.getByText('Settings', { exact: true }).click();
    await selectAuditedOption(frame.getByLabel('Office theme'), 'observatory');
    await expect(frame.getByAltText('Observatory Command overview')).toBeVisible();
    await selectAuditedOption(frame.getByLabel('Render style'), 'pixel');
    await selectAuditedOption(frame.getByLabel('Meeting table'), 'east');
    await button('Zoom out').click();
    await expect(button('90%')).toBeVisible();
    await button('90%').click();
    await button('Zoom in').click();
    await expect(button('110%')).toBeVisible();
    await button('Reset zoom').click();
    await expect(button('100%')).toBeVisible();
    await button('100%').click();
    await expect(button('100%')).toBeVisible();
    await selectAuditedOption(frame.getByLabel('Render style'), 'illustrated');

    await agents.getByRole('button', { name: /^Coder/ }).click();
    const steer = inspector.getByLabel('Steer Coder');
    await steer.fill('Use the second fixture');
    await capture('form: Steer and stop specialist');
    await button('Steer').click();
    await expect(notice).toHaveText('Fixture rejected steer');
    await expect(steer).toHaveValue('Use the second fixture');
    await button('Steer').click();
    await expect(notice).toHaveText('Sent live instruction to Coder.');
    await expect(steer).toHaveValue('');
    await steer.fill('Hold fixture response');
    const lateSteer = page.waitForResponse(response =>
      response.url().endsWith('/fixture-coder/message')
      && response.request().postDataJSON().message === 'Hold fixture response');
    await button('Steer').click();
    try {
      await expect(button('Steer')).toBeDisabled();
      await button('Stop Coder').click();
      await expect(notice).toContainText('Could not stop Coder');
      await button('Stop Coder').click();
      await expect(notice).toHaveText('Stop requested for Coder.');
    } finally {
      releaseSteer();
    }
    expect((await lateSteer).ok()).toBe(true);
    await expect(inspector.getByLabel('Assign task to Coder')).toBeVisible();
    await expect(notice).toHaveText('Stop requested for Coder.');

    await agents.getByRole('button', { name: /^Researcher/ }).click();
    const answer = inspector.getByLabel('Answer Researcher');
    await answer.fill('Read the second fixture');
    await capture('form: Answer specialist');
    await button('Answer').click();
    await expect(notice).toHaveText('Fixture rejected answer');
    await expect(answer).toHaveValue('Read the second fixture');
    await button('Answer').click();
    await expect(notice).toHaveText('Answer sent to Researcher.');
    await expect(answer).toBeHidden();

    await button('New Task').click();
    const title = frame.getByLabel('New task title');
    await frame.getByRole('button', { name: 'Close', exact: true }).click();
    await expect(title).toBeHidden();
    await button('New Task').click();
    await title.fill('Review the fixture only');
    await selectAuditedOption(frame.getByLabel('Target specialist'), 'ops');
    await capture('form: Quick Office task');
    await button('Dispatch').click();
    await expect(notice).toHaveText('Fixture rejected dispatch');
    await expect(title).toHaveValue('Review the fixture only');
    await button('Dispatch').click();
    await expect(notice).toContainText('to @ops');
    await expect(title).toBeHidden();
    await agents.getByRole('button', { name: /^Ops/ }).click();
    await inspector.getByLabel('Assign task to Ops').fill('Review the isolated queue');
    await button('Run').click();
    await expect(notice).toContainText('Review the isolated queue');
    await button('Full Queue').click();
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', 'ai-assignments');

    expect(actions).toEqual([
      { action: 'autonomy', body: { enabled: false } }, { action: 'autonomy', body: { enabled: false } },
      { action: 'autonomy', body: { enabled: true } },
      ...Array.from({ length: 2 }, () => ({ action: 'steer', body: { kind: 'steer', message: 'Use the second fixture' } })),
      { action: 'steer', body: { kind: 'steer', message: 'Hold fixture response' } },
      ...Array.from({ length: 2 }, () => ({ action: 'abort', body: { kind: 'abort', message: 'Stopped from Live Office' } })),
      ...Array.from({ length: 2 }, () => ({ action: 'answer', body: { move: 'answer', text: 'Read the second fixture' } })),
      ...Array.from({ length: 2 }, () => ({ action: 'dispatch', body: { title: 'Review the fixture only', brief: 'Review the fixture only', for_bot: 'ops', priority: 1 } })),
      { action: 'dispatch', body: { title: 'Review the isolated queue', brief: 'Review the isolated queue', for_bot: 'ops', priority: 1 } },
    ]);
    expect(errors).toEqual([]);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}

for (const route of ['ai-office', 'subagents', 'config-subagents']) for (const width of [390, 565, 1440]) {
  test(`Office working roster selects the correct agent on ${route} at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => {
      localStorage.setItem('jaeger.onboarding.dismissed', '1');
      localStorage.setItem('jaeger.office.motion', 'off');
      localStorage.setItem('jaeger.office.render-style', 'illustrated');
    });
    const office = await (await page.request.get('/v1/office/state')).json();
    const desks = office.rosterDesks as { id: string; name: string; state: string; currentTask: string }[];
    for (const desk of desks) {
      desk.state = 'working';
      desk.currentTask = desk.id === 'researcher' ? 'Research the workspace documentation' : 'Implement the feature';
    }
    office.agents = desks.map(desk => ({ id: desk.id, activity: desk.id === 'researcher' ? 'reading' : 'typing' }));
    await page.route('**/v1/office/state', request => request.fulfill({ json: office }));
    const researcher = desks.find(desk => desk.id === 'researcher')!;
    const dispatcher = desks.find(desk => desk.name === 'Jaeger') ?? desks[0];
    for (const numbered of [false, true]) {
      researcher.name = numbered ? 'Researcher 4' : 'Researcher';
      dispatcher.name = numbered ? 'Jaeger 1' : 'Jaeger';
      await page.goto(`/#${route}`);
      await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
      const frame = nativeFeature(page);
      const agents = frame.getByRole('region', { name: 'Office agents' });
      const inspector = frame.getByRole('complementary', { name: 'Selected agent' }).locator('.lo-inspector-inner');
      const research = agents.getByRole('button', { name: `${researcher.name} Researching Library`, exact: true });
      await research.click();
      await expect(research).toHaveAttribute('aria-pressed', 'true');
      await expect(inspector).toHaveAttribute('data-agent', researcher.id);
      const primary = agents.getByRole('button', { name: `${dispatcher.name} At the computer Workstation`, exact: true });
      await primary.click();
      await expect(primary).toHaveAttribute('aria-pressed', 'true');
      await expect(inspector).toHaveAttribute('data-agent', dispatcher.id);
    }
  });
}
