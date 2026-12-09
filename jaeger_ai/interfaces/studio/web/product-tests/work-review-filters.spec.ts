import { expect, inventoryControls, selectAuditedOption, test } from './audit-fixture';

for (const target of ['helpers', 'ai-assignments']) for (const width of [390, 565, 1440]) {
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
    const frame = page.frameLocator('.ai-feature iframe');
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
