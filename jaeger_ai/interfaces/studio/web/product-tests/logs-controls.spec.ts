import { expect, inventoryControls, nativeFeature, test } from './audit-fixture';

for (const width of [390, 565, 1440]) {
  test(`Agent Logs filters fixtures and confirms only the selected check-back cancellation at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.addInitScript(() => localStorage.setItem('jaeger.office.motion', 'off'));
    let boardReads = 0;
    let populated = false;
    const cancelled = new Set<string>();
    const writes: string[] = [];
    let releaseFirstCancel!: () => void;
    const firstCancel = new Promise<void>(resolve => { releaseFirstCancel = resolve; });
    const due = 1893456000;
    const check = { check_id: 'fixture-followup', when_text: 'Tomorrow', due_at: due, note: 'Review fixture dispatch', status: 'pending' };
    const other = { ...check, check_id: 'fixture-other', note: 'Keep this fixture check-back' };
    await page.route('**/v1/autonomy/board', route => {
      boardReads++;
      return route.fulfill({ json: { ok: true, items: [], workers: [],
        agent_messages: populated ? [{ id: 1, content: 'Fixture agent dispatch', metadata: { sender: 'Fixture specialist' } }] : [],
        check_backs: populated ? [check, other].filter(item => !cancelled.has(item.check_id)) : [] } });
    });
    await page.route('**/v1/autonomy/subagents', route => route.fulfill({ json: { ok: true, subagents: populated ? [
      { agent_id: 'fixture-worker', title: 'Fixture worker result', role: 'researcher', status: 'completed', task: 'Read fixture', summary: 'Fixture result text' },
    ] : [] } }));
    await page.route('**/v1/cognition/actions?limit=40', route => route.fulfill({ json: { ok: true, actions: populated ? [
      { action_id: 'fixture-action', kind: 'review', status: 'completed', reason: 'Fixture journal', summary: 'Fixture journal detail' },
      { action_id: 'fixture-curation', kind: 'self_maintenance', status: 'acted', reason: 'periodic_curation',
        summary: 'Synthetic memory curation details', created_at: Date.now() / 1000 - 12 },
    ] : [] } }));
    await page.route('**/v1/autonomy/check-backs/*/cancel', async route => {
      const id = new URL(route.request().url()).pathname.split('/').at(-2)!;
      writes.push(id);
      if (writes.length === 1) {
        await firstCancel;
        return route.fulfill({ status: 403, json: { ok: false, error: 'Fixture cancellation denied.' } });
      }
      if (writes.length === 2) return route.fulfill({ json: { ok: true, check_id: other.check_id } });
      expect([check.check_id, other.check_id]).toContain(id);
      cancelled.add(id);
      return route.fulfill({ json: { ok: true, check_id: id } });
    });
    await page.goto('/#ai-logs');
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const surface = frame.locator('.work-view');
    const tabs = frame.getByRole('tablist', { name: 'Log feeds' });
    const framePath = await tabs.evaluate(() => location.pathname + location.search);
    const report = [];
    const capture = async (state: string) => report.push({ route: 'ai-logs', frame: framePath, state, controls: await inventoryControls(surface) });
    const bus = frame.getByRole('region', { name: 'Internal Agent-to-Agent Session' });
    await expect(frame.getByText('Loading live agent feeds…')).toHaveCount(0);
    await capture('Agent Logs with empty feeds');
    for (const [name, region] of [
      ['Agent-to-Agent (0)', 'Internal Agent-to-Agent Session'],
      ['Worker Runs (0 live · 0)', 'Specialist Worker Runs (0 running · 0 total)'],
      ['Autonomy Journal (0)', 'Autonomy Journal (0)'],
      ['Check-Backs (0)', 'Scheduled Check-Backs (0)'],
    ]) {
      const tab = tabs.getByRole('tab', { name, exact: true });
      await tab.click();
      await expect(tab).toHaveAttribute('aria-selected', 'true');
      await expect(frame.getByRole('region', { name: region, exact: true })).toBeVisible();
    }
    await tabs.getByRole('tab', { name: 'All Feeds', exact: true }).click();
    populated = true;
    await frame.getByRole('button', { name: 'Refresh', exact: true }).click();
    await expect(bus).toContainText('Fixture agent dispatch');
    await capture('Agent Logs with populated feeds');
    await tabs.getByRole('tab', { name: 'Agent-to-Agent (1)', exact: true }).click();
    await expect(bus).toBeVisible();
    await expect(frame.getByRole('region', { name: /Autonomy Journal/ })).toHaveCount(0);
    await tabs.getByRole('tab', { name: 'Worker Runs (0 live · 1)', exact: true }).click();
    const worker = frame.getByText('Fixture worker result', { exact: true });
    await worker.click();
    await expect(frame.getByText('Fixture result text')).toBeVisible();
    await worker.click();
    await expect(frame.getByText('Fixture result text')).toBeHidden();
    await tabs.getByRole('tab', { name: 'Autonomy Journal (2)', exact: true }).click();
    await frame.getByText('Fixture journal', { exact: true }).click();
    await expect(frame.getByText('Fixture journal detail')).toBeVisible();
    const curation = frame.locator('summary').filter({ hasText: 'periodic_curation' });
    const curationDetail = frame.getByText('Synthetic memory curation details', { exact: true });
    await curation.press('Enter');
    await expect(curationDetail).toBeVisible();
    await curation.press('Enter');
    await expect(curationDetail).toBeHidden();
    await tabs.getByRole('tab', { name: 'Check-Backs (2)', exact: true }).click();
    const row = frame.locator('.work-queue-row').filter({ hasText: check.note });
    const cancel = row.getByRole('button', { name: /Cancel/ });
    try {
      await cancel.click();
      await expect(cancel).toBeDisabled();
      await expect(cancel).toHaveText('Cancelling…');
      await expect(frame.getByRole('button', { name: `Cancel check-back: ${other.note}`, exact: true })).toBeDisabled();
      await capture('Agent Logs waiting for check-back cancellation');
    } finally {
      releaseFirstCancel();
    }
    await expect(frame.getByRole('alert')).toContainText('Fixture cancellation denied.');
    await expect(row).toBeVisible();
    await cancel.click();
    await expect(frame.getByRole('alert')).toContainText('Gateway did not confirm this check-back cancellation.');
    await expect(row).toBeVisible();
    await cancel.click();
    await expect(row).toHaveCount(0);
    await expect(frame.getByText(other.note)).toBeVisible();
    expect(writes).toEqual([check.check_id, check.check_id, check.check_id]);
    await frame.getByRole('button', { name: `Cancel check-back: ${other.note}`, exact: true }).click();
    await expect(frame.getByText(other.note)).toHaveCount(0);
    await expect(tabs.getByRole('tab', { name: 'Check-Backs (0)', exact: true })).toBeVisible();
    expect(writes.at(-1)).toBe(other.check_id);

    await tabs.getByRole('tab', { name: 'All Feeds', exact: true }).click();
    await expect(bus).toBeVisible();
    const beforeRefresh = boardReads;
    await frame.getByRole('button', { name: 'Refresh', exact: true }).click();
    await expect.poll(() => boardReads).toBeGreaterThan(beforeRefresh);
    await frame.getByRole('button', { name: 'Open Office & Queue' }).click();
    await expect(page).toHaveURL(/#ai-assignments$/);
    await expect(frame.getByRole('tablist', { name: 'Work sections' })).toBeVisible();
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
