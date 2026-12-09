import { expect, nativeFeature, selectAuditedOption, test } from './audit-fixture';

for (const width of [390, 565, 1440]) {
  test(`Persistent goal forms preserve drafts until Gateway confirms the submitted goal at ${width}px`, async ({ page }) => {
    const posted: unknown[] = [];
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    await page.route('**/v1/memory/goals', route => {
      if (route.request().method() === 'GET') {
        return route.fulfill({ json: { ok: true, goals: [] } });
      }
      const draft = route.request().postDataJSON();
      posted.push(draft);
      if (posted.length === 1) {
        return route.fulfill({ status: 409, json: { ok: false, error: 'Fixture goal rejected.' } });
      }
      const title = posted.length === 2 ? 'Different goal' : draft.title;
      return route.fulfill({
        status: 201,
        json: { ok: true, goal: { ...draft, title, goal_id: 'goal-audit', status: 'active' } },
      });
    });

    await page.setViewportSize({ width, height: 900 });
    await page.goto('/#ai-goals');
    await expect(page.locator('.ai-feature iframe')).toHaveCount(0);
    const frame = nativeFeature(page);
    const domain = frame.getByRole('combobox', { name: 'Goal domain' });
    const title = frame.getByPlaceholder('Add persistent goal (survives reboots)...');
    const submit = frame.getByRole('button', { name: 'Add Goal' });
    await selectAuditedOption(domain, 'business');
    await title.fill(' Audit project milestone ');
    await submit.click();
    await expect(frame.getByRole('alert')).toHaveText('Fixture goal rejected.', { timeout: 2500 });
    await expect(title).toHaveValue(' Audit project milestone ');

    await selectAuditedOption(domain, 'minecraft');
    await submit.click();
    await expect(frame.getByRole('alert')).toHaveText('Gateway did not confirm the submitted goal.');
    await expect(title).toHaveValue(' Audit project milestone ');
    await expect(frame.getByText('Different goal', { exact: true })).toHaveCount(0);

    await submit.click();
    await expect(frame.getByText('Audit project milestone', { exact: true })).toBeVisible();
    await expect(frame.getByText('P3', { exact: true })).toBeVisible();
    await expect(title).toHaveValue('');
    expect(posted).toEqual([
      { domain: 'business', title: 'Audit project milestone', priority: 1 },
      { domain: 'minecraft', title: 'Audit project milestone', priority: 3 },
      { domain: 'minecraft', title: 'Audit project milestone', priority: 3 },
    ]);
  });
}

for (const route of ['goals', 'config-goals']) for (const width of [390, 565, 1440]) {
  test(`Agent space opens, cancels, and saves goals on ${route} at ${width}px`, async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('jaeger.onboarding.dismissed', '1'));
    await page.setViewportSize({ width, height: 900 });
    await page.goto(`/#${route}`);
    const space = page.locator('.page-body .workspace');
    const refresh = space.getByRole('button', { name: 'Refresh Agent space', exact: true });
    const refreshed = page.waitForResponse(response =>
      new URL(response.url()).pathname === '/api/workspace/work' && response.ok()
    );
    await refresh.click();
    await refreshed;
    await expect(refresh).toBeEnabled();

    const create = space.getByRole('button', { name: 'New goal', exact: true });
    const title = space.getByRole('textbox', { name: 'Goal title' });
    const notes = space.getByRole('textbox', { name: 'Goal notes' });
    const save = space.getByRole('button', { name: 'Save goal', exact: true });
    await create.click();
    await expect(save).toBeDisabled();
    await title.fill('Discard this fixture draft');
    await space.getByRole('button', { name: 'Cancel', exact: true }).click();
    await expect(title).toBeHidden();

    const submittedTitle = `Fixture milestone ${route} ${width}`;
    await create.click();
    await expect(title).toHaveValue('');
    await title.fill(submittedTitle);
    await notes.fill('Fixture outcome for browser automation.');
    const saved = page.waitForResponse(response => new URL(response.url()).pathname === '/api/workspace/goals');
    await save.click();
    expect((await saved).ok()).toBe(true);
    await expect(title).toBeHidden();
    await expect(space.getByRole('heading', { name: submittedTitle, exact: true })).toBeVisible();
  });
}
