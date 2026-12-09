import { expect, inventoryControls, test } from './audit-fixture';

for (const width of [390, 565, 1440]) {
  test(`Cadence preserves a limits draft across policy changes and checks write receipts at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const config = { enabled: false, dispatch_ready: false, cooldown_s: 900, max_actions_per_hour: 4, steps_per_goal: 3 };
    const cadence = { config, actions: [], goals: {}, actions_last_hour: 0, next_eligible_in_s: 0, waiting_for: '' };
    const dispatch = { waiting_for: '', error: '', ready_cards_enabled: false, schedules_enabled: true, goals_enabled: false, deepthink_enabled: false, policy: 'Fixture scheduling policy' };
    const writes: unknown[] = [];
    let limitAttempts = 0;
    let stepAttempts = 0;
    await page.route('**/api/workspace/work', route => route.fulfill({ json: { state: { robot_name: 'Fixture agent' }, tasks: [], goals: [] } }));
    await page.route('**/api/work/board', route => route.fulfill({ json: { cards: [], cadence, dispatch } }));
    await page.route('**/api/work/metrics', route => route.fulfill({ json: {
      hours: 24, observed_s: 600, available_s: 600, productive_s: 300, idle_s: 300, unavailable_s: 0,
      availability: 1, performance: 0.5, quality: null, oee: null, finished: 0, successful: 0, reviewed: 0,
      basis: 'Fixture utilization', categories: [], waiting: [],
    } }));
    await page.route('**/api/work/cadence', route => {
      const change = route.request().postDataJSON();
      writes.push(change);
      if (change.cooldown_s !== undefined && ++limitAttempts === 1) {
        return route.fulfill({ json: { ...config, cooldown_s: 900 } });
      }
      Object.assign(config, change);
      return route.fulfill({ json: config });
    });
    await page.route('**/api/work/cadence/step', route => {
      stepAttempts++;
      return route.fulfill({ json: stepAttempts === 1
        ? { ok: false, error: 'Fixture manual step was refused.' }
        : { ok: true, request_id: 'fixture-cadence-step' } });
    });
    await page.goto('/#efficiency');
    const shell = page.locator('[data-studio-route]');
    const space = page.locator('.agent-space');
    const report = [];
    const capture = async (route: string, state: string) =>
      report.push({ route, frame: '/', state, controls: await inventoryControls(space) });
    await expect(space.getByRole('link', { name: 'Configure autonomy', exact: true })).toBeVisible();
    await capture('efficiency', 'Utilization panel with scheduling controls');
    for (const [name, route] of [['Manage schedules', 'scheduled'], ['Deep Think controls', 'proposals']]) {
      await space.getByRole('link', { name, exact: true }).click();
      await expect(shell).toHaveAttribute('data-studio-route', route);
      await page.goBack();
      await expect(shell).toHaveAttribute('data-studio-route', 'efficiency');
    }
    await space.getByRole('link', { name: 'Configure autonomy', exact: true }).click();
    await expect(shell).toHaveAttribute('data-studio-route', 'cadence');
    const cooldown = space.getByRole('spinbutton', { name: 'Goal cooldown (minutes)', exact: true });
    const budget = space.getByRole('spinbutton', { name: 'Maximum steps per hour', exact: true });
    const steps = space.getByRole('spinbutton', { name: 'Steps before goal review', exact: true });
    await expect(cooldown).toHaveValue('15');
    await capture('cadence', 'Cadence limits and controls before enabling');
    await cooldown.fill('20');
    await budget.fill('6');
    await steps.fill('4');
    await space.getByRole('button', { name: 'Enable cadence', exact: true }).click();
    const pause = space.getByRole('button', { name: 'Pause cadence', exact: true });
    await expect(pause).toBeVisible();
    await expect(cooldown).toHaveValue('20');
    await expect(budget).toHaveValue('6');
    await expect(steps).toHaveValue('4');
    const pickup = space.getByRole('switch', { name: 'Run enabled cards while idle' });
    await pickup.click();
    await expect(pickup).toBeChecked();
    await expect(cooldown).toHaveValue('20');

    const save = space.getByRole('button', { name: 'Save cadence limits', exact: true });
    await save.click();
    await expect(space.getByRole('alert')).toHaveText('Gateway did not confirm the cadence settings.');
    await expect(cooldown).toHaveValue('20');
    await save.click();
    await expect(save).toBeDisabled();
    expect(writes).toEqual([
      { enabled: true }, { dispatch_ready: true },
      ...Array.from({ length: 2 }, () => ({ cooldown_s: 1200, max_actions_per_hour: 6, steps_per_goal: 4 })),
    ]);

    const step = space.getByRole('button', { name: 'Step next goal', exact: true });
    await step.click();
    await expect(space.getByRole('alert')).toHaveText('Fixture manual step was refused.');
    await step.click();
    await expect(space.getByRole('alert')).toHaveCount(0);
    expect(stepAttempts).toBe(2);
    await pause.click();
    await expect(space.getByRole('button', { name: 'Enable cadence', exact: true })).toBeVisible();
    await space.getByRole('link', { name: 'Goals', exact: true }).click();
    await expect(shell).toHaveAttribute('data-studio-route', 'goals');
    await info.attach('state-control-inventory', { body: JSON.stringify({ width, report }), contentType: 'application/json' });
  });
}
