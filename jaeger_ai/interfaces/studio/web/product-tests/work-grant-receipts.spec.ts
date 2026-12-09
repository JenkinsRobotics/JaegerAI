import { expect, inventoryControls, nativeFeature, selectAuditedOption, test } from './audit-fixture';

for (const target of ['helpers', 'ai-assignments']) for (const width of [390, 565, 1440]) {
  test(`Work validates grant changes and worker receipts on ${target} at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const scopes = ['fleet_compute', 'workspace_feature_dev', 'nas_scout_and_quarantine', 'draft_staging', 'cloud_budget_envelope'];
    const grants = scopes.map(scope => ({
      scope, description: 'Fixture ' + scope, enabled: true, reversible_only: true, max_daily_usd: 0.25, expires_at: 1999999999,
    }));
    const policy = { config: { enabled: false, cooldown_s: 300, max_actions_per_hour: 4, auto_goal_mode: 'balanced',
      maintenance_interval_s: 7200, active_start_hour: 8, active_end_hour: 20 }, actions_last_hour: 0, recent_actions: [] };
    const goal = { goal_id: 'receipt-fixture-goal', title: 'Worker receipt fixture', domain: 'general', priority: 2, status: 'active' };
    const worker = { agent_id: 'receipt-fixture-worker', title: 'Fixture worker after receipt', role: 'tester', status: 'running' };
    const grantWrites: unknown[] = [];
    const dispatchWrites: unknown[] = [];
    const policyWrites: unknown[] = [];
    let workerVisible = false;
    let holdDigest = false;
    let release!: () => void;
    const held = new Promise<void>(resolve => { release = resolve; });
    await page.route('**/v1/autonomy/digest', async route => {
      if (holdDigest) await held;
      await route.fulfill({ json: { ok: true, standing_grants: grants } }).catch(() => {});
    });
    await page.route('**/v1/autonomy/grants', route => {
      const patch = route.request().postDataJSON();
      grantWrites.push(patch);
      const grant = grants.find(entry => entry.scope === patch.scope)!;
      if (grantWrites.length === 1) return route.fulfill({ json: { ok: true, grant } });
      grant.enabled = patch.enabled;
      return route.fulfill({ json: { ok: true, grant } });
    });
    await page.route('**/v1/memory/goals', route => route.fulfill({ json: { ok: true, goals: [goal] } }));
    await page.route('**/v1/autonomy/subagents', route => route.fulfill({ json: {
      ok: true, subagents: workerVisible ? [worker] : [], running_count: Number(workerVisible), inbox: [], dossiers: {},
    } }));
    await page.route('**/v1/autonomy/dispatch', route => {
      dispatchWrites.push(route.request().postDataJSON());
      if (dispatchWrites.length === 1) return route.fulfill({ json: { ok: true } });
      workerVisible = true;
      return route.fulfill({ json: { ok: true, agent_id: worker.agent_id, goal_id: goal.goal_id } });
    });
    await page.route('**/v1/cognition/state', route => route.fulfill({ json: { ok: true, autonomy: policy } }));
    await page.route('**/v1/cognition/autonomy', route => {
      const patch = route.request().postDataJSON();
      policyWrites.push(patch);
      Object.assign(policy.config, patch);
      return route.fulfill({ json: { ok: true, status: policy } });
    });

    await page.goto('/#' + target);
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const view = frame.locator('.work-view');
    const tabs = view.getByRole('tablist', { name: 'Work sections' });
    const address = await view.evaluate(() => location.pathname + location.search);
    const report = [];
    const capture = async (state: string) => report.push({ route: target, frame: address, state, controls: await inventoryControls(view) });
    const banner = view.locator('.work-banner');
    const row = view.getByRole('article').filter({ has: page.getByRole('heading', { name: goal.title }) });
    const run = row.getByRole('button', { name: 'Run Worker', exact: true });
    await run.click();
    await expect(banner).toHaveText('Gateway did not return a worker receipt.', { timeout: 2500 });
    await run.click();
    await expect(banner).toHaveText('Dispatched receipt-fixture-worker on "Worker receipt fixture".');
    await expect(view.getByText(worker.title, { exact: true })).toBeVisible();
    expect(dispatchWrites).toEqual(Array.from({ length: 2 }, () => ({ goal_id: goal.goal_id, priority: 2 })));

    await tabs.getByRole('tab', { name: 'Autonomy & Grants' }).click();
    const standing = view.getByRole('region', { name: /^Standing Grants/ });
    await expect(standing.getByRole('button', { name: 'Disable', exact: true })).toHaveCount(5);
    await capture('Autonomy controls and standing grants');
    const cloud = standing.locator('.work-proposal').filter({ hasText: 'Fixture cloud_budget_envelope' });
    const cloudDisable = cloud.getByRole('button', { name: 'Disable', exact: true });
    try {
      holdDigest = true;
      await cloudDisable.click();
      await expect(banner).toHaveText('Gateway did not confirm the standing grant change.');
      await expect(cloudDisable).toBeEnabled();
      for (const scope of scopes.toReversed()) {
        const entry = standing.locator('.work-proposal').filter({ hasText: 'Fixture ' + scope });
        await expect(entry.getByRole('button', { name: 'Disable', exact: true })).toHaveAccessibleDescription(scope.replaceAll('_', ' '));
        await entry.getByRole('button', { name: 'Disable', exact: true }).click();
        await expect(entry.getByRole('button', { name: 'Enable', exact: true })).toBeEnabled({ timeout: 2500 });
        await entry.getByRole('button', { name: 'Enable', exact: true }).click();
        await expect(entry.getByRole('button', { name: 'Disable', exact: true })).toBeEnabled({ timeout: 2500 });
      }
    } finally {
      release();
    }
    expect(grantWrites).toEqual([
      { action: 'set_enabled', scope: 'cloud_budget_envelope', enabled: false },
      ...scopes.toReversed().flatMap(scope => [false, true].map(enabled => ({ action: 'set_enabled', scope, enabled }))),
    ]);
    expect(grants.every(grant => grant.enabled && grant.max_daily_usd === 0.25 && grant.expires_at === 1999999999)).toBe(true);
    const fields = [
      ['Goal auto-creation frequency', 'manual'], ['Autonomous step cooldown', '180'],
      ['Maximum autonomous actions per hour', '6'], ['AutoDream maintenance interval', '14400'],
    ];
    for (const [name, value] of fields) {
      const control = view.getByRole('combobox', { name, exact: true });
      await selectAuditedOption(control, value);
      await expect(control).toBeEnabled();
    }
    expect(policyWrites).toEqual([{ auto_goal_mode: 'manual' }, { cooldown_s: 180 },
      { max_actions_per_hour: 6 }, { maintenance_interval_s: 14400 }]);
    await tabs.getByRole('tab', { name: 'Mission Control' }).click();
    await expect(run).toBeVisible();
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
