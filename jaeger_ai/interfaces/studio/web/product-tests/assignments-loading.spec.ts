import { expect, nativeFeature, test } from './audit-fixture';

for (const width of [390, 565, 1440]) {
  test(`Assignments loads, polls and retries independently when a Gateway read stalls at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    let releaseFirst!: () => void;
    const heldRead = new Promise<void>(resolve => { releaseFirst = resolve; });
    let efficiencyReads = 0;
    let fleetReads = 0;
    let offline = true;
    let workerAvailable = false;
    await page.route('**/v1/system/efficiency', async route => {
      efficiencyReads++;
      if (offline) {
        await heldRead;
        await route.fulfill({ json: { ok: true, routing_mode: 'Stale fixture routing' } }).catch(() => {});
        return;
      }
      await route.fulfill({ json: { ok: true, routing_mode: 'Recovered fixture routing' } });
    });
    await page.route('**/v1/autonomy/subagents', route => {
      fleetReads++;
      return route.fulfill({ json: {
        ok: true, running_count: Number(workerAvailable), inbox: [], dossiers: {},
        subagents: workerAvailable ? [{ agent_id: 'fixture-worker', role: 'tester', title: 'Fixture worker appeared', task: 'Audit example work', status: 'running' }] : [],
      } });
    });
    await page.route('**/v1/memory/goals', route => route.fulfill({ json: { ok: true, goals: [
      { goal_id: 'fixture-goal', title: 'Fixture goal loaded', domain: 'general', priority: 2, status: 'active' },
    ] } }));
    await page.route('**/v1/sessions/*/jobs', route => route.fulfill({ json: { ok: true, jobs: [
      { job_id: 'fixture-job', prompt: 'Fixture background job', status: 'completed' },
    ] } }));

    await page.goto('/#ai-assignments');
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const title = frame.getByRole('heading', { name: 'Fixture goal loaded' });
    const metrics = frame.getByRole('region', { name: 'Live autonomy metrics' });
    try {
      await expect.poll(() => efficiencyReads).toBe(1);
      await expect(title).toBeVisible({ timeout: 2500 });
      await expect(frame.getByText('No workers spawned yet', { exact: false })).toBeVisible();
      workerAvailable = true;
      const tabs = frame.getByRole('tablist', { name: 'Work sections' });
      await tabs.getByRole('tab', { name: 'Jobs & Review' }).click();
      await frame.getByText(/^Scheduled & background jobs/).click();
      const job = frame.locator('details').filter({ hasText: 'Fixture background job' });
      await job.locator(':scope > summary').filter({ hasText: 'Fixture background job' }).press('Enter');
      await expect(job.getByText('completed', { exact: true })).toBeVisible();
      await tabs.getByRole('tab', { name: 'Mission Control' }).click();
      await expect(frame.getByText('Fixture worker appeared')).toBeVisible({ timeout: 7000 });
      expect(fleetReads).toBeGreaterThan(1);
      const notice = frame.getByRole('status').filter({ hasText: 'Resource metrics unavailable' });
      await expect(notice).toBeVisible({ timeout: 10000 });
      await expect(frame.getByText('Fixture worker appeared')).toBeVisible();
      offline = false;
      await notice.getByRole('button', { name: 'Refresh' }).click();
      await expect(metrics.getByText('Recovered fixture routing')).toBeVisible({ timeout: 2500 });
      await expect(notice).toBeHidden();
    } finally {
      releaseFirst();
    }
    await expect(metrics.getByText('Recovered fixture routing')).toBeVisible();
    await expect(metrics.getByText('Stale fixture routing')).toBeHidden();
  });
}

test('Refreshing Assignments discards a superseded response and keeps healthy controls usable', async ({ page }) => {
  await page.setViewportSize({ width: 565, height: 900 });
  let releaseOld!: () => void;
  let finishedOld!: () => void;
  const holdOld = new Promise<void>(resolve => { releaseOld = resolve; });
  const oldAttempted = new Promise<void>(resolve => { finishedOld = resolve; });
  let goalsRead = 0;
  let metricsAvailable = false;
  const fixtureGoal = { goal_id: 'refresh-goal', domain: 'general', priority: 2, status: 'active' };
  await page.route('**/v1/memory/goals', async route => {
    if (++goalsRead === 1) {
      await holdOld;
      await route.fulfill({ json: { ok: true, goals: [{ ...fixtureGoal, title: 'Superseded goal response' }] } }).catch(() => {});
      finishedOld();
      return;
    }
    await route.fulfill({ json: { ok: true, goals: [{ ...fixtureGoal, title: 'Goal from refreshed response' }] } });
  });
  await page.route('**/v1/system/efficiency', route => metricsAvailable
    ? route.fulfill({ json: { ok: true, routing_mode: 'Recovered metrics' } })
    : route.fulfill({ status: 503, json: { ok: false, error: 'Fixture metrics unavailable' } }));

  await page.goto('/#ai-assignments');
  await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
  const frame = nativeFeature(page);
  const notice = frame.getByRole('status').filter({ hasText: 'Resource metrics unavailable' });
  try {
    await expect(notice).toBeVisible();
    await expect.poll(() => goalsRead).toBe(1);
    const cancelledRead = page.waitForEvent('requestfailed', request => request.url().endsWith('/v1/memory/goals'));
    metricsAvailable = true;
    await notice.getByRole('button', { name: 'Refresh' }).click();
    await expect(frame.getByRole('heading', { name: 'Goal from refreshed response' })).toBeVisible();
    expect((await cancelledRead).failure()?.errorText).toContain('ERR_ABORTED');
    await expect(notice).toBeHidden();
  } finally {
    releaseOld();
  }
  await oldAttempted;
  await expect(frame.getByRole('heading', { name: 'Goal from refreshed response' })).toBeVisible();
  await expect(frame.getByRole('heading', { name: 'Superseded goal response' })).toBeHidden();
});
