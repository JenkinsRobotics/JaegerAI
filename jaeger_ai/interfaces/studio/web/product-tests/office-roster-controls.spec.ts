import { expect, inventoryControls, nativeFeature, test } from './audit-fixture';

for (const width of [390, 565, 1440]) {
  test(`Team & budgets exercises roster, Run Step and Minecraft Peek at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 880 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    const office = await (await page.request.get('/v1/office/state')).json();
    const agents = office.agents as { id: string; name: string; kind: string }[];
    expect(agents.length).toBeGreaterThan(1);
    office.agents = agents.map(agent => ({ ...agent, currentTask: `Fixture task for ${agent.id}` }));
    await page.route('**/v1/office/state', request => request.fulfill({ json: office }));
    await page.route('**/v1/droid/**', request => request.fulfill({ json: { ok: true, sleeping: true, devices: {} } }));
    const steps: unknown[] = [];
    let releaseStep!: () => void;
    const pendingStep = new Promise<void>(resolve => { releaseStep = resolve; });
    await page.route('**/v1/cognition/autonomy', async request => {
      steps.push(request.request().postDataJSON());
      if (steps.length === 1) {
        await pendingStep;
        return request.fulfill({ json: { ok: false, error: 'Fixture step declined' } });
      }
      return request.fulfill({ json: { ok: true, triggered: { summary: 'Fixture step completed' } } });
    });

    const modes: Record<string, {enabled: boolean}> = {};
    const actions: { action: string; params: Record<string, unknown> }[] = [];
    let chatAttempts = 0;
    let releaseChat!: () => void;
    const pendingChat = new Promise<void>(resolve => { releaseChat = resolve; });
    let releaseEdit!: () => void;
    const pendingEdit = new Promise<void>(resolve => { releaseEdit = resolve; });
    await page.route('**/v1/embodiment/minecraft/radar?*', request => request.fulfill({ json: {
      connected: true, bot: { x: 12, y: 64, z: -8 }, modes, grid: [[['grass', 0]]],
      nearby_players: [{ username: 'FixtureNearby' }], chat_inbox: [],
    } }));
    await page.route('**/v1/embodiment/minecraft/act', async request => {
      const action = request.request().postDataJSON() as typeof actions[number];
      actions.push(action);
      if (action.action === 'set_mode') {
        modes[String(action.params.mode)] = { enabled: Boolean(action.params.enabled) };
      }
      if (action.action === 'chat') {
        chatAttempts++;
        if (chatAttempts === 1) {
          await pendingChat;
          return request.fulfill({ json: { ok: false, error: 'Fixture message declined' } });
        }
        if (chatAttempts === 3) await pendingEdit;
      }
      return request.fulfill({ json: { ok: true, summary: `Fixture accepted ${action.action}` } });
    });

    await page.goto('/#ai-roster');
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const shell = page.locator('[data-studio-route]');
    const workspace = frame.getByTestId('jaeger-virtual-office');
    const button = (name: string) => workspace.getByRole('button', { name, exact: true });
    await expect(button(agents[0].name)).toBeVisible();
    const framePath = await workspace.evaluate(() => location.pathname + location.search);
    const report = [{ route: 'ai-roster', frame: framePath, state: 'page: Team & budgets roster', controls: await inventoryControls(workspace) }];
    for (const agent of agents) {
      const select = button(agent.name);
      await select.click();
      await expect(workspace.getByText(`Fixture task for ${agent.id}`, { exact: true })).toBeVisible();
      await expect.soft(select).toHaveAttribute('aria-pressed', 'true', { timeout: 1500 });
    }

    const step = button('Run Step');
    try {
      await step.click();
      await expect(workspace.getByRole('status')).toContainText('Running one');
      await expect.soft(step).toBeDisabled({ timeout: 1500 });
    } finally {
      releaseStep();
    }
    await expect.soft(workspace.getByRole('status')).toHaveText('Fixture step declined', { timeout: 2000 });
    await step.click();
    await expect(workspace.getByRole('status')).toHaveText('Fixture step completed');
    expect(steps).toEqual([{ trigger_now: true }, { trigger_now: true }]);

    await button('Minecraft Peek').click();
    const peek = workspace.getByRole('region', { name: 'Live Minecraft World Peek' });
    await expect(peek).toContainText('Live @ (12, 64, -8)');
    const layout = await peek.evaluate(panel => {
      const controls = Array.from(panel.querySelectorAll('button, input'));
      return controls.every(control => {
        const bounds = control.getBoundingClientRect();
        return bounds.left >= 0 && bounds.right <= innerWidth;
      });
    });
    expect.soft(layout).toBe(true);
    report.push({ route: 'ai-roster', frame: framePath, state: 'pane: Minecraft Peek', controls: await inventoryControls(workspace) });
    const modeNames = [['self_preservation', 'self preservation'], ['auto_eat', 'auto eat'], ['self_defense', 'self defense'], ['unstuck', 'unstuck']];
    for (const [key, name] of modeNames) {
      await button(`${name}: OFF`).click();
      await expect(button(`${name}: ON`)).toBeVisible();
      expect(actions.at(-1)).toEqual({ action: 'set_mode', params: { mode: key, enabled: true } });
    }
    report.push({ route: 'ai-roster', frame: framePath, state: 'pane: Minecraft Peek with reflexes on', controls: await inventoryControls(peek) });
    for (const [key, name] of modeNames) {
      await button(`${name}: ON`).click();
      await expect(button(`${name}: OFF`)).toBeVisible();
      expect(actions.at(-1)).toEqual({ action: 'set_mode', params: { mode: key, enabled: false } });
    }
    await button('Follow').click();
    await expect(peek.getByRole('status')).toHaveText('Fixture accepted follow_player');
    expect(actions.at(-1)).toEqual({ action: 'follow_player', params: { player: 'FixtureNearby', distance: 3 } });
    await peek.getByPlaceholder('Player (FixtureNearby)').fill('FixtureTarget');
    await button('Come Here').click();
    await expect(peek.getByRole('status')).toHaveText('Fixture accepted go_to_player');
    expect(actions.at(-1)).toEqual({ action: 'go_to_player', params: { player: 'FixtureTarget', distance: 3 } });
    await button('Stop').click();
    await expect(peek.getByRole('status')).toHaveText('Fixture accepted stop_actions');
    expect(actions.at(-1)).toEqual({ action: 'stop_actions', params: {} });

    const draft = peek.getByPlaceholder('Send in-game Minecraft chat…');
    await draft.fill('Fixture Minecraft message');
    report.push({ route: 'ai-roster', frame: framePath, state: 'pane: Minecraft Peek with draft', controls: await inventoryControls(peek) });
    try {
      await button('Say').click();
      await expect.poll(() => chatAttempts).toBe(1);
      await expect(button('Say')).toBeDisabled();
      await expect.soft(draft).toHaveValue('Fixture Minecraft message', { timeout: 1500 });
    } finally {
      releaseChat();
    }
    await expect(peek.getByRole('status')).toHaveText('Fixture message declined');
    await expect(draft).toHaveValue('Fixture Minecraft message', { timeout: 3000 });
    await draft.press('Enter');
    await expect(peek.getByRole('status')).toHaveText('Fixture accepted chat');
    await expect(draft).toHaveValue('');
    await draft.fill('Fixture message before edit');
    try {
      await button('Say').click();
      await expect.poll(() => chatAttempts).toBe(3);
      await draft.fill('Fixture unsent draft');
      await draft.press('Enter');
    } finally {
      releaseEdit();
    }
    await expect(peek.getByRole('status')).toHaveText('Fixture accepted chat');
    await expect(draft).toHaveValue('Fixture unsent draft');
    expect(actions.filter(action => action.action === 'chat')).toEqual([
      'Fixture Minecraft message', 'Fixture Minecraft message', 'Fixture message before edit',
    ].map(message => ({ action: 'chat', params: { message } })));
    await button('Close Peek').click();
    await expect(peek).toBeHidden();
    await button('Minecraft Peek').click();
    await button('Hide MC Peek').click();
    await expect(peek).toBeHidden();

    const embodiment = agents.find(agent => agent.kind === 'embodiment');
    if (embodiment) {
      await button(embodiment.name).click();
      await button('Droid / Body').click();
      await expect(shell).toHaveAttribute('data-studio-route', 'ai-droid');
      await shell.evaluate(() => history.back());
      await expect(workspace).toBeVisible();
    }
    await button('Open Chat').click();
    await expect(shell).toHaveAttribute('data-studio-route', 'ai-chat');
    await shell.evaluate(() => history.back());
    await button('Workflows').click();
    await expect(shell).toHaveAttribute('data-studio-route', 'ai-work');
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
