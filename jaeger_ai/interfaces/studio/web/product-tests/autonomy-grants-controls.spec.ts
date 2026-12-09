import { expect, nativeFeature, selectAuditedOption, test } from './audit-fixture';

test('Helpers uses the Gateway engine receipt before the next cognition refresh', async ({ page, baseURL }) => {
  await page.setViewportSize({ width: 565, height: 900 });
  const endpoint = '/v1/cognition/autonomy';
  const headers = { Origin: new URL(baseURL!).origin };
  const baseline = await page.request.get('/v1/cognition/state');
  expect(baseline.ok()).toBe(true);
  const enabled: boolean = (await baseline.json()).autonomy.config.enabled;
  expect(typeof enabled).toBe('boolean');
  let written = false;
  let release!: () => void;
  const heldRefresh = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/v1/cognition/state', async route => {
    if (written) await heldRefresh;
    await route.continue();
  });
  await page.route('**/v1/cognition/autonomy', async route => {
    written = true;
    await route.continue();
  });
  try {
    await page.goto('/#helpers');
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const work = nativeFeature(page).locator('.work-view');
    const before = work.getByRole('button', { name: enabled ? 'Pause Engine' : 'Resume Engine', exact: true });
    const after = work.getByRole('button', { name: enabled ? 'Resume Engine' : 'Pause Engine', exact: true });
    const receipt = page.waitForResponse(response => response.url().endsWith(endpoint) && response.request().method() === 'POST');
    await before.click();
    const response = await receipt;
    expect(response.ok()).toBe(true);
    expect(await response.json()).toMatchObject({ ok: true, status: { config: { enabled: !enabled } } });
    await expect(after).toBeEnabled({ timeout: 2500 });
    const persisted = await page.request.get('/v1/cognition/state');
    expect(await persisted.json()).toMatchObject({ ok: true, autonomy: { config: { enabled: !enabled } } });
  } finally {
    release();
    const restored = await page.request.post(endpoint, { headers, data: { enabled } });
    expect(restored.ok()).toBe(true);
  }
});

test('disabling and enabling an existing grant preserves its spending cap and expiry', async ({ page, baseURL }) => {
  const scope = 'cloud_budget_envelope';
  const expiry = Math.floor(Date.now() / 1000) + 1200;
  const endpoint = '/v1/autonomy/grants';
  const headers = { Origin: new URL(baseURL!).origin };
  const readGrant = async () => {
    const response = await page.request.get(endpoint);
    expect(response.ok()).toBe(true);
    const { standing_grants } = await response.json();
    return standing_grants.find((grant: { scope: string }) => grant.scope === scope);
  };
  const initial = await readGrant();
  const bounded = { scope, enabled: true, description: 'Isolated fixture budget',
    reversible_only: true, max_daily_usd: 0.25, expires_at: expiry };
  expect((await page.request.post(endpoint, { headers, data: { action: 'upsert', ...bounded } })).ok()).toBe(true);
  try {
    await page.setViewportSize({ width: 565, height: 900 });
    await page.goto('/#ai-assignments');
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    await frame.getByRole('tab', { name: /Autonomy & Grants/ }).click();
    const grants = frame.getByRole('region', { name: /^Standing Grants/ });
    const row = grants.locator('.work-proposal').filter({ hasText: bounded.description });
    await row.getByRole('button', { name: 'Disable', exact: true }).click();
    await expect(row.getByRole('button', { name: 'Enable', exact: true })).toBeVisible();
    expect(await readGrant()).toMatchObject({ ...bounded, enabled: false });
    await row.getByRole('button', { name: 'Enable', exact: true }).click();
    await expect(row.getByRole('button', { name: 'Disable', exact: true })).toBeVisible();
    expect(await readGrant()).toMatchObject(bounded);
  } finally {
    if (initial) await page.request.post(endpoint, { headers, data: { action: 'upsert', ...initial } });
  }
});

test('autonomy controls apply cadence, manual actions and proposal decisions in a fixture', async ({ page }) => {
  const config = {
    enabled: false, cooldown_s: 300, max_actions_per_hour: 4, active_start_hour: 8, active_end_hour: 20,
    auto_goal_mode: 'balanced', maintenance_interval_s: 7200,
  };
  const autonomy = { config, actions_last_hour: 0, next_eligible_in_s: 0, recent_actions: [] };
  const proposals = ['Approve fixture', 'Reject fixture'].map((title, index) => ({
    proposal_id: `fixture-${index}`, slug: `fixture-${index}`, title, rationale: 'Synthetic proposal.',
    evidence_count: 2, dry_run_status: 'passed', status: 'pending',
  }));
  const patches: unknown[] = [];
  const decisions: string[] = [];
  let dreamRuns = 0;
  await page.route('**/v1/cognition/state', route => route.fulfill({ json: { ok: true, autonomy } }));
  await page.route('**/v1/cognition/autonomy', route => {
    const patch = route.request().postDataJSON();
    patches.push(patch);
    if (patch.trigger_now) return route.fulfill({ json: { ok: true, status: autonomy, triggered: { summary: 'Fixture step completed.' } } });
    Object.assign(config, patch);
    return route.fulfill({ json: { ok: true, status: autonomy } });
  });
  await page.route('**/v1/cognition/autodream', route => route.fulfill({ json: { ok: true, pending_proposals: proposals } }));
  await page.route('**/v1/cognition/autodream/run', route => {
    dreamRuns++;
    return route.fulfill({ json: { ok: true, summary: 'Fixture maintenance completed.' } });
  });
  await page.route('**/v1/cognition/autodream/proposals/*/*', route => {
    const [id, decision] = new URL(route.request().url()).pathname.split('/').slice(-2);
    decisions.push(`${id}/${decision}`);
    proposals.splice(proposals.findIndex(proposal => proposal.proposal_id === id), 1);
    return route.fulfill({ json: { ok: true } });
  });
  await page.setViewportSize({ width: 390, height: 900 });
  await page.goto('/#ai-assignments');
  await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
  const frame = nativeFeature(page);
  await frame.getByRole('tab', { name: /Autonomy & Grants/ }).click();
  const cadence = frame.getByRole('region', { name: 'Autonomy & Fair-Share Cadence' });
  for (const [label, next] of [
    ['Goal auto-creation frequency', 'manual'], ['Autonomous step cooldown', '180'],
    ['Maximum autonomous actions per hour', '6'], ['AutoDream maintenance interval', '14400'],
  ]) {
    await selectAuditedOption(cadence.getByRole('combobox', { name: label, exact: true }), next);
  }
  await frame.getByRole('button', { name: 'Resume Engine' }).click();
  await expect(frame.getByRole('button', { name: 'Pause Engine' })).toBeVisible();
  await frame.getByRole('button', { name: 'Pause Engine' }).click();
  await expect(frame.getByRole('button', { name: 'Resume Engine' })).toBeVisible();
  await frame.getByRole('button', { name: 'Step Goal Now' }).click();
  await expect(frame.getByRole('status').filter({ hasText: 'Fixture step completed.' })).toBeVisible();
  await frame.getByRole('button', { name: 'AutoDream', exact: true }).click();
  await expect(frame.getByRole('status').filter({ hasText: 'Fixture maintenance completed.' })).toBeVisible();
  const approve = cadence.locator('.work-proposal').filter({ hasText: 'Approve fixture' });
  const reject = cadence.locator('.work-proposal').filter({ hasText: 'Reject fixture' });
  await approve.getByRole('button', { name: 'Approve', exact: true }).click();
  await expect(approve).toHaveCount(0);
  await reject.getByRole('button', { name: 'Reject', exact: true }).click();
  await expect(reject).toHaveCount(0);
  expect(decisions).toEqual(['fixture-0/approve', 'fixture-1/reject']);
  expect(dreamRuns).toBe(1);
  expect(patches).toEqual([
    { auto_goal_mode: 'manual' }, { cooldown_s: 180 }, { max_actions_per_hour: 6 }, { maintenance_interval_s: 14400 },
    { enabled: true }, { enabled: false }, { trigger_now: true },
  ]);
});
