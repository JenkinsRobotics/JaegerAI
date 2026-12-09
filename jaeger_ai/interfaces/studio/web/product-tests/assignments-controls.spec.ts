import { expect, inventoryControls, nativeFeature, selectAuditedOption, test } from './audit-fixture';

for (const width of [390, 565, 1440]) {
  test(`Assignments preserves the workspace when a Gateway poll is incomplete at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    let healthy = true;
    const plan = {
      id: 'fixture-plan', title: 'Last confirmed fixture plan', reason: 'Fixture plan for recovery',
      state: 'suggested', source: { kind: 'requested' }, item_states: {}, item_ids: [], items: [],
    };
    const invalidPlans = width === 390 ? {} : width === 565 ? { plans: [null] } : {
      plans: [{ ...plan, items: [{ key: 'incomplete', completion: {} }] }],
    };
    const malformedPolls = new Set<string>();
    await page.route(/\/v1\/(?:autonomy\/board\/plans|memory\/goals|workflows)$/, route => {
      const path = new URL(route.request().url()).pathname.split('/').at(-1)!;
      if (!healthy) {
        malformedPolls.add(path);
        return route.fulfill({ json: { ok: true, ...(path === 'plans' ? invalidPlans : {}) } });
      }
      return route.fulfill({ json: { ok: true, [path]: path === 'plans' ? [plan] : [] } });
    });
    await page.route('**/v1/sessions/*/jobs', route => route.fulfill({ json: { ok: true, jobs: [] } }));

    const pageErrors: string[] = [];
    page.on('pageerror', error => pageErrors.push(error.message));
    await page.goto('/#ai-assignments');
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const previous = frame.getByText(plan.title, { exact: true });
    await expect(previous).toBeVisible();
    healthy = false;
    await expect.poll(() => [...malformedPolls].sort()).toEqual(['goals', 'plans', 'workflows']);
    const notice = frame.getByRole('status').filter({ hasText: 'Work plans' });
    await expect(notice).toContainText('unavailable', { timeout: 2500 });
    await expect(notice).toContainText('Goals');
    await expect(notice).toContainText('Workflows');
    await expect(previous).toBeVisible();

    const tabs = frame.getByRole('tablist', { name: 'Work sections' });
    await tabs.getByRole('tab', { name: 'Jobs & Review' }).click();
    const project = frame.getByRole('textbox', { name: 'Project', exact: true });
    await project.fill('Unsent recovery fixture');
    await frame.getByRole('textbox', { name: 'Sources in scope' }).fill('Synthetic notes');
    await expect(frame.getByRole('button', { name: 'Queue job', exact: true })).toBeEnabled();
    healthy = true;
    plan.title = 'Recovered fixture plan';
    await notice.getByRole('button', { name: 'Refresh' }).click();
    await expect(notice).toBeHidden();
    await expect(project).toHaveValue('Unsent recovery fixture');
    await tabs.getByRole('tab', { name: 'Mission Control' }).click();
    await expect(frame.getByText(plan.title, { exact: true })).toBeVisible();
    expect(pageErrors).toEqual([]);
  });
}

for (const target of ['helpers', 'ai-assignments']) for (const width of [390, 565, 1440]) {
  test(`${target} queues project jobs in Dispatcher Main Chat at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    const reset = await page.request.post('/api/chat/main', { data: {}, headers: { 'X-Jaeger-Request': '1' } });
    expect(reset.ok()).toBe(true);
    await page.goto('/#chat');
    await expect(page.locator('[data-chat-session="gateway-sess_jaeger_chat"]')).toBeVisible();
    await page.getByRole('button', { name: 'New chat or view', exact: true }).click();
    await page.getByRole('dialog', { name: 'New chat or view' }).getByRole('button', { name: 'New focus chat', exact: true }).click();
    await expect(page.locator('[data-chat-session]')).not.toHaveAttribute('data-chat-session', 'gateway-sess_jaeger_chat');
    const queued: { session: string; prompt: string }[] = [];
    const scheduled: { job_id: string; prompt: string; status: string }[] = [];
    await page.route('**/v1/sessions/*/jobs', route => {
      if (route.request().method() === 'GET') return route.fulfill({ json: { ok: true, jobs: scheduled } });
      const session = new URL(route.request().url()).pathname.split('/').at(-2)!;
      const { prompt } = route.request().postDataJSON();
      queued.push({ session, prompt });
      const job = { job_id: `audit-job-${queued.length}`, prompt, status: 'queued' };
      scheduled.push(job);
      return route.fulfill({ json: { ok: true, job } });
    });
    await page.goto('/#' + target);
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    await frame.getByRole('tab', { name: /Jobs & Review/ }).click();
    const jobs = frame.getByRole('region', { name: 'Background Project Work' });
    const queue = jobs.getByRole('button', { name: 'Queue job' });
    const mode = jobs.getByRole('combobox', { name: 'Project action' });
    await expect(queue).toBeDisabled();
    const frameAddress = await jobs.evaluate(() => location.pathname + location.search);
    const report = [{ route: target, frame: frameAddress, state: 'Project job form', controls: await inventoryControls(jobs) }];
    await jobs.getByRole('textbox', { name: 'Project', exact: true }).fill('Audit project');
    await jobs.getByRole('textbox', { name: 'Sources in scope' }).fill('Synthetic notes');
    await expect(queue).toBeEnabled({ timeout: 2500 });
    await queue.click();
    await expect(jobs.getByRole('status').filter({ hasText: 'Queued for the Gateway' })).toBeVisible();
    expect(queued[0]).toMatchObject({ session: 'sess_jaeger_chat', prompt: expect.stringContaining('Find existing project knowledge bases') });
    await selectAuditedOption(mode, 'task');
    await expect(queue).toBeDisabled();
    await jobs.getByRole('textbox', { name: 'Task instruction' }).fill('Summarize the synthetic notes.');
    await queue.click();
    await expect.poll(() => queued.length).toBe(2);
    expect(queued[1]).toEqual({
      session: 'sess_jaeger_chat', prompt: 'Audit project\nSources in scope: Synthetic notes\nSummarize the synthetic notes.',
    });
    await expect(jobs.getByText(/Scheduled & background jobs .*2 total/)).toBeVisible();
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}

test('Assignments queues, answers, stops and reopens the intended task without duplicate requests', async ({ page }) => {
  const item = { item_id: 'audit-waiting', title: 'Fixture needs an answer', brief: 'Fixture', state: 'needs_person',
    question: 'Which synthetic file?', human_status: '' };
  const items = [item];
  const moves: string[] = [];
  const posted: unknown[] = [];
  let releaseStop!: () => void;
  const stopping = new Promise<void>(resolve => { releaseStop = resolve; });
  await page.route('**/v1/autonomy/board', route => route.fulfill({ json: {
    ok: true, items, workers: [{ bot_id: 'audit-worker', name: 'Audit specialist', specialty: 'Fixture work' }], check_backs: [],
  } }));
  await page.route('**/v1/autonomy/board/items', route => {
    const body = route.request().postDataJSON();
    posted.push(body);
    const queued = { ...item, item_id: 'audit-new', title: body.title, state: 'ready', question: '' };
    items.push(queued);
    return route.fulfill({ json: { ok: true, items: [queued] } });
  });
  await page.route('**/v1/autonomy/board/items/audit-waiting/move', async route => {
    const { move, text } = route.request().postDataJSON();
    moves.push(move);
    if (move === 'answer') {
      expect(text).toBe('Use the fixture file.');
      item.state = 'working';
    }
    if (move === 'cancel') {
      await stopping;
      item.state = 'cancelled';
    }
    if (move === 'reopen') item.state = 'ready';
    if (move === 'done') item.state = 'done';
    return route.fulfill({ json: { ok: true, item } });
  });
  await page.setViewportSize({ width: 565, height: 900 });
  await page.goto('/#ai-assignments');
  await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
  const frame = nativeFeature(page);
  const board = frame.getByRole('region', { name: /Specialist Team & Live Task Queue/ });
  const row = board.locator('.work-queue-row').filter({ hasText: item.title });
  await expect(row.getByText(item.question)).toBeVisible();
  const answer = row.getByRole('button', { name: 'Answer & Resume' });
  await expect(answer).toBeDisabled();
  await row.getByRole('textbox', { name: `Answer ${item.title}` }).fill('Use the fixture file.');
  await answer.click();
  const stop = row.getByRole('button', { name: 'Stop', exact: true });
  await expect(stop).toBeVisible();
  try {
    await stop.click();
    await expect.poll(() => moves.includes('cancel')).toBe(true);
    await expect(stop).toBeDisabled({ timeout: 2000 });
    await expect(row.getByRole('button', { name: 'Done', exact: true })).toBeDisabled();
  } finally {
    releaseStop();
  }
  const settled = board.getByText('Settled tasks (1)', { exact: true });
  await settled.click();
  await row.getByRole('button', { name: 'Reopen', exact: true }).click();
  await expect(row.getByText('ready', { exact: true })).toBeVisible();
  await row.getByRole('button', { name: 'Done', exact: true }).click();
  await expect(settled).toBeVisible();
  expect(moves).toEqual(['answer', 'cancel', 'reopen', 'done']);
  await board.getByRole('textbox', { name: 'Add task to live queue' }).fill('Queue a synthetic assignment');
  await selectAuditedOption(board.getByRole('combobox', { name: 'Assign specialist' }), 'audit-worker');
  await board.getByRole('button', { name: 'Queue & Run' }).click();
  await expect(board.getByText('Queue a synthetic assignment', { exact: true })).toBeVisible();
  expect(posted).toEqual([{
    title: 'Queue a synthetic assignment', brief: 'Queue a synthetic assignment', for_bot: 'audit-worker', priority: 1,
  }]);
});

for (const target of ['helpers', 'ai-assignments']) for (const width of [390, 565, 1440]) {
  test(`Work controls confirm Gateway state and keep queued drafts on ${target} at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const items: { item_id: string; title: string; brief: string; state: string }[] = [];
    const writes: unknown[] = [];
    const autonomy = { config: { enabled: true, cooldown_s: 300, max_actions_per_hour: 4, active_start_hour: 8, active_end_hour: 20 },
      actions_last_hour: 0, next_eligible_in_s: 0, recent_actions: [] };
    const authorityWrites: unknown[] = [];
    const goals = [
      { goal_id: 'fixture-active', title: 'Fixture active goal', status: 'active', priority: 2 },
      { goal_id: 'fixture-paused', title: 'Fixture paused goal', status: 'paused', priority: 2 },
      { goal_id: 'fixture-completed', title: 'Fixture completed goal', status: 'completed', priority: 2 },
    ];
    let showGoals = false;
    await page.route('**/v1/memory/goals', route => route.fulfill({ json: { ok: true, goals: showGoals ? goals : [] } }));
    let releaseCognition!: () => void;
    let releaseQueue!: () => void;
    const heldCognition = new Promise<void>(resolve => { releaseCognition = resolve; });
    const heldQueue = new Promise<void>(resolve => { releaseQueue = resolve; });
    let dreams = 0;
    await page.route('**/v1/cognition/state', async request => {
      const snapshot = { ...autonomy, config: { ...autonomy.config } };
      if (authorityWrites.length) await heldCognition;
      return request.fulfill({ json: { ok: true, autonomy: snapshot } });
    });
    await page.route('**/v1/cognition/autonomy', request => {
      const payload = request.request().postDataJSON();
      authorityWrites.push(payload);
      if (authorityWrites.length === 1) return request.fulfill({ json: { ok: true } });
      if (payload.trigger_now) return request.fulfill({ json: { ok: true, status: autonomy, triggered: { acted: false, reason: 'fixture goal not due' } } });
      autonomy.config.enabled = payload.enabled;
      return request.fulfill({ json: { ok: true, status: autonomy } });
    });
    await page.route('**/v1/cognition/autodream/run', request => {
      dreams++;
      return request.fulfill({ json: { ok: true, summary: 'Fixture AutoDream completed.' } });
    });
    await page.route('**/v1/autonomy/board', route => route.fulfill({ json: {
      ok: true, items, workers: [{ bot_id: 'audit-worker', name: 'Audit specialist', specialty: 'Fixture work' }], check_backs: [],
    } }));
    await page.route('**/v1/autonomy/board/items', async route => {
      const payload = route.request().postDataJSON();
      writes.push(payload);
      if (writes.length === 1) return route.fulfill({ json: { ok: true } });
      await heldQueue;
      const queued = { item_id: 'helper-route-fixture', title: payload.title, brief: payload.brief, state: 'ready' };
      items.push(queued);
      return route.fulfill({ status: 201, json: { ok: true, items: [queued] } });
    });
    await page.goto(`/#${target}`);
    await expect(page.locator('[data-studio-route]')).toHaveAttribute('data-studio-route', target);
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const view = frame.locator('.work-view');
    const sections = view.getByRole('tablist', { name: 'Work sections' });
    const mission = sections.getByRole('tab', { name: 'Mission Control' });
    const cadence = sections.getByRole('tab', { name: 'Autonomy & Grants' });
    const jobs = sections.getByRole('tab', { name: 'Jobs & Review' });
    await expect(mission).toHaveAttribute('aria-selected', 'true');
    const address = await view.evaluate(() => location.pathname + location.search);
    const report = [];
    const capture = async (state: string) => report.push({
      route: target, frame: address, state, controls: await inventoryControls(view),
    });
    const pause = view.getByRole('button', { name: 'Pause Engine', exact: true });
    const resume = view.getByRole('button', { name: 'Resume Engine', exact: true });
    const banner = view.locator('.work-banner');
    await expect(pause).toBeEnabled();
    await capture('page: Helpers mission');
    try {
      await pause.click();
      await expect(banner).toHaveText('Gateway did not confirm the requested autonomy settings.', { timeout: 2500 });
      await expect(pause).toBeEnabled();
      await pause.click();
      await expect(resume).toBeEnabled({ timeout: 2500 });
      await expect(banner).toHaveText('Autonomy paused.');
      await capture('page: Work engine paused');
      await resume.click();
      await expect(pause).toBeEnabled({ timeout: 2500 });
      await view.getByRole('button', { name: 'Step Goal Now', exact: true }).click();
      await expect(banner).toHaveText('Skipped: fixture goal not due');
      await view.getByRole('button', { name: 'AutoDream', exact: true }).click();
      await expect(banner).toHaveText('Fixture AutoDream completed.');
    } finally {
      releaseCognition();
    }
    expect(authorityWrites).toEqual([{ enabled: false }, { enabled: false }, { enabled: true }, { trigger_now: true }]);
    expect(dreams).toBe(1);
    const filters = view.getByRole('tablist', { name: 'Filter goals' });
    await expect(filters).toBeVisible();
    for (const name of ['Paused', 'Done', 'All', 'Active']) {
      const filter = filters.getByRole('tab', { name: new RegExp(`^${name} `) });
      await filter.click();
      await expect(filter).toHaveAttribute('aria-selected', 'true');
      await expect(filters.getByRole('tab', { selected: true })).toHaveCount(1);
    }
    showGoals = true;
    await expect(view.getByRole('heading', { name: 'Fixture active goal' })).toBeVisible({ timeout: 12000 });
    await capture('page: Work goal filters with data');
    const goalFilters: Array<[string, string[]]> = [
      ['Paused (1)', ['Fixture paused goal']],
      ['Done (1)', ['Fixture completed goal']],
      ['All (3)', goals.map(goal => goal.title)],
      ['Active (1)', ['Fixture active goal']],
    ];
    for (const [label, expected] of goalFilters) {
      await filters.getByRole('tab', { name: label, exact: true }).click();
      for (const goal of goals) {
        const heading = view.getByRole('heading', { name: goal.title, exact: true });
        if (expected.includes(goal.title)) await expect(heading).toBeVisible();
        else await expect(heading).toBeHidden();
      }
    }
    await cadence.click();
    await expect(cadence).toHaveAttribute('aria-selected', 'true');
    await capture('page: Helpers autonomy');
    await jobs.click();
    await expect(jobs).toHaveAttribute('aria-selected', 'true');
    await expect(view.getByRole('region', { name: 'Background Project Work' })).toBeVisible();
    await capture('page: Helpers jobs');
    await jobs.press('Home');
    await expect(mission).toBeFocused();
    await expect(mission).toHaveAttribute('aria-selected', 'true');
    const board = view.getByRole('region', { name: /Specialist Team & Live Task Queue/ });
    const draft = board.getByRole('textbox', { name: 'Add task to live queue' });
    const queue = board.getByRole('button', { name: 'Queue & Run' });
    await draft.fill('Isolated Helpers route assignment');
    await selectAuditedOption(board.getByRole('combobox', { name: 'Assign specialist' }), 'audit-worker');
    await queue.click();
    await expect(banner).toHaveText('Gateway did not return a task receipt. Check the queue before retrying.');
    await expect(draft).toHaveValue('Isolated Helpers route assignment');
    try {
      await queue.click();
      await expect.poll(() => writes.length).toBe(2);
      await expect(queue).toBeDisabled();
      await draft.fill('Keep this separate draft');
      await draft.press('Enter');
    } finally {
      releaseQueue();
    }
    await expect(board.getByText('Isolated Helpers route assignment', { exact: true })).toBeVisible();
    await expect(draft).toHaveValue('Keep this separate draft');
    expect(writes).toEqual(Array.from({ length: 2 }, () => ({
      title: 'Isolated Helpers route assignment', brief: 'Isolated Helpers route assignment', for_bot: 'audit-worker', priority: 1,
    })));
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
