import { expect, nativeFeature, selectAuditedOption, test } from './audit-fixture';

for (const route of ['helpers', 'ai-assignments']) for (const width of [390, 565, 1440]) {
  test(`Create a specialist and dispatch, steer and stop the intended worker on ${route} at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    const roster: { bot_id: string; name: string; specialty: string }[] = [];
    const rosterPosts: unknown[] = [];
    const dispatches: unknown[] = [];
    const messages: unknown[] = [];
    const worker = { agent_id: 'fixture-run', role: 'audit-specialist', title: 'Fixture worker mission', task: 'Audit synthetic records', status: 'running', summary: 'Audit fixture stopped by owner.' };
    let dispatched = false;
    let releaseRoster!: () => void;
    let releaseSteer!: () => void;
    let releaseLateSteer!: () => void;
    let releaseStop!: () => void;
    const rosterPending = new Promise<void>(resolve => { releaseRoster = resolve; });
    const steerPending = new Promise<void>(resolve => { releaseSteer = resolve; });
    const lateSteerPending = new Promise<void>(resolve => { releaseLateSteer = resolve; });
    const stopPending = new Promise<void>(resolve => { releaseStop = resolve; });

    await page.route('**/v1/autonomy/board', route => route.fulfill({ json: { ok: true, workers: roster, items: [], check_backs: [] } }));
    await page.route('**/v1/autonomy/workers', async route => {
      const body = route.request().postDataJSON();
      rosterPosts.push(body);
      await rosterPending;
      roster.push({ bot_id: 'audit-specialist', ...body });
      await route.fulfill({ json: { ok: true } });
    });
    await page.route('**/v1/autonomy/subagents', route => route.fulfill({ json: {
      ok: true, subagents: dispatched ? [worker] : [], running_count: dispatched && worker.status === 'running' ? 1 : 0,
      inbox: dispatched ? [{ id: 1, sender: 'Audit Specialist', payload: { message: 'Fixture acknowledgement' } }] : [], dossiers: {},
    } }));
    await page.route('**/v1/autonomy/dispatch', route => {
      dispatches.push(route.request().postDataJSON());
      if (dispatches.length === 1) return route.fulfill({ status: 409, json: { ok: false, error: 'Fixture worker unavailable' } });
      dispatched = true;
      return route.fulfill({ json: { ok: true, agent_id: worker.agent_id } });
    });
    await page.route('**/v1/autonomy/subagents/*/message', async route => {
      const body = route.request().postDataJSON();
      messages.push({ path: new URL(route.request().url()).pathname, ...body });
      if (body.kind === 'steer') await (messages.length === 1 ? steerPending : lateSteerPending);
      if (body.kind === 'abort') {
        await stopPending;
        worker.status = 'cancelled';
      }
      await route.fulfill({ json: { ok: true, cancelled: body.kind === 'abort' } });
    });

    await page.goto(`/#${route}`);
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const board = frame.getByRole('region', { name: /Specialist Team & Live Task Queue/ });
    const fleet = frame.getByRole('region', { name: /^Live Subagent Workers/ });
    await board.getByText('+ Add custom specialist to roster', { exact: true }).click();
    const name = board.getByRole('textbox', { name: 'Specialist name' });
    const specialty = board.getByRole('textbox', { name: 'Specialist specialty' });
    const add = board.getByRole('button', { name: /^Add(ing)? Specialist/ });
    await expect(add).toBeDisabled();
    await name.fill(' Audit Specialist ');
    await specialty.fill(' Fixture analysis ');
    try {
      await add.click();
      await expect.poll(() => rosterPosts.length).toBe(1);
      await expect(add).toBeDisabled({ timeout: 1500 });
      await expect(specialty).toBeDisabled();
    } finally {
      releaseRoster();
    }
    const role = fleet.getByRole('combobox', { name: 'Worker role' });
    await expect(role.getByRole('option', { name: 'Audit Specialist' })).toBeAttached();
    await expect(name).toHaveValue('');
    expect(rosterPosts).toEqual([{ name: 'Audit Specialist', specialty: 'Fixture analysis' }]);
    await selectAuditedOption(role, 'audit-specialist');
    const mission = fleet.getByRole('textbox', { name: 'Dispatch worker mission' });
    const dispatch = fleet.getByRole('button', { name: 'Dispatch Worker' });
    await expect(dispatch).toBeDisabled();
    await mission.fill(worker.task);
    await dispatch.click();
    await expect(frame.getByRole('status').filter({ hasText: 'Fixture worker unavailable' })).toBeVisible();
    await expect(mission).toHaveValue(worker.task);
    await dispatch.click();

    const active = fleet.getByRole('article').filter({ hasText: worker.title });
    await expect(active.getByText('running', { exact: true })).toBeVisible();
    expect(dispatches).toEqual(Array.from({ length: 2 }, () => ({ task: worker.task, role: 'audit-specialist', priority: 1 })));
    await fleet.getByText('Worker messages & inbox (1)', { exact: true }).click();
    await expect(fleet.getByText('Fixture acknowledgement')).toBeVisible();
    const steer = active.getByRole('button', { name: 'Steer' });
    const stop = active.getByRole('button', { name: 'Stop' });
    const instruction = active.getByRole('textbox', { name: 'Steer fixture-run' });
    await expect(steer).toBeDisabled();
    await instruction.fill('  Only use the example records.  ');
    try {
      await steer.click();
      await expect.poll(() => messages.length).toBe(1);
      await expect(steer).toBeDisabled({ timeout: 1500 });
      await expect(stop).toBeEnabled();
      await instruction.fill('Check the second example next.');
    } finally {
      releaseSteer();
    }
    await expect(frame.getByRole('status').filter({ hasText: 'Sent live steer message to fixture-run.' })).toBeVisible();
    await expect(instruction).toHaveValue('Check the second example next.');
    const lateSteered = page.waitForResponse(response => response.url().endsWith('/fixture-run/message') && response.request().postDataJSON().message === 'Check the second example next.');
    try {
      await steer.click();
      await expect.poll(() => messages.length).toBe(2);
      await stop.click();
      await expect.poll(() => messages.length).toBe(3);
      await expect(stop).toBeDisabled({ timeout: 1500 });
      await expect(steer).toBeDisabled();
    } finally {
      releaseStop();
    }
    const stopNotice = frame.getByRole('status').filter({ hasText: 'Stop signal sent to fixture-run.' });
    try {
      await expect(stopNotice).toBeVisible();
    } finally {
      releaseLateSteer();
    }
    expect((await lateSteered).ok()).toBe(true);
    const recent = fleet.locator('details').filter({ hasText: worker.title });
    await recent.locator('summary').press('Enter');
    await expect(recent.getByText('cancelled', { exact: true })).toBeVisible();
    await expect(recent.getByText(worker.summary)).toBeVisible();
    await expect(stopNotice).toBeVisible();
    expect(messages).toEqual([
      { path: '/v1/autonomy/subagents/fixture-run/message', message: 'Only use the example records.', kind: 'steer' },
      { path: '/v1/autonomy/subagents/fixture-run/message', message: 'Check the second example next.', kind: 'steer' },
      { path: '/v1/autonomy/subagents/fixture-run/message', message: 'Stopped by owner from Work tab', kind: 'abort' },
    ]);
  });
}

for (const route of ['helpers', 'ai-assignments']) for (const width of [390, 565, 1440]) {
  test(`Filter persistent goals and cancel the intended check-back on ${route} at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    const check = { check_id: 'audit-reminder', note: 'Review the synthetic record', when_text: 'Tomorrow', due_at: 4_000_000_000, status: 'pending' };
    let scheduled = true;
    let cancellations = 0;
    let releaseCancel!: () => void;
    const cancelPending = new Promise<void>(resolve => { releaseCancel = resolve; });
    await page.route('**/v1/autonomy/board', route => route.fulfill({ json: {
      ok: true, workers: [], items: [], check_backs: scheduled ? [check] : [],
      agent_messages: [{ id: 1, content: 'Synthetic Agent-to-Agent record', metadata: { sender: 'Fixture worker' } }],
    } }));
    await page.route('**/v1/autonomy/check-backs/audit-reminder/cancel', async route => {
      cancellations++;
      if (cancellations === 1) return route.fulfill({ status: 409, json: { ok: false, error: 'Fixture cancellation rejected' } });
      await cancelPending;
      scheduled = false;
      await route.fulfill({ json: { ok: true, check_id: check.check_id } });
    });

    const fixtureTitle = 'Verify a synthetic goal';
    const checkpoint = { source: 'auto_promoted', needs_owner_decision: true };
    type FixtureGoal = { goal_id: string; title: string; domain: string; priority: number; status: string; checkpoint?: object; notes?: string };
    let goals: FixtureGoal[] = [{
      goal_id: 'audit-goal', title: fixtureTitle, domain: 'engineering', priority: 1, status: 'active', checkpoint, notes: 'Keep this fixture note.',
    }];
    const goalPosts: Record<string, unknown>[] = [];
    let releasePause!: () => void;
    const pausePending = new Promise<void>(resolve => { releasePause = resolve; });
    await page.route('**/v1/memory/goals', async route => {
      if (route.request().method() === 'GET') return route.fulfill({ json: { ok: true, goals } });
      const body = route.request().postDataJSON();
      goalPosts.push(body);
      if (body.status === 'paused') await pausePending;
      const goal = { ...body, goal_id: body.goal_id || 'new-goal', status: body.status || 'active', priority: body.priority ?? 2, domain: body.domain || 'general' };
      goals = [goal, ...goals.filter(old => old.goal_id !== goal.goal_id)];
      await route.fulfill({ json: { ok: true, goal } });
    });

    await page.goto(`/#${route}`);
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const board = frame.getByRole('region', { name: /Specialist Team & Live Task Queue/ });
    await board.getByText(/^Internal Agent-to-Agent Session/).click();
    await expect(board.getByText('Synthetic Agent-to-Agent record')).toBeVisible();
    const cancel = board.getByRole('button', { name: 'Cancel', exact: true });
    await cancel.click();
    await expect(frame.getByRole('status').filter({ hasText: 'Fixture cancellation rejected' })).toBeVisible();
    await expect(board.getByText(check.note)).toBeVisible();
    try {
      await cancel.click();
      await expect.poll(() => cancellations).toBe(2);
      await expect(cancel).toBeDisabled();
    } finally {
      releaseCancel();
    }
    await expect(board.getByText(check.note)).toBeHidden();
    await expect(frame.getByRole('status').filter({ hasText: 'Check-back cancelled.' })).toBeVisible();

    const list = frame.getByRole('region', { name: 'Persistent Goals' });
    const filters = list.getByRole('tablist', { name: 'Filter goals' });
    const filter = (label: string) => filters.getByRole('tab', { name: new RegExp(`^${label} `) });
    const card = list.getByRole('article').filter({ hasText: fixtureTitle });
    await expect(card.getByText('Keep this fixture note.')).toBeVisible();
    const pause = card.getByRole('button', { name: 'Pause', exact: true });
    try {
      await pause.click();
      await expect.poll(() => goalPosts.length).toBe(1);
      await expect(pause).toBeDisabled();
      await expect(card.getByRole('button', { name: 'Done', exact: true })).toBeDisabled();
      await expect(card.getByRole('button', { name: 'Run Worker' })).toBeDisabled();
    } finally {
      releasePause();
    }
    await expect(card).toBeHidden();
    await filter('Paused').click();
    await expect(card.getByText('paused', { exact: true })).toBeVisible();
    await card.getByRole('button', { name: 'Resume' }).click();
    await expect(card).toBeHidden();
    await filter('Active').click();
    await card.getByRole('button', { name: 'Done', exact: true }).click();
    await expect(card).toBeHidden();
    await filter('Done').click();
    await expect(card.getByText('completed', { exact: true })).toBeVisible();
    await filter('All').click();
    await expect(filter('All')).toHaveAttribute('aria-selected', 'true');
    const submit = list.getByRole('button', { name: 'Add goal', exact: true });
    await expect(submit).toBeDisabled();
    await list.getByRole('textbox', { name: 'Goal outcome' }).fill('  Add an example goal  ');
    await selectAuditedOption(list.getByRole('combobox', { name: 'Goal domain' }), 'engineering');
    await selectAuditedOption(list.getByRole('combobox', { name: 'Goal priority' }), '3');
    await submit.click();
    await expect(list.getByRole('heading', { name: 'Add an example goal' })).toBeVisible();
    expect(goalPosts.map(body => body.status)).toEqual(['paused', 'active', 'completed', undefined]);
    expect(goalPosts[0]).toMatchObject({ goal_id: 'audit-goal', domain: 'engineering', priority: 1, checkpoint, notes: 'Keep this fixture note.' });
    expect(goalPosts[1].checkpoint).toMatchObject({ source: 'auto_promoted', stagnant_streak: 0, needs_owner_decision: false });
    expect(goalPosts[3]).toEqual({ title: 'Add an example goal', domain: 'engineering', priority: 3 });
  });
}
