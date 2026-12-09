import { expect, inventoryControls, nativeFeature, selectAuditedOption, test } from './audit-fixture';

for (const target of ['helpers', 'ai-assignments']) for (const width of [390, 565, 1440]) {
  test(`Jobs and Review handles empty focus categories on ${target} at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const items = ['Fixture unassigned idea', 'Fixture unassigned task'].map((title, index) => ({
      kind: 'capture', source_id: 'unassigned-' + index, title, state: 'inbox', area: '', need: '',
      next_action: '', risk: '', due: '', project: '', reviewed_at: null,
    }));
    await page.route('**/v1/memory/goals', route => route.fulfill({ json: { ok: true, goals: [] } }));
    await page.route('**/v1/workflows', route => route.fulfill({ json: { ok: true, workflows: [] } }));
    await page.route('**/v1/live/tasks*', route => route.fulfill({ json: { ok: true, running: [], recent: [] } }));
    await page.route('**/v1/work/review', route => route.fulfill({ json: {
      ok: true, focus: [], items, coaching: { style: 'guided', areas: ['Fixture area'], instructions: '' },
    } }));
    await page.goto('/#' + target);
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const tabs = frame.getByRole('tablist', { name: 'Work sections' });
    const mission = tabs.getByRole('tab', { name: 'Mission Control', exact: true });
    await tabs.getByRole('tab', { name: 'Jobs & Review', exact: true }).click();
    const review = frame.getByRole('region', { name: 'Life and work' });
    const queue = review.getByRole('region', { name: 'Work inbox and actions' });
    const unassigned = review.getByRole('button', { name: 'Unassigned (2)', exact: true });
    await expect(unassigned).toBeVisible();
    const address = await review.evaluate(() => location.pathname + location.search);
    const report = [{ route: target, frame: address, state: 'Work Review with no assigned focus categories', controls: await inventoryControls(review) }];
    for (const title of ['Growth & purpose', 'Mastery', 'Connection', 'Stability', 'Essentials']) {
      const layer = review.getByRole('button', { name: `${title} 0 items · 0 min`, exact: true });
      await layer.click();
      await expect(layer).toHaveAttribute('aria-pressed', 'true');
      await expect(queue.getByText('Nothing in this view yet.')).toBeVisible();
      await layer.click();
      await expect(layer).toHaveAttribute('aria-pressed', 'false');
      for (const item of items) await expect(queue.getByRole('button', { name: new RegExp(item.title) })).toBeVisible();
    }
    await unassigned.click();
    await expect(unassigned).toHaveAttribute('aria-pressed', 'true');
    for (const item of items) await expect(queue.getByRole('button', { name: new RegExp(item.title) })).toBeVisible();
    await unassigned.click();
    await expect(unassigned).toHaveAttribute('aria-pressed', 'false');
    await mission.click();
    await expect(mission).toHaveAttribute('aria-selected', 'true');
    await expect(frame.getByRole('heading', { name: 'Persistent Goals' })).toBeVisible();
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });

  test(`Jobs and Review filters the selected work on ${target} at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const work = [
      { source_id: 'growth', title: 'Plan fixture training', area: 'Learning', need: 'growth', state: 'next', due: '2020-01-01' },
      { source_id: 'mastery', title: 'Review fixture notes', area: 'Learning', need: 'mastery', state: 'next', due: '' },
      { source_id: 'connection', title: 'Review fixture agenda', area: 'Home', need: 'connection', state: 'waiting', due: '' },
      { source_id: 'stability', title: 'File fixture budget', area: 'Home', need: 'stability', state: 'done', due: '' },
      { source_id: 'essentials', title: 'Log fixture supplies', area: 'Home', need: 'essentials', state: 'inbox', due: '' },
      { source_id: 'unassigned', title: 'Keep fixture note', area: '', need: '', state: 'inbox', due: '' },
    ].map(entry => ({ ...entry, kind: 'capture', next_action: '', risk: '', project: '', reviewed_at: null }));
    const focus = [{ area: 'Learning', need: 'growth', minutes: 15, recorded_at: Date.now() / 1000 - 9 * 86400 }];
    const writes: unknown[] = [];
    await page.route('**/v1/memory/goals', route => route.fulfill({ json: { ok: true, goals: [] } }));
    await page.route('**/v1/workflows', route => route.fulfill({ json: { ok: true, workflows: [] } }));
    await page.route('**/v1/live/tasks*', route => route.fulfill({ json: { ok: true, running: [], recent: [] } }));
    await page.route('**/v1/work/review', route => {
      if (route.request().method() === 'POST') {
        const payload = route.request().postDataJSON();
        writes.push(payload);
        work.push({ ...work[5], source_id: payload.source_id, title: payload.title });
      }
      return route.fulfill({ json: { ok: true, items: work, focus, coaching: {
        style: 'guided', areas: ['Learning', 'Home'], instructions: '', reviewed_at: null,
      } } });
    });
    await page.goto('/#' + target);
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    await frame.getByRole('tab', { name: 'Jobs & Review' }).click();
    const review = frame.getByRole('region', { name: 'Life and work' });
    const queue = review.getByRole('region', { name: 'Work inbox and actions' });
    const report = [];
    const address = await review.evaluate(() => location.pathname + location.search);
    const capture = async (state: string) => report.push({ route: target, frame: address, state, controls: await inventoryControls(review) });
    const verifyItems = async (expected: string[]) => {
      for (const item of work) {
        const button = queue.getByRole('button', { name: new RegExp(item.title) });
        if (expected.includes(item.title)) await expect(button).toBeVisible();
        else await expect(button).toBeHidden();
      }
    };

    await verifyItems([work[0].title]);
    await capture('Jobs review with saved work and focus time');
    const views: Array<[string, string[]]> = [
      ['Inbox', [work[4].title, work[5].title]], ['Next', [work[0].title, work[1].title]],
      ['Waiting', [work[2].title]], ['All work', work.map(item => item.title)], ['Today', [work[0].title]],
    ];
    for (const [name, expected] of views) {
      const button = queue.getByRole('button', { name, exact: true });
      await button.click();
      await expect(button).toHaveAttribute('aria-pressed', 'true');
      await verifyItems(expected);
    }
    await queue.getByRole('button', { name: 'All work', exact: true }).click();
    const area = queue.getByRole('combobox', { name: 'Filter by life area' });
    await selectAuditedOption(area, 'Home');
    await verifyItems(work.slice(2, 5).map(item => item.title));
    const layers = ['Growth & purpose', 'Mastery', 'Connection', 'Stability', 'Essentials'];
    for (const [index, title] of layers.entries()) {
      const layer = review.getByRole('button', { name: new RegExp('^' + title) });
      await layer.click();
      await expect(layer).toHaveAttribute('aria-pressed', 'true');
      await expect(area).toHaveValue('');
      await verifyItems([work[index].title]);
    }
    await queue.getByRole('button', { name: 'Clear filter', exact: true }).click();
    await verifyItems(work.map(item => item.title));
    const unassigned = review.getByRole('button', { name: /^Unassigned / });
    await unassigned.click();
    await expect(unassigned).toHaveAttribute('aria-pressed', 'true', { timeout: 2500 });
    await verifyItems([work[5].title]);
    await unassigned.click();
    await expect(unassigned).toHaveAttribute('aria-pressed', 'false');
    await verifyItems(work.map(item => item.title));
    for (const item of work) {
      await queue.getByRole('button', { name: new RegExp(item.title) }).click();
      const editor = review.getByRole('form', { name: 'Review a work item' });
      await expect(editor.getByRole('heading', { name: item.title, exact: true })).toBeVisible();
      await editor.getByRole('button', { name: 'Close', exact: true }).click();
      await expect(editor).toBeHidden();
    }

    const period = review.getByRole('combobox', { name: 'Focus period' });
    const time = review.getByRole('list', { name: 'Recorded time by life area' });
    await expect(time).toContainText('15 min');
    await selectAuditedOption(period, '7');
    await expect(time).toBeHidden();
    await selectAuditedOption(period, '90');
    await expect(time).toContainText('15 min');

    await review.getByRole('button', { name: 'Weekly review', exact: true }).click();
    const weekly = review.getByRole('form', { name: 'Weekly review' });
    await expect(weekly).toBeVisible();
    await capture('Weekly review with coaching preferences');
    await weekly.getByRole('button', { name: 'Close', exact: true }).click();
    await expect(weekly).toBeHidden();
    await queue.getByRole('textbox', { name: 'Capture a thought or task' }).fill('  Add a fixture follow-up  ');
    await queue.getByRole('button', { name: 'Capture', exact: true }).click();
    await expect(queue.getByRole('button', { name: /Add a fixture follow-up/ })).toBeVisible();
    expect(writes).toEqual([{ action: 'capture', source_id: expect.any(String), title: 'Add a fixture follow-up' }]);
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}

for (const routeName of ['proposals', 'config-proposals']) for (const width of [390, 565, 1440]) {
  test(`Deep Think sends only the confirmed model overrides from ${routeName} at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    const config = { enabled: false, cooldown_s: 1200, max_actions_per_hour: 3, model: '', model_path: '' };
    const posted: unknown[] = [];
    let proposal: { id: string; source: string; title: string; column: string; tags: string[]; created_by: string; attempts: number } | undefined;
    await page.route('**/api/work/board', async route => {
      const response = await route.fetch();
      const board = await response.json();
      return route.fulfill({ response, json: {
        ...board, cards: proposal ? [proposal] : [],
        deepthink: { config, stage: 'Idle', active: false, actions_last_hour: 0 },
      } });
    });
    await page.route('**/api/work/deepthink', route => {
      if (route.request().method() !== 'POST') return route.continue();
      const draft = route.request().postDataJSON();
      posted.push(draft);
      if (posted.length === 1) return route.fulfill({ status: 409, json: { error: 'Fixture model override rejected.' } });
      Object.assign(config, draft);
      return route.fulfill({ json: { ok: true, config } });
    });
    await page.route('**/api/work/proposals', route => {
      const draft = route.request().postDataJSON();
      if (draft.action === 'add') {
        expect(draft.title).toBe('Synthetic review proposal');
        proposal = { id: 'fixture-review', source: 'deepthink', title: draft.title, column: 'backlog',
          tags: [], created_by: 'fixture', attempts: 0 };
      } else {
        expect(draft).toEqual({ id: 'fixture-review', action: 'reject' });
        proposal!.column = 'done';
        proposal!.tags = ['rejected'];
      }
      return route.fulfill({ json: { ok: true } });
    });
    await page.goto('/#' + routeName);
    const disclosure = page.getByText('Deep Think model', { exact: true });
    const model = page.getByRole('textbox', { name: 'Model', exact: true });
    const path = page.getByRole('textbox', { name: 'Local model path', exact: true });
    const save = page.getByRole('button', { name: 'Save Deep Think settings' });
    const automatic = page.getByRole('checkbox', { name: 'Process approved proposals while idle' });
    await automatic.check();
    await expect(automatic).toBeChecked();
    await automatic.uncheck();
    await expect(automatic).not.toBeChecked();
    await page.getByRole('spinbutton', { name: 'Cooldown (minutes)', exact: true }).fill('27');
    await page.getByRole('spinbutton', { name: 'Automatic runs per hour', exact: true }).fill('4');
    await disclosure.click();
    await model.fill('fixture-review-model');
    await path.fill('/fixture/review-model.gguf');
    await save.click();
    await expect(page.getByRole('alert')).toContainText('Fixture model override rejected.');
    await expect(model).toHaveValue('fixture-review-model');
    await expect(path).toHaveValue('/fixture/review-model.gguf');
    await save.click();
    await expect.poll(() => config.model).toBe('fixture-review-model');
    await expect(save).toBeEnabled();
    expect(posted).toEqual(Array(2).fill({
      enabled: false, cooldown_s: 1620, max_actions_per_hour: 4,
      model: 'fixture-review-model', model_path: '/fixture/review-model.gguf',
    }));
    await page.reload();
    await disclosure.click();
    await expect(model).toHaveValue('fixture-review-model');
    await expect(path).toHaveValue('/fixture/review-model.gguf');
    const newProposal = page.getByRole('textbox', { name: 'New proposal', exact: true });
    const add = page.getByRole('button', { name: 'Add proposal', exact: true });
    await expect(add).toBeDisabled();
    await newProposal.fill('Synthetic review proposal');
    await add.click();
    const card = page.locator('.proposal-card').filter({ hasText: 'Synthetic review proposal' });
    await expect(card).toBeVisible();
    const filter = page.getByRole('combobox', { name: 'Filter proposals' });
    await selectAuditedOption(filter, 'done');
    await expect(card).toHaveCount(0);
    await selectAuditedOption(filter, 'all');
    await card.getByRole('button', { name: 'Reject proposal' }).click();
    await expect(card).toContainText('Rejected');
    await selectAuditedOption(filter, 'open');
    await expect(card).toHaveCount(0);
    await selectAuditedOption(filter, 'done');
    await expect(card).toBeVisible();
  });
}
