import { expect, nativeFeature, test } from './audit-fixture';

for (const width of [390, 565, 1440]) {
  test(`Assignments tabs support keyboard navigation at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.goto('/#ai-assignments');
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const tabs = frame.getByRole('tablist', { name: 'Work sections' });
    let current = tabs.getByRole('tab', { name: /Mission Control/ });
    const results = [];
    try {
      for (const [key, label] of [
        ['ArrowRight', 'Autonomy & Grants'], ['End', 'Jobs & Review'],
        ['ArrowRight', 'Mission Control'], ['ArrowLeft', 'Jobs & Review'], ['Home', 'Mission Control'],
      ]) {
        await current.press(key);
        current = tabs.getByRole('tab', { name: new RegExp(label) });
        await expect(current).toBeFocused({ timeout: 2000 });
        await expect(current).toHaveAttribute('aria-selected', 'true');
        await expect(tabs.locator('button[tabindex="0"]')).toHaveCount(1);
        await expect(frame.getByRole('tabpanel', { name: label, exact: true })).toBeVisible();
        results.push({ width, key, label, selected: true });
      }
    } finally {
      await info.attach('assignment-tab-results', { body: JSON.stringify(results), contentType: 'application/json' });
    }
  });
}

test('work-plan controls review dependencies, recover from an approval failure, and pause, resume or dismiss', async ({ page }) => {
  const plans = ['Retain fixture plan', 'Dismiss fixture plan'].map((title, index) => ({
    id: `plan-${index}`, title, state: 'suggested', reason: 'Fixture justification.',
    source: { kind: 'requested', message_id: 1, excerpt: 'Synthetic request.' }, item_states: {}, item_ids: [],
    items: [
      { key: 'first', title: 'Read synthetic notes', brief: 'Fixture notes.', completion: { artifacts: ['audit/notes.txt'] } },
      { key: 'second', title: 'Write a synthetic summary', brief: 'Fixture summary.', needs: ['first'],
        completion: { artifacts: ['audit/summary.json'], checks: [{ path: 'audit/summary.json', pointer: '/complete', equals: true }] } },
    ],
  }));
  const moves: [string, string][] = [];
  await page.route('**/v1/autonomy/board/plans', route => route.fulfill({ json: { ok: true, plans } }));
  await page.route('**/v1/autonomy/board/plans/*', route => {
    const id = new URL(route.request().url()).pathname.split('/').at(-1)!;
    const { move } = route.request().postDataJSON() as { move: string };
    moves.push([id, move]);
    if (moves.length === 1) return route.fulfill({ status: 409, json: { ok: false, error: 'Fixture revision changed.' } });
    const plan = plans.find(candidate => candidate.id === id)!;
    plan.state = { run: 'active', pause: 'paused', resume: 'active', dismiss: 'dismissed' }[move]!;
    return route.fulfill({ json: { ok: true, plan } });
  });
  await page.setViewportSize({ width: 565, height: 900 });
  await page.goto('/#ai-assignments');
  await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
  const frame = nativeFeature(page);
  const board = frame.getByRole('region', { name: 'Work plans' });
  const retained = board.locator('details').filter({ hasText: plans[0].title });
  const dismissed = board.locator('details').filter({ hasText: plans[1].title });
  await retained.locator('summary').click();
  await expect(retained.getByText('After Read synthetic notes')).toBeVisible();
  await expect(retained.getByText('audit/summary.json/complete', { exact: true })).toBeVisible();
  const approve = retained.getByRole('button', { name: 'Approve & queue' });
  await approve.click();
  await expect(board.getByRole('status').filter({ hasText: 'Fixture revision changed.' })).toBeVisible();
  await expect(approve).toBeEnabled();
  await approve.click();
  await expect(board.getByRole('status').filter({ hasText: 'Approved and added to the task queue.' })).toBeVisible();
  const pause = retained.getByRole('button', { name: 'Pause new steps' });
  await pause.click();
  await expect(board.getByRole('status').filter({ hasText: 'Steps already running can finish.' })).toBeVisible();
  await retained.getByRole('button', { name: 'Resume plan' }).click();
  await expect(pause).toBeVisible();
  await dismissed.locator('summary').click();
  await dismissed.getByRole('button', { name: 'Dismiss suggestion' }).click();
  await expect(dismissed).toHaveCount(0);
  expect(moves).toEqual([['plan-0', 'run'], ['plan-0', 'run'], ['plan-0', 'pause'], ['plan-0', 'resume'], ['plan-1', 'dismiss']]);
});
